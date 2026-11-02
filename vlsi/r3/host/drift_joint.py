"""R3 drift joint OC, pre-reg v3: the FULL leg verdict simulated, not the slope alone. No board.

    python -m vlsi.r3.host.drift_joint run

Per leg and noise model, >= 10,000 runs, each with its own seed, of SETTLES AND (CM-on) STABLE AND the in-leg
re-check. A true slope leaves the re-check's residuals unchanged (its line and quadratic absorb it) and is additive
in the statistic, so each run gives flat and +-0.2 together. Delta comes from check D's CM-on windows, drawn with
replacement into hours, through delta_table's formula. Tier: analysis of check D MEASURED-HW data, loaded dev
host; simulated. Noise above 27 s (CM-on) and 600 s (CM-off) is not in any model.

A leg's own 10,000-sim re-check would make this 10^9 simulations, so `fast_oc` computes the same OC: exact for AR(1),
exact mean and variance + normal for a stitch of >= NORMAL_MIN_BLOCKS blocks (each a sum of independent block
terms), and 10,000 draws of the stitched statistic for the longer blocks. `validate` compares it with the real
analyze_records on the same legs.

Same seed, same bytes: chunks are seeded alone and summed in job order, and the body holds no clock (`oc_sha256`).
"""
from __future__ import annotations

import hashlib
import json
import multiprocessing as mp
import os
import sys
import time

import numpy as np
from scipy.signal import lfilter
from scipy.special import ndtr

from vlsi.r3.host import drift_char as C
from vlsi.r3.host import drift_legs as L
from vlsi.r3.host import drift_oc as O

SEED = 7373                                         # never used before: not 4242 / 9001 (dry) or 7171 (v2 batches)
VAL_TOL = 0.02                                      # real vs fast P, per validation case: under the 0.03 margin of the joint OC
N_RUNS, N_INNER = 10_000, 10_000
CHUNK = 250
NORMAL_MIN_BLOCKS = 50
STEP = 0.06                                         # the delta step the replacement test must catch
P_STABLE_MIN, P_STEP_FAIL_MIN = 0.95, 0.95
BLOCKS_OFF_MODEL = C.BLOCKS["off"]
SETTLE, BAD = O.SETTLE, O.TRUE_BAD
_W: dict = {}


def _weights(n: int, span_h: float) -> np.ndarray:
    t = np.linspace(0, span_h, n)
    t -= t.mean()
    return t / (t @ t)


def _probs(m: float, s: float) -> tuple[float, float]:
    """(P(|x| <= settle), worse of P(|x +- bad| <= settle)) for x ~ N(m, s^2)."""
    p = lambda c: float(ndtr((SETTLE - c) / s) - ndtr((-SETTLE - c) / s))
    return p(m), max(p(m + BAD), p(m - BAD))


def fast_oc(segs: list[np.ndarray], blocks: tuple[int, ...], window_min: int, period_s: float, rng, n_inner: int = N_INNER) -> dict:
    """O.oc for the slope rule, same noise models, same worst case."""
    n = int(window_min / 60 * 3600 / period_s)
    w = _weights(n, window_min / 60)
    sd, phi = float(np.concatenate(segs).std()), max(C.lag1(segs), 0.0)
    fw = lfilter([1.0], [1.0, -phi], w)
    var = sd ** 2 * (w @ (fw + lfilter([1.0], [1.0, -phi], w[::-1])[::-1] - w))
    by = {"ar1": _probs(0.0, float(np.sqrt(var)))}
    c = w[1] - w[0]
    dropped = []
    for k in blocks:
        use = [s for s in segs if len(s) >= k]
        if not use:
            dropped.append(f"mbb_{k}")
            continue
        pool = np.concatenate(use)
        edges = np.cumsum([0] + [len(s) for s in use])
        st = np.concatenate([np.arange(a, b - k + 1) for a, b in zip(edges[:-1], edges[1:])])
        c0 = np.concatenate([[0.0], np.cumsum(pool)])
        c1 = np.concatenate([[0.0], np.cumsum(np.arange(len(pool)) * pool)])
        sums = lambda q: (c0[st + q] - c0[st], c1[st + q] - c1[st] - st * (c0[st + q] - c0[st]))     # sum x[s + i], sum i x[s + i]
        s0, s1 = sums(k)
        nb = -(-n // k)
        r = n - (nb - 1) * k
        a = c * (np.arange(nb) * k - (n - 1) / 2)     # w[jk + i] = a[j] + c i
        last0, last1 = sums(r)
        if nb >= NORMAL_MIN_BLOCKS:
            m0, m1 = s0.mean(), s1.mean()
            v00, v11, v01 = s0.var(), s1.var(), ((s0 - m0) * (s1 - m1)).mean()
            f = a[:-1]
            mean = f.sum() * m0 + (nb - 1) * c * m1
            v = (f @ f) * v00 + 2 * c * f.sum() * v01 + (nb - 1) * c * c * v11
            tail = a[-1] * last0 + c * last1
            by[f"mbb_{k}"] = _probs(float(mean + tail.mean()), float(np.sqrt(v + tail.var())))
        else:
            idx = rng.integers(0, len(st), (n_inner, nb))
            x = (s0[idx[:, :-1]] * a[:-1] + c * s1[idx[:, :-1]]).sum(1) + a[-1] * last0[idx[:, -1]] + c * last1[idx[:, -1]]
            q = O.oc_of_stats(x)
            by[f"mbb_{k}"] = (q["p_pass_true_0"], q["p_pass_true_0.2"])
    p0 = min(v[0] for v in by.values())
    p2 = max(v[1] for v in by.values())
    return {"by": by, "dropped": dropped, "p0": p0, "p2": p2, "runnable": bool(p0 >= O.P_PASS_MIN and p2 <= O.P_FAIL_MAX and not dropped)}


def window_stats(by_window: list[list[dict]], em: dict) -> np.ndarray:
    """Per window (sxx, sxy, syy, n) exactly as delta_table sums them."""
    out = []
    for k in by_window:
        if len(k) < 3:
            continue
        x = np.array([em[str(o["t"])] for o in k], float)
        z = np.array([o["b0"] for o in k], float)
        x -= x.mean()
        z -= z.mean()
        out.append((x @ x, x @ z, z @ z, len(k)))
    return np.array(out)


def delta_from_stats(s: np.ndarray, wins: int, bound: float = C.DELTA_SPREAD_MAX) -> dict:
    """s: (hours, 4) summed window stats. delta_table's estimate, CI and tests."""
    b = s[:, 1] / s[:, 0]
    hw = 1.96 * np.sqrt((s[:, 2] - b * s[:, 1]) / (s[:, 3] - wins - 1) / s[:, 0])
    pooled = s[:, 1].sum() / s[:, 0].sum()
    spread = float(np.ptp(b))
    from_3h, from_2h = b.copy(), b.copy()           # hours 2, 3, 4 are 1-2, 2-3, 3-4 h since programming: either reading of "at hour 3"
    from_3h[-1] += STEP
    from_2h[1:] += STEP
    return {"ci_holds": bool((np.abs(b - pooled) <= hw).all()), "spread_ok": spread <= bound, "step_fails": float(min(np.ptp(from_3h), np.ptp(from_2h))) > bound}


def prepare(cfg: dict, leg: str, period_s: float = O.PERIOD_S) -> dict:
    """Fixed per leg: the projections noise_segments applies, as Q factors, and the statistic's weights."""
    G = cfg["legs"][leg]
    h, w = G["duration_h"], G["window_min"]
    n = int(h * L.HOUR / period_s)
    t = (np.arange(n) + 1) * period_s / L.HOUR
    m = t >= h - w / 60
    pre = (t >= L.NOISE_FROM_H) & ~m
    tm = t[m] - t[m].mean()
    idx = np.arange(pre.sum(), dtype=float)
    return {"n": n, "m": m, "pre": pre, "w": tm / (tm @ tm), "qw": np.linalg.qr(np.vander(tm, 2))[0], "qp": np.linalg.qr(np.vander(idx / idx.max(), 3))[0],
            "window_min": w, "period_s": period_s, "blocks": L.REFIT_BLOCKS + (int(w * 30 / period_s),), "delta": G["delta"], "nw_hour": int(L.HOUR / period_s), "hours": int(h) - 1}


def one_run(setup: dict, y: np.ndarray, stats: np.ndarray | None, rng, n_inner: int = N_INNER) -> dict:
    a, b = y[setup["pre"]], y[setup["m"]]
    segs = [a - setup["qp"] @ (setup["qp"].T @ a), b - setup["qw"] @ (setup["qw"].T @ b)]
    x = float(setup["w"] @ b)
    r = fast_oc(segs, setup["blocks"], setup["window_min"], setup["period_s"], rng, n_inner)
    out = {"stat": x, "runnable": r["runnable"]}
    if stats is not None:
        s = stats[rng.integers(0, len(stats), (setup["hours"], setup["nw_hour"]))].sum(1)
        out |= delta_from_stats(s, setup["nw_hour"])
    return out


def _init(cfg, on, off, stats) -> None:
    _W.update(cfg=cfg, on=on, off=off, stats=stats, setup={k: prepare(cfg, k) for k in cfg["legs"]})


def _chunk(job: tuple) -> dict:
    """Counts over one chunk of runs, each with a seed of its own."""
    leg, src, model, ids, base = job
    setup = _W["setup"][leg]
    blocks = C.BLOCKS[src]
    stats = _W["stats"] if setup["delta"] else None
    c = {"runs": 0, "inconclusive": 0, "settle_miss": 0, "settle_at_bad": 0, "ci_miss": 0, "spread_miss": 0, "step_caught": 0, "stat2": 0.0,
         "pass_ci": 0, "pass_spread": 0, "pass_ci_bad_p": 0, "pass_ci_bad_m": 0, "pass_spread_bad_p": 0, "pass_spread_bad_m": 0}
    for i in ids:
        rng = np.random.default_rng(np.random.SeedSequence((base, i)))
        y = O.noise_models(_W[src], blocks, rng)[model](setup["n"], 1)[0]
        r = one_run(setup, y, stats, rng)
        x = r["stat"]
        ok = r["runnable"]
        ci, spread = (r["ci_holds"], r["spread_ok"]) if stats is not None else (True, True)
        settle = abs(x) <= SETTLE
        bp, bm = abs(x + BAD) <= SETTLE, abs(x - BAD) <= SETTLE
        c["runs"] += 1
        c["stat2"] += x * x
        c["inconclusive"] += not ok
        c["settle_miss"] += not settle
        c["settle_at_bad"] += bp or bm
        c["ci_miss"] += not ci
        c["spread_miss"] += not spread
        c["step_caught"] += bool(r.get("step_fails", False))
        c["pass_ci"] += ok and settle and ci
        c["pass_spread"] += ok and settle and spread
        c["pass_ci_bad_p"] += ok and bp and ci
        c["pass_ci_bad_m"] += ok and bm and ci
        c["pass_spread_bad_p"] += ok and bp and spread
        c["pass_spread_bad_m"] += ok and bm and spread
    return {"key": (leg, src, model), **c}


def _table(c: dict, has_delta: bool) -> dict:
    n = c["runs"]
    rule = {}
    for name, k in (("ci_and_spread", "ci"), ("spread_only", "spread")):
        p = c[f"pass_{k}"] / n
        rule[name] = {"p_leg_pass_flat": p, "p_leg_pass_slope_0.2": max(c[f"pass_{k}_bad_p"], c[f"pass_{k}_bad_m"]) / n,
                      "false_inconclusive": c["inconclusive"] / n, "false_fail": max(1 - p - c["inconclusive"] / n, 0.0)}
    out = {"runs": n, "stat_sd": float(np.sqrt(c["stat2"] / n)), "p_settle_miss_flat": c["settle_miss"] / n, "rule": rule}
    if has_delta:
        out |= {"p_ci_miss_stable": c["ci_miss"] / n, "p_spread_miss_stable": c["spread_miss"] / n, "p_step_0.06_caught_by_spread": c["step_caught"] / n}
    return out


def worst(models: dict, rule: str) -> dict:
    v = [m["rule"][rule] for m in models.values()]
    pf = min(x["p_leg_pass_flat"] for x in v)
    pb = max(x["p_leg_pass_slope_0.2"] for x in v)
    return {"p_leg_pass_flat": pf, "p_leg_pass_slope_0.2": pb, "false_inconclusive": max(x["false_inconclusive"] for x in v), "false_fail": max(x["false_fail"] for x in v),
            "runnable": bool(pf >= O.P_JOINT_MIN and pb <= O.P_FAIL_MAX)}


def decide(leg1: dict, leg2: dict, config_rule: str, validation_ok: bool = True) -> dict:
    """RC-R3-3: spread only, no fallback. Any figure under its bar is a STOP. The config, whose sha binds the legs,
    must run this rule, and fast_oc must have held against the real OC. The retired CI rule is reported only."""
    s = worst(leg1, "spread_only")
    stable = min(1 - m["p_spread_miss_stable"] for m in leg1.values())
    step = min(m["p_step_0.06_caught_by_spread"] for m in leg1.values())
    spread_oc = {"p_stable_passes": stable, "p_step_0.06_fails": step, "ok": bool(stable >= P_STABLE_MIN and step >= P_STEP_FAIL_MIN)}
    rule = "spread_only"
    two = worst(leg2, rule)
    runnable = bool(s["runnable"] and two["runnable"] and spread_oc["ok"] and rule == config_rule and validation_ok)
    return {"delta_rule": rule, "config_delta_rule": config_rule, "config_matches": rule == config_rule, "fast_oc_validation_ok": validation_ok, "leg_1": s, "spread_rule_oc": spread_oc, "leg_2": two,
            "retired_ci_rule_leg_1_reported_only": worst(leg1, "ci_and_spread"), "runnable": runnable, "if_not_runnable": "STOP, report; no further window or rule change"}


def _validate_case(job: tuple) -> dict:
    """One synthetic leg through the real analyze_records, then fast_oc on the same series."""
    leg, src, model, mult, seed = job
    cfg = _W["cfg"]
    G = cfg["legs"][leg]
    rng = np.random.default_rng(np.random.SeedSequence((SEED, seed)))
    gen = O.noise_models(_W[src], C.BLOCKS[src], rng)[model]
    recs = L.synth_leg(cfg, leg, gen, rng, noise_mult=mult)
    res = L.analyze_records(recs, cfg, leg, N_INNER, seed=seed, report=False)
    s = L.series([r for r in recs if r["kind"] == "readout"], G["cm"], cfg["readout"]["drop_last"])
    t = s["t_h"]
    per = float(np.median(np.diff(t))) * L.HOUR
    f = fast_oc(L.noise_segments(t, s["y"], G["rule"], G["window_min"], G["duration_h"]), L.REFIT_BLOCKS + (int(G["window_min"] * 30 / res["period_s_median"]),), G["window_min"], res["period_s_median"], rng)
    a = res["oc_refit"]
    return {"leg": leg, "noise": f"{src}:{model}", "mult": mult, "period_s": per, "real_p0": a["worst_p_pass_true_0"], "fast_p0": f["p0"], "real_p2": a["worst_p_pass_true_0.2"], "fast_p2": f["p2"], "real_runnable": a["runnable"], "fast_runnable": f["runnable"]}


def load(cfg: dict) -> tuple:
    d = C.load_check_d()
    on, _ = O.residuals_at(d["on_segs"], d["on_period_s"], O.PERIOD_S)
    off, _ = O.residuals_at(d["off_segs"], d["off_period_s"], O.PERIOD_S)
    return on, off, window_stats(d["on_windows"], L.em_model()[0])


def run(cfg: dict, n_runs: int = N_RUNS, val_each: int = 12, procs: int | None = None) -> dict:
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    on, off, stats = load(cfg)
    rng = np.random.default_rng(SEED)
    w1 = cfg["legs"]["1"]["window_min"]
    single = {"cm_on_noise": O.oc(on, C.BLOCKS["on"], "slope", w1, O.PERIOD_S, rng), "cm_off_noise": O.oc(off, C.BLOCKS["off"], "slope", w1, O.PERIOD_S, rng)}
    grid = [("1", "on", m) for m in ("ar1", *[f"mbb_{k}" for k in C.BLOCKS["on"]])] + [("1", "off", m) for m in ("ar1", *[f"mbb_{k}" for k in C.BLOCKS["off"]])] + \
           [("2", "off", m) for m in ("ar1", *[f"mbb_{k}" for k in C.BLOCKS["off"]])]
    jobs = [(leg, src, m, list(range(a, min(a + CHUNK, n_runs))), abs(hash_key(leg, src, m))) for leg, src, m in grid for a in range(0, n_runs, CHUNK)]
    val = [(leg, src, m, mult, 1000 * i + j) for i, (leg, src, m, mult) in enumerate([("1", "on", "mbb_16", 1.0), ("1", "on", "ar1", 1.0), ("1", "off", "mbb_256", 1.0), ("1", "off", "mbb_256", 1.15), ("1", "off", "mbb_256", 1.3),
                                                                                         ("1", "off", "mbb_1024", 1.0), ("2", "off", "mbb_256", 1.0), ("2", "off", "mbb_256", 1.15), ("2", "off", "mbb_256", 1.3)]) for j in range(val_each)]
    counts: dict = {}
    with mp.Pool(procs or max((os.cpu_count() or 2) - 1, 1), _init, (cfg, on, off, stats)) as pool:
        for r in L.checkpointed(pool.imap, _chunk, jobs, "joint"):           # job order: a float sum and the key order must not depend on which worker finished first
            k = tuple(r.pop("key"))
            tot = counts.setdefault(k, dict.fromkeys(r, 0))
            for f, v in r.items():
                tot[f] += v
        checks = L.checkpointed(pool.imap, _validate_case, val, "joint_val") if val else []
    legs = {"1": {}, "2": {}}
    for (leg, src, m), c in counts.items():
        legs[leg][f"{src}:{m}"] = _table(c, leg == "1")
    agree = sum(c["real_runnable"] == c["fast_runnable"] for c in checks)
    max_p0 = max((abs(c["real_p0"] - c["fast_p0"]) for c in checks), default=None)
    max_p2 = max((abs(c["real_p2"] - c["fast_p2"]) for c in checks), default=None)
    val_ok = bool(checks and max_p0 <= VAL_TOL and max_p2 <= VAL_TOL)
    return {"n_runs_per_model": n_runs, "n_inner": N_INNER, "seed": SEED, "period_s": O.PERIOD_S,
            "cm_on_single_rule_oc": {"window_min": w1, **single},
            "legs": legs, "worst": {k: {r: worst(v, r) for r in ("ci_and_spread", "spread_only")} for k, v in legs.items()},
            "decision": decide(legs["1"], legs["2"], cfg["legs"]["1"]["delta_rule"], val_ok and n_runs >= N_RUNS),      # a small n or no validation is never RUNNABLE
            "fast_oc_validation": {"cases": checks, "verdict_agreement": f"{agree}/{len(checks)}", "max_abs_p0_diff": max_p0, "max_abs_p2_diff": max_p2, "tolerance": VAL_TOL, "ok": val_ok},
            "delta_scatter": "check D: Cochran p 0.36 over 24 boots, no excess between-boot delta scatter, so hours draw windows across boots",
            "limit": "Noise above 27 s (CM-on) and 600 s (CM-off) is in no model and each boot's quadratic is removed; hour-to-hour delta change is modelled as sampling only, so a real scatter would make p_ci_miss_stable and p_spread_miss_stable optimistic",
            "not_simulated": "analyze_records' data-quality FAILs (coverage, last readout, bad ops, T anchor) and its guards: they are not noise, and false_fail here excludes them"}


def hash_key(leg: str, src: str, model: str) -> int:
    """A base seed per (leg, noise model), stable across processes unlike hash()."""
    return int.from_bytes(f"{SEED}:{leg}:{src}:{model}".encode(), "little") % (2 ** 63)


def main(argv: list[str]) -> int:
    if argv[:1] != ["run"] or not L.CFG_PATH.exists():
        print(__doc__)
        return 2
    if not C._clean():
        return 2
    cfg = json.loads(L.CFG_PATH.read_text())
    out = {"check": "r3_drift_joint_oc", "tier": "analysis of existing MEASURED-HW data (check D), loaded dev host; simulated, extrapolated to the leg; no board", **C._stamp(), "config": C.D._rel(L.CFG_PATH)}
    body = run(cfg)
    out |= {"oc_sha256": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(), **body}
    p = C.RESULTS / f"{out['git_sha'][:7]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_drift_joint_oc.json"
    p.write_text(json.dumps(out, indent=1) + "\n", newline="\n")
    print(C.D._rel(p), json.dumps(out["decision"]))
    return 0 if out["decision"]["runnable"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

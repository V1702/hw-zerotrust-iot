"""L-07 (#8) re-verification: registered-constant loader, pure judges and OC checks (C-09, #30).

Judges take records the L-07 harness will write and return {"verdict": PASS|FAIL|INCONCLUSIVE|NOT-EVALUABLE, ...}.
FAIL and INCONCLUSIVE both mean STOP, no retry on that bitstream. Nothing here touches a board.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

from vlsi.r3.host import drift_oc
from vlsi.r3.host import prereg_oc_r3 as P
from vlsi.r3.host.oc_common import all_pass_oc, cp, runnable

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "config" / "r3_reverify_l07.json"
CHECKS = ("ring_lock", "puf_enrol", "puf_reliability", "calibration", "phase_a", "fail_closed", "recal_programming",
          "nonce_distinct", "xadc_vs_sysmon", "ref_cancellation", "check_c", "check_d", "check_e")
_SHA = re.compile(r"[0-9a-f]{64}")


class ReverifyConfigError(Exception):
    """The registered constants are unusable, or a record belongs to another bitstream: judge nothing."""


def load_config(path: Path | None = None) -> dict:
    cfg = json.loads(Path(path or CONFIG).read_text(encoding="utf-8"))
    for key in ("bitstream_sha256", "enrol_bitstream_sha256"):
        v = cfg.get(key)
        if not isinstance(v, str) or not _SHA.fullmatch(v):
            raise ReverifyConfigError(f"{key} is not a 64-hex SHA-256 ({v!r}); fill it from L-06 by amendment before data")
    missing = [c for c in CHECKS if c not in cfg]
    if missing:
        raise ReverifyConfigError(f"config lacks checks: {missing}")
    return cfg


def require_bitstream(cfg: dict, record_sha: str, variant: str = "prod") -> None:
    key = {"prod": "bitstream_sha256", "enrol": "enrol_bitstream_sha256"}.get(variant)
    if key is None:
        raise ReverifyConfigError(f"variant {variant!r} is not judged by L-07 (only prod and enrol)")
    if record_sha != cfg[key]:
        raise ReverifyConfigError(f"record is from bitstream {record_sha!r}, registered {variant} is {cfg[key]!r}")


# ---------------------------------------------------------------- deterministic judges (no probability: a planted-bad fixture must FAIL)
def _is(v, want) -> bool:
    """Exact match that never lets None or a bool stand in for a count."""
    return v is not None and not isinstance(v, bool) and v == want


def _verdict(ok: bool, **kw) -> dict:
    return {"verdict": "PASS" if ok else "FAIL", **kw}


def _names_ok(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)


def _ring_rec_ok(r) -> bool:
    """A ring record names its loop LUTs and pins (non-empty strings) and lists its fixed routes (strings, possibly none)."""
    return isinstance(r, dict) and all(_names_ok(r.get(k)) for k in ("luts", "pins", "routes")) and bool(r["luts"]) and bool(r["pins"])


def judge_ring_lock(lock: dict, routed: dict, n_rings: int = 17, ref: str = "u_ref", counts: dict | None = None, keys: list | None = None) -> dict:
    """Every locked ring (16 PUF/sensing + the reference ring) is routed exactly as locked; nothing unlocked, nothing missing.
    Both exports must carry real records; with keys the rings must be exactly the registered ones, with counts the registered totals."""
    incomplete = len(lock) != n_rings or ref not in lock
    empty = sorted(r for r in {*lock, *routed} if not _ring_rec_ok(lock.get(r, routed.get(r))) or not _ring_rec_ok(routed.get(r, lock.get(r))))
    missing = sorted(r for r in lock if r not in routed)
    moved = sorted(r for r in lock if r in routed and routed[r] != lock[r])
    extra = sorted(r for r in routed if r not in lock)
    key_bad = {}
    if keys is not None:
        key_bad = {"missing": sorted(set(keys) - set(lock)), "extra": sorted(set(lock) - set(keys))}
        key_bad = key_bad if key_bad["missing"] or key_bad["extra"] else {}
    mismatch = {}
    if counts and not empty:
        for key, field in (("loop_luts", "luts"), ("loop_pins", "pins"), ("fixed_routes", "routes")):
            got = sum(len(r[field]) for r in lock.values())
            if got != counts[key]:
                mismatch[key] = got
    return _verdict(not (incomplete or missing or moved or extra or empty or mismatch or key_bad), missing=missing, moved=moved, extra=extra,
                    lock_incomplete=incomplete, empty_records=empty, count_mismatch=mismatch, key_mismatch=key_bad)


FAIL_CLOSED_RULES = {
    "uncal_refused": lambda r: (r.get("ack") == "REFUSED" and r.get("ack_mac_ok") is True and r.get("state") == "QUARANTINED"
                                and _is(r.get("out_open"), 0) and _is(r.get("ct_released_delta"), 0)),
    "no_con": lambda r: (r.get("ack") == "EXECUTED" and r.get("state") == "DEGRADED" and _is(r.get("cm_bit"), 1)
                         and _is(r.get("calibrated"), 1) and _is(r.get("out_open"), 0) and _is(r.get("ct_released_delta"), 0)
                         and isinstance(r.get("ops"), int) and not isinstance(r.get("ops"), bool) and r["ops"] > 0),
    "unlocked_calib_refused": lambda r: r.get("ack") == "REFUSED" and _is(r.get("pn_lock"), 0),
}


def judge_fail_closed(recs: list[dict]) -> dict:
    """One boolean per rule; a rule with no record is False. PASS iff every rule holds."""
    rules = {name: bool([r for r in recs if r.get("rule") == name]) and all(g(r) for r in recs if r.get("rule") == name)
             for name, g in FAIL_CLOSED_RULES.items()}
    return _verdict(all(rules.values()), rules=rules)


RECAL_RULES = {
    "closed_before_calib": lambda p: _is(p.get("out_open_before_calib"), 0),
    "nonce_locked": lambda p: _is(p.get("pn_lock"), 1),
    "stale_refused": lambda p: p.get("stale_calib_refused") is True,
    "fresh_trusted": lambda p: p.get("fresh_calib_trusted") is True,
}


def judge_recal(progs: list[dict], n: int) -> dict:
    """Recalibration at programming: output closed and nonce locked before CALIB, the previous programming's CALIB refused,
    a fresh one accepted. Fewer than n programmings is a FAIL, never a PASS on fewer samples."""
    bad = [i for i, p in enumerate(progs) if not all(g(p) for g in RECAL_RULES.values())]
    return _verdict(len(progs) >= n and not bad, n=len(progs), n_required=n, bad=bad)


def _distinct(xs: list) -> bool:
    return len(set(xs)) == len(xs)


def _nonzero(x: int) -> bool:
    return x != 0


def judge_nonce(progs: list[dict], n: int) -> dict:
    """Per-programming nonce: every read is a nonzero int (None counts as a failed read) and all are distinct.
    Limit: n reads cannot show more than about log2(n) + 2 bits of entropy, so no entropy figure is claimed."""
    vals = [p.get("pnonce") for p in progs]
    bad = [i for i, v in enumerate(vals) if not isinstance(v, int) or isinstance(v, bool) or not _nonzero(v)]
    good = [v for i, v in enumerate(vals) if i not in bad]
    duplicates = sorted({v for v in good if good.count(v) > 1})
    return _verdict(len(progs) >= n and not bad and _distinct(good), n=len(progs), n_required=n, bad=bad, duplicates=duplicates)


def judge_puf_enrol(rec: dict) -> dict:
    """PUF re-enrolment on the enrol bitstream: enrolment done, helper data written, key not all-zero. A missing field fails."""
    need = ("enrolled", "helper_written", "key_nonzero")
    return _verdict(all(rec.get(k) is True for k in need), fields={k: rec.get(k) is True for k in need})


# ---------------------------------------------------------------- statistical judges and their OC checks (SW-SYNTHETIC)
def _le(a: float, b: float) -> bool:
    """a <= b at 1e-9, so float representation cannot flip a registered boundary. NaN compares False."""
    return bool(round(a, 9) <= round(b, 9))


def _finite(x) -> bool:
    return isinstance(x, (int, float, np.floating)) and not isinstance(x, bool) and math.isfinite(x)


def _section(cfg: dict, name: str) -> dict:
    return cfg[name]


# -- PUF reliability (D-1)
PUF_RULES = {
    "key_nonzero": lambda b: _is(b.get("key_is_zero"), 0),
    "ack_mac": lambda b: b.get("ack_mac_ok") is True,
}


def judge_puf(boots: list[dict], n: int) -> dict:
    """n/n production boots reconstruct the key: key not all-zero and ack MAC verified. Fewer than n boots is a FAIL."""
    bad = [i for i, b in enumerate(boots) if not all(g(b) for g in PUF_RULES.values())]
    return _verdict(len(boots) >= n and not bad, n=len(boots), n_required=n, bad=bad)


def puf_oc(n: int) -> dict:
    """Binomial, independent boots. The gate only detects a per-boot fail rate >= detects_fail_rate_ge; that is its limit,
    not a reliability figure."""
    return {"p_pass_at_0.001": all_pass_oc(n, 0.001), "p_pass_at_0.14": all_pass_oc(n, 0.14),
            "detects_fail_rate_ge": 1.0 - 0.05 ** (1.0 / n)}


# -- calibration per block size (D-3): the check D direct-estimation rule
CAL_RULES = {
    "ops_min": lambda s, c: s["n"] >= c["ops_min"],
    "mean_tol": lambda s, c: _le(abs(s["offset"]), c["mean_tol"]),
    "hw_max": lambda s, c: _le((s["hi"] - s["lo"]) / 2, c["hw_max"]),
    "abs_bound": lambda s, c: _le(max(abs(s["lo"]), abs(s["hi"])), c["abs_bound"]),
}


def judge_calibration_stats(offset: float, lo: float, hi: float, n: int, cfg: dict) -> dict:
    """offset = mean(fresh ops) - centre; [lo, hi] its CI95; n the fresh ops. cfg is the config's "calibration" section."""
    s = {"offset": offset, "lo": lo, "hi": hi, "n": n}
    rules = {k: bool(g(s, cfg)) for k, g in CAL_RULES.items()}
    return _verdict(all(rules.values()), rules=rules, **s)


def batch_means_ci(x: np.ndarray, batch: int = 256) -> tuple[float, float]:
    """CI95 of the mean by batch means: cheap enough for 10,000 simulations; checked against cm_shift.mean_ci in a test."""
    x = np.asarray(x, float)
    k = x.size // batch
    bm = x[:k * batch].reshape(k, batch).mean(axis=1)
    se = bm.std(ddof=1) / math.sqrt(k)
    return float(x.mean() - 1.96 * se), float(x.mean() + 1.96 * se)


def judge_calibration(ops: np.ndarray, centre: float, cfg: dict, ci_fn=None, rng=None) -> dict:
    """Harness path: a NaN op fails; the CI is cm_shift.mean_ci (widest of 4 block lengths) unless ci_fn is given."""
    x = np.asarray(ops, float)
    if not np.isfinite(x).all():
        return {"verdict": "FAIL", "reason": "non-finite op in the record"}
    if ci_fn is None:
        from vlsi.r3.host import cm_shift
        r = rng or np.random.default_rng(4242)
        ci_fn = lambda a: tuple(cm_shift.mean_ci(a, r)["ci95"])
    lo, hi = ci_fn(x)
    return judge_calibration_stats(float(x.mean() - centre), lo - centre, hi - centre, int(x.size), cfg)


def calibration_oc(cfg: dict, rng, n_sim: int = 10_000, phi: float = 0.5, sd: float = 1.64, batch: int = 250) -> dict:
    """AR(1) noise (leg-1 / check D scale, labelled in the runner). The centre carries its own error, sd hw_max / 1.96."""
    n = cfg["ops_min"]
    out = {}
    for name, off in (("offset0", 0.0), ("offset0.6", 0.6), ("offset1", 1.0)):
        passed = done = 0
        while done < n_sim:
            b = min(batch, n_sim - done)
            x = drift_oc.ar1_series(phi, sd, n, b, rng)
            ce = rng.normal(0, cfg["hw_max"] / 1.96, b)
            for row, c in zip(x, ce):
                lo, hi = batch_means_ci(row)
                passed += judge_calibration_stats(row.mean() + off - c, lo + off - c, hi + off - c, n, cfg)["verdict"] == "PASS"
            done += b
        out[f"p_pass_{name}"] = passed / n_sim
    out["runnable"] = runnable(out["p_pass_offset0"], out["p_pass_offset1"], 0.95, 0.05)
    out["noise"] = {"model": "AR(1)", "phi": phi, "sd": sd, "ci": "batch means 256 (approximates cm_shift.mean_ci)"}
    return out


# -- XADC vs JTAG hw_sysmon (D-6)
def simulate_xadc_pairs(bias: float, n: int, sd: float, rng, lsb: float = 0.1230) -> list[tuple]:
    """(xadc_c, sysmon_c, sample_counter): a slowly wandering die T, each reading quantised to lsb, xadc biased."""
    t = 40.0 + np.cumsum(rng.normal(0, 0.05, n))
    q = lambda v: np.round(v / lsb) * lsb
    xa, sy = q(t + bias + rng.normal(0, sd, n)), q(t + rng.normal(0, sd, n))
    return [(float(a), float(b), i) for i, (a, b) in enumerate(zip(xa, sy))]


def _xadc_obs(pairs: list[tuple]) -> dict:
    bad = [i for i, p in enumerate(pairs) if not (_finite(p[0]) and _finite(p[1]))]
    stale = [i for i in range(len(pairs)) if i > 0 and not (isinstance(pairs[i][2], int) and isinstance(pairs[i - 1][2], int)
                                                           and pairs[i][2] > pairs[i - 1][2])]
    d = np.array([p[0] - p[1] for i, p in enumerate(pairs) if i not in bad], float)
    mean = float(d.mean()) if d.size else float("nan")
    se = float(d.std(ddof=1) / math.sqrt(d.size)) if d.size > 1 else float("nan")
    return {"n": len(pairs), "bad": bad, "stale": stale, "mean": mean, "se": se}


XADC_RULES = {
    "n_min": lambda o, c: o["n"] >= c["n_pairs_min"],
    "finite": lambda o, c: not o["bad"],
    "counter_advances": lambda o, c: not o["stale"],
    "bias_in_tol": lambda o, c: _le(abs(o["mean"]) + 1.96 * o["se"], c["xadc_tol_c"]),
}


def _xadc_core(pairs: list[tuple], c: dict) -> dict:
    o = _xadc_obs(pairs)
    rules = {k: bool(g(o, c)) for k, g in XADC_RULES.items()}
    return _verdict(all(rules.values()), rules=rules, **o)


def judge_xadc(pairs: list[tuple], cfg: dict) -> dict:
    """Paired reads in a separate window: CI95 of the mean difference inside +-xadc_tol_c, the sample counter advances on
    every read, a None or NaN read is a failed sample, fewer than n_pairs_min pairs is a FAIL."""
    return _xadc_core(pairs, _section(cfg, "xadc_vs_sysmon"))


def xadc_oc(c: dict, rng, n_sim: int = 10_000, sd: float = 0.15) -> dict:
    n = c["n_pairs_min"]
    p0 = float(np.mean([_xadc_core(simulate_xadc_pairs(0.0, n, sd, rng, c["xadc_lsb_c"]), c)["verdict"] == "PASS" for _ in range(n_sim)]))
    p1 = float(np.mean([_xadc_core(simulate_xadc_pairs(1.5, n, sd, rng, c["xadc_lsb_c"]), c)["verdict"] == "PASS" for _ in range(n_sim)]))
    return {"p_pass_bias0": p0, "p_pass_bias1.5": p1, "runnable": runnable(p0, p1, 0.95, 0.05),
            "noise": {"sd_per_read_c": sd, "lsb_c": c["xadc_lsb_c"], "n_pairs": n}}


# -- reference-ring cancellation (D-7): the temp-step C1 rule applied to b0_diff
REF_RULES = {
    "k_hw": lambda o, c: _le(o["k_hw"], c["k_hw_max"]),
    "k_upper": lambda o, c: _le(abs(o["k"]) + o["k_hw"], c["k_upper_max"]),
}


def diff_k_check(s: dict, rng, n_boot: int = 300) -> dict:
    """k (counts/degC) and its CI95 half-width from a temperature-step schedule: the k part of prereg_oc_r3.temp_step_check
    (same fit, same 10-minute residual block bootstrap), without its plateau/approach bootstraps that the D-7 rule does not use."""
    kp = s["keep"]
    m, T, y = s["m"][kp], s["T"][kp], s["y"][kp]
    c, b, k = P._fit(m, T, y)
    fit = c + b * m / 60 + k * T
    e = y - fit
    blocks = np.array_split(np.arange(m.size), max(m.size // 10, 2))
    kb = []
    for _ in range(n_boot):
        es = np.concatenate([e[blocks[i]] for i in rng.integers(len(blocks), size=len(blocks))])[:m.size]
        kb.append(P._fit(m, T, fit + np.resize(es, m.size))[2])
    return {"k": float(k), "k_hw": float(np.diff(np.percentile(kb, [2.5, 97.5]))[0] / 2)}


REG_SCHEDULE = tuple(P.SCHEDULE)           # the registered plateau levels of one cycle, fixed at import
MIN_KEPT_PER_PLATEAU = 10                   # settled readings a plateau must keep (of 30)


def _ref_not_estimable(s: dict, c: dict) -> str | None:
    """k is only estimable if every plateau of every registered cycle kept settled readings, each at its registered level (warm above
    base above cool by half a step at least), and the design is full rank."""
    kp = s["keep"]
    m, T = s["m"][kp], s["T"][kp]
    plat = s.get("plateau")
    if plat is None:
        return "no plateau index: the schedule coverage cannot be checked"
    pl = np.asarray(plat)[kp]
    n_exp = len(REG_SCHEDULE) * int(c.get("cycles", 1))
    bad = np.flatnonzero(np.floor(m / P.PLATEAU_MIN).astype(int) != pl)           # every kept row feeds the means, the fit and the bootstrap
    if bad.size:
        return f"{bad.size} kept reading(s) lie outside their labeled plateau's {P.PLATEAU_MIN}-minute window"
    # distinct settled acquisition minutes per plateau, each inside its own registered 30-minute window (a repeated timestamp is one reading)
    slot = np.floor(m)                                       # the registered acquisition slot is one minute: sub-minute timestamps share it
    got = {int(p): int(np.unique(slot[(pl == p) & (m >= p * P.PLATEAU_MIN) & (m < (p + 1) * P.PLATEAU_MIN)]).size) for p in np.unique(pl)}
    short = [p for p in range(n_exp) if got.get(p, 0) < MIN_KEPT_PER_PLATEAU]
    if short or set(got) - set(range(n_exp)):
        return (f"plateau coverage: need {MIN_KEPT_PER_PLATEAU} distinct settled minutes inside each of the {n_exp} registered plateaus "
                f"({int(c.get('cycles', 1))} cycle(s)); short or unexpected: {short or sorted(set(got) - set(range(n_exp)))}")
    if np.unique(slot).size != slot.size:
        return f"repeated acquisition slots: {slot.size - np.unique(slot).size} kept reading(s) repeat a one-minute slot (one record per slot)"
    lvl = np.array([REG_SCHEDULE[p % len(REG_SCHEDULE)] for p in range(n_exp)])
    mean = np.array([T[pl == p].mean() for p in range(n_exp)])
    base, half = mean[lvl == 0].mean(), 0.5 * P.STEP_C
    if not (np.all(mean[lvl > 0] >= base + half) and np.all(mean[lvl < 0] <= base - half)):
        return "plateau temperatures do not follow the registered warm/base/cool levels"
    if np.linalg.matrix_rank(np.column_stack([np.ones(m.size), m, T]), tol=1e-8 * max(float(np.ptp(T)), 1.0) * max(float(np.ptp(m)), 1.0)) < 3:
        return "temperature is collinear with time and the constant (rank-deficient design)"
    return None


def judge_ref_cancellation(s: dict, cfg: dict, rng, n_boot: int = 300) -> dict:
    """b0_diff must not follow temperature: k_diff CI95 half-width <= k_hw_max AND |k_diff| CI95 upper <= k_upper_max."""
    c = _section(cfg, "ref_cancellation")
    why = _ref_not_estimable(s, c)
    if why:
        return {"verdict": "INCONCLUSIVE", "reason": why}
    o = diff_k_check(s, rng, n_boot)
    rules = {k: bool(g(o, c)) for k, g in REF_RULES.items()}
    return _verdict(all(rules.values()), rules=rules, **o)


def schedule_cycles(c: dict, k: float, resid: np.ndarray, rng, k_dn: float | None = None) -> dict:
    """prereg_oc_r3.schedule over c['cycles'] repeats of the registered 8-plateau cycle (it reads the module's SCHEDULE)."""
    old = P.SCHEDULE
    P.SCHEDULE = REG_SCHEDULE * int(c.get("cycles", 1))
    try:
        return P.schedule(k, k if k_dn is None else k_dn, 0.0, resid, rng)
    finally:
        P.SCHEDULE = old


def ref_oc(resid: np.ndarray, c: dict, rng, n_sim: int = 1000, n_boot: int = 200) -> dict:
    """k grid (0, k_upper_max, k_phase_a) on the registered cycles. Pass at k = 0, fail at Phase A's k; the middle point is reported without a bar."""
    ps = {}
    for name, k in (("k0", 0.0), (f"k{c['k_upper_max']:g}", c["k_upper_max"]), (f"k{c['k_phase_a']:g}", c["k_phase_a"])):
        ps[f"p_pass_{name}"] = float(np.mean([judge_ref_cancellation(schedule_cycles(c, k, resid, rng), {"ref_cancellation": c}, rng, n_boot)["verdict"] == "PASS"
                                              for _ in range(n_sim)]))
    ps["runnable"] = runnable(ps["p_pass_k0"], ps[f"p_pass_k{c['k_phase_a']:g}"], 0.95, 0.05)
    return ps


# -- Phase A regime characterisation (classification verbatim from config/r3_regime_char.json; verdict mapping = D-12, PROPOSED)
REGIME_CHAR = REPO / "config" / "r3_regime_char.json"
PHASE_A_OUTCOMES = ("VOID", "INCONCLUSIVE", "NOT_REPRODUCED", "COMMON", "CM_SPECIFIC")
PHASE_A_VERDICT = {"NOT_REPRODUCED": "PASS", "COMMON": "FAIL", "CM_SPECIFIC": "FAIL", "VOID": "INCONCLUSIVE", "INCONCLUSIVE": "INCONCLUSIVE"}


def phase_a_constants() -> dict:
    d = json.loads(REGIME_CHAR.read_text(encoding="utf-8"))["decision"]
    return {k: d[k] for k in ("materiality_counts_per_op", "readout_min_counts_per_op", "max_bad_frac")}


def _material(d_on: float, c: dict) -> bool:
    return abs(d_on) >= c["materiality_counts_per_op"]


def judge_phase_a(rec: dict) -> dict:
    """Order as registered: VOID, INCONCLUSIVE, then the rule. rec fields: complete, positive_control_ok, guards_ok,
    contrasts_finite, perturbed_flips_outcome, bad_frac_max, D_on, DD_ci."""
    c = phase_a_constants()
    d_on, ci = rec.get("D_on"), rec.get("DD_ci") or [None, None]
    void = not (rec.get("complete") is True and rec.get("positive_control_ok") is True and rec.get("guards_ok") is True
                and rec.get("contrasts_finite") is True and _finite(d_on) and all(_finite(v) for v in ci))
    if void:
        out = "VOID"
    elif rec.get("perturbed_flips_outcome") is True or not _le(rec.get("bad_frac_max", float("nan")), c["max_bad_frac"]):
        out = "INCONCLUSIVE"
    elif not _material(d_on, c):
        out = "NOT_REPRODUCED"
    else:
        out = "COMMON" if ci[0] <= 0 <= ci[1] else "CM_SPECIFIC"
    return {"verdict": PHASE_A_VERDICT[out], "outcome": out}


# -- check E: the on-die verdict path (D-8)
def judge_check_e(on_die: list[bool], replay: list[bool], primary_mean: float, blk_sel: int, cfg: dict) -> dict:
    """PASS iff e_minutes on-die ALARM minutes reach CP95 lower >= e_lo_bar AND the on-die verdict equals the offline replay on
    every minute. NOT-EVALUABLE if |primary mean| is inside the detector's MDS for this block size."""
    c = _section(cfg, "check_e")
    mds = c["mds"].get(str(blk_sel))
    if mds is None:
        raise ReverifyConfigError(f"no MDS registered for blk_sel {blk_sel}")
    n = len(on_die)
    if not all(isinstance(v, (bool, np.bool_)) for v in (*on_die, *replay)):
        return {"verdict": "FAIL", "reason": "on-die or replay minute is not a boolean record", "minutes": n}
    if len(replay) != n:
        return {"verdict": "FAIL", "reason": "on-die and replay minute counts differ", "minutes": n}
    if not _finite(primary_mean) or abs(primary_mean) < mds:
        return {"verdict": "NOT-EVALUABLE", "minutes": n, "mds": mds}
    disagree = [i for i in range(n) if bool(on_die[i]) != bool(replay[i])]
    lo = cp(int(sum(bool(v) for v in on_die)), n)[0] if n else 0.0
    ok = not disagree and n >= c["e_minutes"] and lo >= c["e_lo_bar"]
    return _verdict(ok, minutes=n, alarmed=int(sum(bool(v) for v in on_die)), cp95_lo=lo, disagree=disagree, mds=mds)


# ---------------------------------------------------------------- checks C and D re-registered for the new bitstream (D-9)
def load_cm_v2(which: str, path: Path | None = None) -> dict:
    """The v2 config of check C or D. Refuses an unpinned bitstream and a file that does not name what it supersedes."""
    if which not in ("c", "d"):
        raise ReverifyConfigError(f"no such check: {which!r}")
    cfg = json.loads(Path(path or REPO / "config" / f"r3_cm_check_{which}_v2.json").read_text(encoding="utf-8"))
    if not (isinstance(cfg.get("bitstream_sha256"), str) and _SHA.fullmatch(cfg["bitstream_sha256"])):
        raise ReverifyConfigError(f"check {which.upper()} v2 bitstream_sha256 is not a 64-hex SHA-256")
    if cfg.get("version") != 2 or cfg.get("supersedes") != f"config/r3_cm_check_{which}.json":
        raise ReverifyConfigError(f"check {which.upper()} v2 does not name the file it supersedes")
    return cfg


STAND_IN_CAL = {"c": "vlsi/reports/r3_rule_v2_calibration_6698a72d47d453be.json",
                "d": "vlsi/reports/r3_rule_v2_calibration_6698a72d47d453be_check_d.json"}


def cm_oc(which: str, n_runs: int | None = None) -> dict:
    """The harness's own registered power check (cm_check_c.power_check / cm_check_d.power_check) run on the v2 config.
    The new bitstream has no calibration before L-07, so the committed 6698a72d calibration stands in; the same check is
    re-run by the harness on the new committed calibration and refuses to start if it is not met."""
    from vlsi.r3.host import cm_check_c, cm_check_d
    cfg = load_cm_v2(which)
    if n_runs:
        cfg["power_check"] = dict(cfg["power_check"], n_runs=n_runs)
    cal = json.loads((REPO / STAND_IN_CAL[which]).read_text(encoding="utf-8"))
    out = cm_check_c.power_check(cal, cfg) if which == "c" else cm_check_d.power_check(cal, cfg)
    p = out["correct"]["p_pass"] if which == "c" else out["p_correct_passes"]
    return {"which": which, "p_pass_correct": float(p), "p_pass_old_rule": float(out["old_rule"]["p_pass"]), "requirements": out["requirements"], "discriminable": out["discriminable"],
            "runnable": bool(out["met"]), "n_runs": cfg["power_check"]["n_runs"], "tier": "SW-SYNTHETIC",
            "calibration_source": "6698a72d stand-in (no calibration exists for the new bitstream before L-07)"}

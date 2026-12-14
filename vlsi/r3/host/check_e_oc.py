"""Check E (D-8) OC at the rebuilt block sizes, software only (C-09, #30 review).

The offline replay of the rebuilt detector's rung 1 and window rule over a SYNTHETIC CONTIGUOUS op stream: blocks of 11 << blk_sel ops are cut
from one continuous stream per minute (leg 1's readouts hold 61 ops, fewer than the 88 of blk_sel 3, and its snapshots are ~1.3e7 cycles
apart, so measured snapshots cannot be joined into blocks). The stream keeps the measured per-readout op counts and op types t and draws each
op's noise from the calibrated model variance v = sr2 + em[t] se2 (independent ops: ASSUMPTION, no within-readout autocorrelation is claimed).
A block hits iff S^2 var_off > thr^2 V, and a minute reaches ALARM iff N_ALARM hits fall in W consecutive blocks; the replay equals
r3_ref.DetectorRef (the software reference of detector_r3.sv) stream for stream (tests/unit/test_check_e_oc.py). The verdict is the registered
rule, judge_check_e, with the on-die bits equal to the replay (that equality is not testable offline).
Differential noise: the rebuilt path judges b0_diff = ring - u_ref, sqrt(2) x one ring's noise, and calibrates on it, so the detector's hit
statistic is scale-free and its effect is diluted: d_alarm = d / diff_scale (effective_effect); the judged pair differences carry the effect d
in counts with the minute noise scaled by diff_scale. The runnable decision is taken at diff_scale = sqrt(2).
Tier: SW-SYNTHETIC planted effects on a synthetic stream shaped by MEASURED-HW 6698a72d leg 1 counts; not the new bitstream.
"""
from __future__ import annotations

import numpy as np

from vlsi.r3.host import prereg_oc_r3 as P
from vlsi.r3.host import reverify_l07 as R

N_ALARM, WIN = P.N_ALARM, 16
ELIGIBLE_D = -12.0            # counts: the effect ladder's rung above both registered MDS (8.75 at blk_sel 0, 3.3 at 3)
N_SIM = 10_000                # the registered bars (d = 0 and the eligible effect): RC-R3-1
N_SIM_REPORT = 2_000          # the MDS rung is reported without a bar
DIFF_SCALES = (1.0, 2.0 ** 0.5)
SWEEP_GRIDS = {0: (7.0, 13.0), 3: (2.5, 8.0)}    # counts, 0.25 steps: brackets each block size's cliff
SWEEP_STREAMS, SWEEP_RUNS, SWEEP_STEP = 4, 60, 0.25
SEED = 20261213


def block_size(blk_sel: int) -> int:
    return 11 << blk_sel


def effective_effect(d: float, diff_scale: float) -> float:
    """The planted effect in units of the (calibrated) noise: b0_diff noise is diff_scale x one ring's and the detector is calibrated on it."""
    return d / diff_scale


def stream_of(by_window: list[list[dict]], k: dict, seed: int = SEED) -> dict:
    """A synthetic contiguous op stream with the measured readouts' op counts and types: b ~ N(0, v) per op (centre 0), v the model variance;
    op_at[i] = index of readout i's first op."""
    t = [np.array([o["t"] for o in w], int) for w in by_window]
    tt = np.concatenate(t)
    v = k["sr2"] + k["em"][tt] * k["se2"]
    b = np.random.default_rng([seed, 1]).normal(0.0, np.sqrt(v))
    return {"b": b, "v": v, "op_at": np.concatenate([[0], np.cumsum([x.size for x in t])])}


def block_hits(st: dict, k: dict, i0: int, i1: int, c: float, d: float, nblk: int) -> np.ndarray:
    """Rung-1 hit of every full block of the minute's op stream (readouts i0..i1-1, ops offset by d, centre c)."""
    a, z = st["op_at"][i0], st["op_at"][i1]
    n = (z - a) // nblk
    sl = slice(a, a + n * nblk)
    s = st["b"][sl].reshape(n, nblk).sum(1) + nblk * (d - c)
    vb = st["v"][sl].reshape(n, nblk).sum(1)
    return s * s * k["var_off"] > k["thr"] ** 2 * vb


def minute_alarmed(st: dict, k: dict, i0: int, i1: int, c: float, d: float, nblk: int) -> bool:
    """ALARM iff N_ALARM block hits fall in WIN consecutive blocks of the minute's op stream."""
    hit = block_hits(st, k, i0, i1, c, d, nblk).astype(int)
    n = hit.size
    if n < N_ALARM:
        return False
    cs = np.concatenate([[0], np.cumsum(hit)])
    w = min(WIN, n)
    return bool(np.any(cs[w:] - cs[:-w] >= N_ALARM))


def pairs_run(t, y, st: dict, k: dict, rng, d: float, nblk: int, n: int = P.N_PAIRS, d_alarm: float | None = None) -> dict:
    """d: the planted effect in b0 counts (the judged pair differences); d_alarm: the same effect in calibrated-noise units for the detector (default d)."""
    da = d if d_alarm is None else d_alarm
    t0 = rng.uniform(t[0] + P.S.WARM_H + P.ANCHOR_MIN / 60, t[-1] - n * P.G.PAIR_H)
    a0, a1 = np.searchsorted(t, [t0 - P.ANCHOR_MIN / 60, t0])
    c = float(st["b"][st["op_at"][a0]:st["op_at"][a1]].mean())
    diffs, alarmed = [], []
    for a in t0 + np.arange(n) * P.G.PAIR_H:
        i0, im, i1 = np.searchsorted(t, [a, a + P.G.PAIR_H / 2, a + P.G.PAIR_H])
        (on, off) = ((i0, im), (im, i1)) if rng.random() < 0.5 else ((im, i1), (i0, im))
        diffs.append(y[on[0]:on[1]].mean() + d - y[off[0]:off[1]].mean())
        alarmed.append(minute_alarmed(st, k, on[0], on[1], c, da, nblk))
    return {"diffs": np.array(diffs), "alarmed": alarmed}


def ladder(t, y, st: dict, k: dict, cfg: dict, blk_sel: int, n_sim: int = N_SIM, seed: int = SEED, diff_scale: float = 1.0,
           n_report: int = N_SIM_REPORT) -> dict:
    """P(check E verdict) at d = 0, -MDS and the eligible effect, for one block size and noise scale, by the registered rule."""
    mds = cfg["check_e"]["mds"][str(blk_sel)]
    rng, out = np.random.default_rng([seed, blk_sel, int(diff_scale * 1000)]), {}
    y, t_ = np.asarray(y, float), np.asarray(t, float)
    trend = np.polyval(np.polyfit(t_, y, 2), t_)
    y = trend + diff_scale * (y - trend)                                                # b0_diff readout noise: diff_scale x one ring's
    floor = cfg["check_e"]["eligible_floor"][str(blk_sel)]
    for d, n in ((0.0, n_sim), (ELIGIBLE_D, n_sim), (-floor, n_sim), (-mds, min(n_report, n_sim))):
        v = {"PASS": 0, "FAIL": 0, "NOT-EVALUABLE": 0}
        alarmed = []
        for _ in range(n):
            r = pairs_run(t, y, st, k, rng, d, block_size(blk_sel), d_alarm=effective_effect(d, diff_scale))
            a = [bool(x) for x in r["alarmed"]]
            v[R.judge_check_e(a, a, float(P.G.verdict(r["diffs"])["mean"]), blk_sel, cfg)["verdict"]] += 1
            alarmed.append(sum(a))
        out[f"d_{d:g}"] = {f"p_{k_}": c / n for k_, c in v.items()} | {"median_minutes_alarmed": float(np.median(alarmed)), "n_sim": n,
                                                                         "effective_d": effective_effect(d, diff_scale)}
    return {"blk_sel": blk_sel, "block_ops": block_size(blk_sel), "mds": mds, "diff_scale": diff_scale, "oc": out, "n_sim": n_sim, "n_pairs": P.N_PAIRS,
            "p_pass_at_eligible": out[f"d_{ELIGIBLE_D:g}"]["p_PASS"], "p_pass_at_zero": out["d_0"]["p_PASS"],
            "p_pass_at_mds": out[f"d_{-mds:g}"]["p_PASS"], "floor": floor, "p_fail_at_floor": out[f"d_{-floor:g}"]["p_FAIL"]}


def all_alarmed_rate(t, y, by_window, k: dict, blk_sel: int, d: float) -> float:
    """P(every one of the N_PAIRS minutes reaches ALARM) at |effect| d counts and noise x sqrt(2), over SWEEP_STREAMS
    independent synthetic streams x SWEEP_RUNS window starts."""
    t, y = np.asarray(t, float), np.asarray(y, float)
    trend = np.polyval(np.polyfit(t, y, 2), t)
    y2, scale = trend + DIFF_SCALES[-1] * (y - trend), DIFF_SCALES[-1]
    hits = 0
    for seed in range(SWEEP_STREAMS):
        st = stream_of(by_window, k, seed=2000 + seed)
        rng = np.random.default_rng([11, blk_sel, seed, int(d * 100)])
        hits += sum(all(pairs_run(t, y2, st, k, rng, -d, block_size(blk_sel), d_alarm=-d / scale)["alarmed"]) for _ in range(SWEEP_RUNS))
    return hits / (SWEEP_STREAMS * SWEEP_RUNS)


def floor_sweep(t, y, by_window, k: dict, blk_sel: int) -> dict:
    """The eligibility floor's derivation: the first grid effect from which every run of every stream alarms on all minutes."""
    lo, hi = SWEEP_GRIDS[blk_sel]
    rates = {float(d): all_alarmed_rate(t, y, by_window, k, blk_sel, float(d)) for d in np.arange(lo, hi + SWEEP_STEP / 2, SWEEP_STEP)}
    ok = [d for d in rates if all(rates[x] == 1.0 for x in rates if x >= d)]
    return {"blk_sel": blk_sel, "p_all_alarmed_by_effect": {f"{d:g}": r for d, r in rates.items()}, "derived_floor": min(ok) if ok else None,
            "n_streams": SWEEP_STREAMS, "n_runs": SWEEP_RUNS, "diff_scale": DIFF_SCALES[-1]}


def check_e_oc(t, y, st: dict, k: dict, cfg: dict, n_sim: int = N_SIM, n_report: int = N_SIM_REPORT) -> dict:
    """RUNNABLE iff, at every registered block size and at the decision scale sqrt(2), P(PASS | eligible effect) >= 0.90,
    P(PASS | no effect) <= 0.05 and P(FAIL | effect at the eligible floor) <= 0.05 (a FAIL of the reference replay is a false
    STOP). The one-ring scale (x1) is reported beside it."""
    by, dec = {}, DIFF_SCALES[-1]
    for scale in DIFF_SCALES:
        by[f"x{scale:.4g}"] = {str(b): ladder(t, y, st, k, cfg, int(b), n_sim, diff_scale=scale, n_report=n_report) for b in cfg["check_e"]["mds"]}
    ok = all(v["p_pass_at_eligible"] >= 0.90 and v["p_pass_at_zero"] <= 0.05 and v["p_fail_at_floor"] <= 0.05 for v in by[f"x{dec:.4g}"].values())
    return {"by_scale": by, "decision_scale": f"x{dec:.4g}", "eligible_effect": ELIGIBLE_D, "runnable": bool(ok),
            "limit": "the on-die == replay equality is deterministic and not in this OC; ops are independent draws of the calibrated variance (no autocorrelation "
                     "claimed); leg 1 had no waster; blocks are cut from a synthetic contiguous stream, not die-aligned"}

"""Check E (D-8) OC at the rebuilt block sizes, software only (C-09, #30 review).

The offline replay of the rebuilt detector's rung 1 and window rule over leg 1's op stream: blocks of 11 << blk_sel ops are cut from the
CONTINUOUS op stream of a minute (leg 1's readouts hold 61 ops, fewer than the 88 of blk_sel 3, so a readout-aligned block cannot exist),
a block hits iff S^2 var_off > thr^2 V, and a minute reaches ALARM iff N_ALARM hits fall in W consecutive blocks. The verdict is the
registered rule, judge_check_e, with the replay equal to the on-die bits (their agreement is an equality that no offline OC can test).
Tier: SW-SYNTHETIC planted effects on MEASURED-HW 6698a72d leg 1; the old bitstream's noise, the rebuilt detector's rule.
"""
from __future__ import annotations

import numpy as np

from vlsi.r3.host import prereg_oc_r3 as P
from vlsi.r3.host import reverify_l07 as R

N_ALARM, WIN = P.N_ALARM, 16
ELIGIBLE_D = -12.0            # counts: the effect ladder's rung above both registered MDS (8.75 at blk_sel 0, 3.3 at 3)
N_SIM = 300
SEED = 20261213


def block_size(blk_sel: int) -> int:
    return 11 << blk_sel


def stream_of(by_window: list[list[dict]], k: dict) -> dict:
    """All ops of leg 1 in order with the readout boundaries: b0, model variance v, and op_at[i] = index of readout i's first op."""
    b = [np.array([o["b0"] for o in w], float) for w in by_window]
    v = [k["sr2"] + k["em"][np.array([o["t"] for o in w])] * k["se2"] for w in by_window]
    return {"b": np.concatenate(b), "v": np.concatenate(v), "op_at": np.concatenate([[0], np.cumsum([x.size for x in b])])}


def minute_alarmed(st: dict, k: dict, i0: int, i1: int, c: float, d: float, nblk: int) -> bool:
    """ALARM iff N_ALARM block hits fall in WIN consecutive blocks of the minute's op stream (readouts i0..i1-1, ops offset by d, centre c)."""
    a, z = st["op_at"][i0], st["op_at"][i1]
    n = (z - a) // nblk
    if n < N_ALARM:
        return False
    sl = slice(a, a + n * nblk)
    s = st["b"][sl].reshape(n, nblk).sum(1) + nblk * (d - c)
    vb = st["v"][sl].reshape(n, nblk).sum(1)
    hit = (s * s * k["var_off"] > k["thr"] ** 2 * vb).astype(int)
    cs = np.concatenate([[0], np.cumsum(hit)])
    w = min(WIN, n)
    return bool(np.any(cs[w:] - cs[:-w] >= N_ALARM))


def pairs_run(t, y, st: dict, k: dict, rng, d: float, nblk: int, n: int = P.N_PAIRS) -> dict:
    t0 = rng.uniform(t[0] + P.S.WARM_H + P.ANCHOR_MIN / 60, t[-1] - n * P.G.PAIR_H)
    a0, a1 = np.searchsorted(t, [t0 - P.ANCHOR_MIN / 60, t0])
    c = float(st["b"][st["op_at"][a0]:st["op_at"][a1]].mean())
    diffs, alarmed = [], []
    for a in t0 + np.arange(n) * P.G.PAIR_H:
        i0, im, i1 = np.searchsorted(t, [a, a + P.G.PAIR_H / 2, a + P.G.PAIR_H])
        (on, off) = ((i0, im), (im, i1)) if rng.random() < 0.5 else ((im, i1), (i0, im))
        diffs.append(y[on[0]:on[1]].mean() + d - y[off[0]:off[1]].mean())
        alarmed.append(minute_alarmed(st, k, on[0], on[1], c, d, nblk))
    return {"diffs": np.array(diffs), "alarmed": alarmed}


def ladder(t, y, st: dict, k: dict, cfg: dict, blk_sel: int, n_sim: int = N_SIM, seed: int = SEED) -> dict:
    """P(check E verdict) at d = 0, -MDS and the eligible effect, for one block size, by the registered rule."""
    mds = cfg["check_e"]["mds"][str(blk_sel)]
    rng, out = np.random.default_rng([seed, blk_sel]), {}
    for d in (0.0, -mds, ELIGIBLE_D):
        v = {"PASS": 0, "FAIL": 0, "NOT-EVALUABLE": 0}
        alarmed = []
        for _ in range(n_sim):
            r = pairs_run(t, y, st, k, rng, d, block_size(blk_sel))
            a = [bool(x) for x in r["alarmed"]]
            v[R.judge_check_e(a, a, float(P.G.verdict(r["diffs"])["mean"]), blk_sel, cfg)["verdict"]] += 1
            alarmed.append(sum(a))
        out[f"d_{d:g}"] = {f"p_{k_}": c / n_sim for k_, c in v.items()} | {"median_minutes_alarmed": float(np.median(alarmed))}
    return {"blk_sel": blk_sel, "block_ops": block_size(blk_sel), "mds": mds, "oc": out, "n_sim": n_sim, "n_pairs": P.N_PAIRS,
            "p_pass_at_eligible": out[f"d_{ELIGIBLE_D:g}"]["p_PASS"], "p_pass_at_zero": out["d_0"]["p_PASS"],
            "p_pass_at_mds": out[f"d_{-mds:g}"]["p_PASS"]}


def check_e_oc(t, y, st: dict, k: dict, cfg: dict, n_sim: int = N_SIM) -> dict:
    """RUNNABLE iff, at every registered block size, P(PASS | eligible effect) >= 0.90 and P(PASS | no effect) <= 0.05."""
    by = {str(b): ladder(t, y, st, k, cfg, int(b), n_sim) for b in cfg["check_e"]["mds"]}
    ok = all(v["p_pass_at_eligible"] >= 0.90 and v["p_pass_at_zero"] <= 0.05 for v in by.values())
    return {"by_blk_sel": by, "eligible_effect": ELIGIBLE_D, "runnable": bool(ok),
            "limit": "the on-die == replay equality is deterministic and not in this OC; leg 1 had no waster; blocks are cut from the continuous op stream, not die-aligned"}

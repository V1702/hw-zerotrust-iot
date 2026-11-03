"""EXPLORATORY - not a gate, not pre-registered. R3 calibration route, stage 1c (zero board hours).

    python -m vlsi.r3.host.calib_route_stage1c [--dry DIR]

Reviewer follow-up to calib_route_stage1b (b0766cd); reuses its detector arithmetic, leg 1 loader and guard sigma:
  F4. SW-SYNTHETIC poison accumulation against the per-recal guard PLUS a cumulative anchor-drift bound: total anchor
      movement since the trusted programming-time centre must lie inside the drift-model envelope (linear (a) and
      k_T x dT for k_T in [0.42, 2.24] counts/degC) +- k sigma. Mutation: cumulative bound off. Benign accepts-good.
  F5. Exact (Clopper-Pearson) 95 % upper bound on the guard's benign false-reject rate for the n available, and the n
      needed to show <= 1 %.
  F6. Block size 11 / 22 / 44 / 88 ops: block SD from the white / wander split, minimum detectable shift at the check B
      margin budget and per-block false-hit rate, and the added detection latency.
Nothing here is PASS / FAIL and nothing changes a registered verdict.
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.optimize import brentq
from scipy.stats import beta, binom, norm

from vlsi.r3.host import calib_route_stage1 as S
from vlsi.r3.host import calib_route_stage1b as B
from vlsi.r3.host import drift_leg1_explore as X
from vlsi.r3.host import drift_legs as L
from vlsi.r3.host import validate_stamps as V

TIER = "MEASURED-HW leg 1 raw, offline, loaded dev host; F4 attack SW-SYNTHETIC; F6 MODEL-PROJECTED from measured SDs"
KT = (0.42, 2.24)                       # counts/degC: Phase A point (7ba254d) and leg 1 model (e) point
KS = (1.0, 2.0, 3.0)
CONFIGS = ((0.5, 5), (0.5, 10), (1.0, 5), (1.0, 10))
BLOCKS = (11, 22, 44, 88)
SD11 = {"model": 1.63, "measured": 1.79}
WANDER = (0.24, 0.25, 0.26)             # counts, leg 1 ADEV floor 10-400 s (9f39004 record correction)
THR11 = 9.13


# --------------------------------------------------------------------------- F4
def envelope(dt_h: float, dT: float, rate: float) -> tuple[float, float]:
    """Drift-model prediction range for the anchor movement since the trusted centre: linear (a) or k_T x dT."""
    c = [rate * dt_h] + [k * dT for k in KT]
    return min(c), max(c)


def accum_run(t, y, T, I_h, R_min, rate, sigma, k, t0, cumulative=True, attack=False):
    """Anchors every I_h + R (one try each; a reject is an ALARM and resyncs to the true mean, as in stage 1b).
    Per-recal guard |c - c_pred| <= k sigma and, if cumulative, (c - c0) inside envelope +- k sigma.
    attack: the attacker adds the largest non-negative offset both guards still accept (perfect knowledge)."""
    R_h = R_min / 60
    w0 = (t >= t0 - 10 / 60) & (t < t0)
    c0, T0, tc0 = float(y[w0].mean()), float(T[w0].mean()), t0 - 5 / 60
    c_prev, t_prev, s, log = c0, tc0, t0, []
    while s + R_h + I_h <= t[-1]:
        m = (t >= s) & (t < s + R_h)
        ta, c_true, dT = s + R_h / 2, float(y[m].mean()), float(T[m].mean()) - T0
        c_pred = c_prev + rate * (ta - t_prev)
        lo, hi = envelope(ta - tc0, dT, rate)
        up, dn = c_pred + k * sigma, c_pred - k * sigma
        if cumulative:
            up, dn = min(up, c0 + hi + k * sigma), max(dn, c0 + lo - k * sigma)
        c_new = max(c_true, up) if attack and up > c_true else c_true
        ok = dn <= c_new <= up
        log.append({"t_h": ta - tc0, "true": c_true, "accepted": ok, "displacement": c_new - c_true if ok else 0.0})
        c_prev, t_prev = (c_new if ok else c_true), ta
        s += R_h + I_h
    return log


def hide(log, need):
    for r in log:
        if r["displacement"] >= need:
            return r["t_h"]
    return None


# --------------------------------------------------------------------------- F5
def cp_upper(x: int, n: int, a: float = 0.05) -> float:
    """Exact one-sided 95 % upper bound on a binomial rate."""
    return 1.0 if x >= n else float(beta.ppf(1 - a, x + 1, n - x))


def n_needed(p: float = 0.01, a: float = 0.05) -> int:
    """Smallest n with zero rejects whose exact upper bound is <= p."""
    return int(np.ceil(np.log(a) / np.log(1 - p)))


# --------------------------------------------------------------------------- F6
def block_sd(n: int, sd11: float, wander: float) -> float:
    """var = white / n + wander^2, the white part fixed by the measured 11-op block SD."""
    return float(np.sqrt((sd11 ** 2 - wander ** 2) * 11 / n + wander ** 2))


def min_shift(sd: float, thr: float, p: float = 0.95) -> float:
    return float(brentq(lambda s_: B.win(B.p_hit(s_, sd, thr))[1] - p, 0.0, 10 * thr))


def f6_row(n: int, sd11: float, wander: float) -> dict:
    sd = block_sd(n, sd11, wander)
    thr = THR11 * sd / sd11                                     # same per-block false-hit rate as thr_b 9.13 at 11 ops
    win_s = 16 * n / B.OPS_PER_S_CM_ON
    return {"block_ops": n, "block_sd": sd, "block_sd_pure_sqrt": sd11 * np.sqrt(11 / n), "thr_block_mean": thr,
            "benign_margin_q_per_window": B.win(B.p_hit(0.0, sd, thr))[0] ** 3,
            "min_shift_window_alarm_0p95": min_shift(sd, thr),
            "min_shift_pure_sqrt": min_shift(sd11 * np.sqrt(11 / n), THR11 * np.sqrt(11 / n)),
            "window_s": win_s, "four_block_alarm_s": 4 * n / B.OPS_PER_S_CM_ON,
            "added_latency_window_s": win_s - 16 * 11 / B.OPS_PER_S_CM_ON,
            "added_latency_four_blocks_s": 4 * (n - 11) / B.OPS_PER_S_CM_ON}


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    assert abs(cp_upper(0, 6) - (1 - 0.05 ** (1 / 6))) < 1e-9 and n_needed() == 299 and cp_upper(0, 299) <= 0.01 < cp_upper(0, 298)
    assert abs(block_sd(11, 1.79, 0.25) - 1.79) < 1e-12 and block_sd(88, 1.79, 0.25) > 1.79 * np.sqrt(11 / 88)
    t = np.arange(0, 4, 1 / 600)
    y, T = np.full(t.size, 100.0), np.full(t.size, 30.0)
    benign = accum_run(t, y, T, 0.5, 5, 0.0, 0.5, 2.0, 0.2)
    assert all(r["accepted"] for r in benign)                                    # accepts-good on a flat series
    on = accum_run(t, y, T, 0.5, 5, 0.0, 0.5, 2.0, 0.2, attack=True)
    off = accum_run(t, y, T, 0.5, 5, 0.0, 0.5, 2.0, 0.2, cumulative=False, attack=True)
    assert max(r["displacement"] for r in on) <= 1.0 + 1e-9                      # bounded by k sigma, flat envelope
    assert off[-1]["displacement"] > 3.0 and hide(off, 3.0) is not None and hide(on, 3.0) is None   # mutation compounds
    assert abs(envelope(2.0, 1.0, 0.25)[0] - 0.42) < 1e-12 and abs(envelope(2.0, 1.0, 0.25)[1] - 2.24) < 1e-12


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", metavar="DIR", help="trial run into DIR: no clean-tree check, not a result")
    a = ap.parse_args(argv)
    _self_check()
    head = V._git("rev-parse", "HEAD")
    if not a.dry and V._git("status", "--porcelain", "--", "vlsi/r3/host/"):
        raise SystemExit("uncommitted analysis code: commit it first")
    models = json.loads((V.REPO / S.EXPLORE_JSON).read_text(encoding="utf-8"))["models"]
    g = S.leg1()                                                   # raw sha256 checked against the manifest
    t, y = g["t"], g["y"]
    env = {r["t_s"] / L.HOUR: r["env"] for r in map(json.loads, (V.REPO / X.RAW).read_text(encoding="utf-8").splitlines())
           if r.get("kind") == "readout"}
    T = np.array([env[x]["temp_c"] for x in t], float)
    rate = models["a_linear"]["params"][1]
    tol = B.tolerance(SD11["measured"], THR11)
    needs = {"within_1s_below_0p95": tol["S_13_bias_detection_0p95"]["within_1s"],
             "hidden_1h_below_0p05": tol["S_13_bias_detection_0p95"]["hidden_1h_below_0p05"]}
    res = {"check": "r3_calib_route_stage1c", "label": S.LABEL, "tier": TIER, "git_sha": head, "batch_nonce": secrets.token_hex(8),
           "follows": "results/r3/b0766cd_20261103T084000Z_calib_route_stage1b.json",
           "registered_verdicts_unchanged": "A-R3-7 STOPPED, leg 1 INCONCLUSIVE (b317d73); nothing here is a gate",
           "leg1": {"hours": float(t[-1] - t[0]), "temp_c_range": [float(T.min()), float(T.max())], "rate_a_counts_per_h": rate},
           "displacement_needed_13_count": needs}

    # ---- F4 + F5
    rows, f5 = [], []
    for I_h, Rm in CONFIGS:
        sig = B.sigma_anchor(t, y, I_h, Rm, rate, S.WARM_H)
        for k in KS:
            for cum in (True, False):
                ben = accum_run(t, y, T, I_h, Rm, rate, sig, k, S.WARM_H, cum)
                att = accum_run(t, y, T, I_h, Rm, rate, sig, k, S.WARM_H, cum, attack=True)
                n, x = len(ben), sum(not r["accepted"] for r in ben)
                row = {"interval_h": I_h, "recal_min": Rm, "k": k, "sigma_anchor": sig,
                       "cumulative_bound": "on" if cum else "off (mutation)", "n_cycles": n,
                       "benign_false_reject": x, "accepts_good_rate": 1 - x / n,
                       "max_displacement_in_leg": max(r["displacement"] for r in att),
                       "displacement_at_last_anchor": att[-1]["displacement"], "last_anchor_h": att[-1]["t_h"],
                       **{f"hours_to_hide_{kk}": hide(att, v) for kk, v in needs.items()}}
                if not cum:                                  # stage 1b's arithmetic, for a leg too short to reach it
                    row["hours_to_hide_extrapolated_within_1s"] = float(np.ceil(needs["within_1s_below_0p95"] / (k * sig)) * (I_h + Rm / 60))
                rows.append(row)
                if cum:
                    f5.append({"interval_h": I_h, "recal_min": Rm, "k": k, "n": n, "false_rejects": x,
                               "rate": x / n, "cp95_upper": cp_upper(x, n)})
    for r in rows:
        if r["cumulative_bound"] != "on":
            assert r["max_displacement_in_leg"] >= max(q["max_displacement_in_leg"] for q in rows
                                                       if q["cumulative_bound"] == "on" and q["k"] == r["k"]
                                                       and q["interval_h"] == r["interval_h"] and q["recal_min"] == r["recal_min"]) - 1e-9
    xs, ns = sum(r["false_rejects"] for r in f5 if r["k"] == 2.0), sum(r["n"] for r in f5 if r["k"] == 2.0)
    res["poison_accumulation"] = {"tier": "SW-SYNTHETIC offset on MEASURED-HW leg 1", "rows": rows,
                                  "envelope": "anchor - c0 within [min, max] of {rate_a x dt, 0.42 dT, 2.24 dT} +- k sigma_anchor; "
                                              "c0 / T0 = first 10 min (trusted programming-time stand-in)",
                                  "note": "one try per recal (no retry), reject = ALARM + resync to the true mean; attacker has "
                                          "perfect knowledge of both bounds and pushes up; sigma in-sample"}
    res["guard_false_reject"] = {"rows": f5, "k2_pooled_not_independent": {"n": ns, "x": xs, "cp95_upper": cp_upper(xs, ns)},
                                 "n_needed_zero_rejects_for_le_1pct": n_needed(),
                                 "note": "the 4 configs reuse one 4 h leg, so pooling over them is not an independent n"}

    # ---- F6
    res["block_size_trade"] = {"tier": "MODEL-PROJECTED from measured / model 11-op SD and the leg 1 wander floor",
                               "rows": {f"{sn}_wander_{w:g}": [f6_row(n, s, w) for n in BLOCKS] for sn, s in SD11.items() for w in WANDER},
                               "note": "thr scaled to keep the 11-op per-block false-hit rate; detection = P(>= 4 of 16 hits) "
                                       ">= 0.95 per window at zero bias; wander assumed common within a block; ops/s ESTIMATE"}

    out_dir = Path(a.dry) if a.dry else V.REPO / "results" / "r3"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{head[:7]}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_calib_route_stage1c.json"
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, indent=1, default=float, allow_nan=False) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

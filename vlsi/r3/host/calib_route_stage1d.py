"""EXPLORATORY - not a gate, not pre-registered. R3 calibration route, stage 1d (zero board hours).

    python -m vlsi.r3.host.calib_route_stage1d [--dry DIR]

G4. Operating characteristic of the DRAFT effect-ladder positive control (waster on/off, CM on): leg 1 MEASURED-HW
    readouts resampled into 1-min off / 1-min on pseudo-pairs with a planted step d (SW-SYNTHETIC). P(PASS | d at the
    registered minimum) and P(PASS | null). Mutation: pairing removed (two-sample on unrelated minutes).
G6. Recal guard escalation (SW-SYNTHETIC on leg 1 + check D): a per-recal reject triggers one extended withheld-output
    recal (2R, output closed); only a cumulative-bound violation or a second consecutive reject is an ALARM.
    Availability lost and false ALARMs per 24 h for k in {1, 2, 3}, poison hiding, accepts-good.
    Mutation: escalation collapsed to an immediate ALARM on any reject.
Nothing here is PASS / FAIL as a gate and nothing changes a registered verdict.
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.stats import t as student_t

from vlsi.r3.host import calib_route_stage1 as S
from vlsi.r3.host import calib_route_stage1b as B
from vlsi.r3.host import calib_route_stage1c as C
from vlsi.r3.host import drift_leg1_explore as X
from vlsi.r3.host import drift_legs as L
from vlsi.r3.host import validate_stamps as V

TIER = "MEASURED-HW leg 1 / check D raw, offline, loaded dev host; planted steps and poisons SW-SYNTHETIC"
# ---- G4 registered constants (DRAFT; docs/prereg_r3_effect_ladder_DRAFT.md section 3)
D_MIN = -3.0            # registered minimum waster effect, counts (Phase A positive-control floor, sign of the -164.2)
HW_MAX = 0.5            # CI half-width bar, counts
N_PAIRS = 30
PAIR_H = 2 / 60         # 1 min off + 1 min on
N_SIM = 2000
SEED = 20261103
OC_BAR_POWER, OC_BAR_NULL = 0.95, 0.05
# ---- G6
CONFIGS = C.CONFIGS
KS = C.KS


# --------------------------------------------------------------------------- G4
def verdict(diffs: np.ndarray, d_min: float = D_MIN, hw_max: float = HW_MAX) -> dict:
    """PASS iff the 95 % CI upper bound <= d_min / 2 (a waster drop of at least half the minimum is resolved) and the
    half-width <= hw_max. CI half-width: t over pairs (the pair bootstrap is reported by the harness; t is used here)."""
    n = diffs.size
    m, se = float(diffs.mean()), float(diffs.std(ddof=1) / np.sqrt(n))
    hw = float(student_t.ppf(0.975, n - 1) * se)
    return {"mean": m, "hw": hw, "pass": bool(m + hw <= d_min / 2 and hw <= hw_max)}


def pseudo_pairs(t, y, rng, d: float, paired: bool = True, n: int = N_PAIRS) -> np.ndarray:
    """n consecutive 2-min pairs from a random start; random off/on order per pair; d added to the on minute.
    paired=False (mutation): each on minute is taken at an independent random time, not next to its off minute."""
    span = n * PAIR_H
    t0 = rng.uniform(t[0] + S.WARM_H, t[-1] - span)
    out = np.empty(n)
    for i in range(n):
        a = t0 + i * PAIR_H
        first, second = (y[(t >= a) & (t < a + PAIR_H / 2)], y[(t >= a + PAIR_H / 2) & (t < a + PAIR_H)])
        on_first = rng.random() < 0.5
        off, on = (second, first) if on_first else (first, second)
        if not paired:
            b = rng.uniform(t[0] + S.WARM_H, t[-1] - PAIR_H / 2)
            on = y[(t >= b) & (t < b + PAIR_H / 2)]
        out[i] = on.mean() + d - off.mean()
    return out


def oc(t, y, d_values, paired=True, n_sim=N_SIM, seed=SEED) -> dict:
    rng = np.random.default_rng(seed)
    res = {}
    for d in d_values:
        v = [verdict(pseudo_pairs(t, y, rng, d, paired)) for _ in range(n_sim)]
        res[f"d_{d:g}"] = {"p_pass": float(np.mean([x["pass"] for x in v])),
                           "hw_median": float(np.median([x["hw"] for x in v])),
                           "p_hw_le_max": float(np.mean([x["hw"] <= HW_MAX for x in v])),
                           "coverage": float(np.mean([abs(x["mean"] - d) <= x["hw"] for x in v]))}
    return res


def runnable(o: dict, d_min: float = D_MIN) -> bool:
    return o[f"d_{d_min:g}"]["p_pass"] >= OC_BAR_POWER and o["d_0"]["p_pass"] <= OC_BAR_NULL


# --------------------------------------------------------------------------- G6
def escalate_run(t, y, T, I_h, R_min, rate, sigma, k, t0, escalate=True, attack=False):
    """As stage 1c accum_run (per-recal guard + cumulative envelope), with escalation: a per-recal reject (cumulative
    bound held) triggers one extended recal of 2R; it is accepted on the same two bounds, else ALARM. A cumulative
    violation on any try is an ALARM. escalate=False (mutation): any reject is an immediate ALARM.
    Output is closed during every recal. After an ALARM the anchor resyncs to the true mean (as stage 1b)."""
    R_h = R_min / 60
    w0 = (t >= t0 - 10 / 60) & (t < t0)
    c0, T0, tc0 = float(y[w0].mean()), float(T[w0].mean()), t0 - 5 / 60
    c_prev, t_prev, s, log = c0, tc0, t0, []
    while s + 3 * R_h + I_h <= t[-1]:
        row = {"escalated": False, "alarm": False, "closed_h": R_h, "displacement": 0.0}
        for a0, ln in ((s, R_h), (s + R_h, 2 * R_h)):
            m = (t >= a0) & (t < a0 + ln)
            ta, c_true, dT = a0 + ln / 2, float(y[m].mean()), float(T[m].mean()) - T0
            c_pred = c_prev + rate * (ta - t_prev)
            lo, hi = C.envelope(ta - tc0, dT, rate)
            up_r, dn_r = c_pred + k * sigma, c_pred - k * sigma
            up_c, dn_c = c0 + hi + k * sigma, c0 + lo - k * sigma
            c_new = max(c_true, min(up_r, up_c)) if attack else c_true
            cum_ok, rec_ok = dn_c <= c_new <= up_c, dn_r <= c_new <= up_r
            if cum_ok and rec_ok:
                row["displacement"] = c_new - c_true
                c_prev, t_prev = c_new, ta
                break
            if not cum_ok or not escalate or row["escalated"]:
                row["alarm"] = True
                c_prev, t_prev = c_true, ta
                break
            row["escalated"], row["closed_h"] = True, 3 * R_h
        row["t_h"] = ta - tc0
        log.append(row)
        s += R_h + I_h + (2 * R_h if row["escalated"] else 0.0)
    return log


def per_24h(log, I_h, R_min) -> dict:
    n = len(log)
    cyc_24 = 24 / (I_h + R_min / 60)
    alarms, esc = sum(r["alarm"] for r in log), sum(r["escalated"] for r in log)
    closed = sum(r["closed_h"] for r in log) / sum(I_h + r["closed_h"] for r in log)
    return {"n_cycles": n, "alarms": alarms, "escalations": esc,
            "false_alarms_per_24h": alarms / n * cyc_24, "false_alarms_per_24h_cp95_upper": C.cp_upper(alarms, n) * cyc_24,
            "availability_lost_pct": 100 * closed, "accepts_good_rate": 1 - alarms / n}


def check_d_boots(sigma: float, k: float, rate: float, escalate: bool) -> dict:
    """Check D: one anchor per programming (the boot mean); the anchor is carried across reprogramming. A boot is too
    short for an extended recal, so the extended try re-reads the same boot (reject twice -> ALARM). No temperature
    was recorded (check_d_t_drift.py:261), so the envelope is the linear term only."""
    d = S.check_d()
    gaps = np.nonzero(np.diff(d["t"]) > 10 / L.HOUR)[0]
    b = np.concatenate([[0], gaps + 1, [d["t"].size]])
    mt = [(float(d["t"][b[i]:b[i + 1]].mean()), float(d["y"][b[i]:b[i + 1]].mean())) for i in range(len(b) - 1)]
    (t0, c0), prev, alarms, esc = mt[0], mt[0], 0, 0
    for tb, cb in mt[1:]:
        cum_ok = abs(cb - c0 - rate * (tb - t0)) <= k * sigma
        rec_ok = abs(cb - prev[1] - rate * (tb - prev[0])) <= k * sigma
        if cum_ok and rec_ok:
            prev = (tb, cb)
            continue
        esc += int(escalate and cum_ok)
        alarms += 1                              # the re-read gives the same mean: escalation cannot rescue it
        prev = (tb, cb)
    n = len(mt) - 1
    return {"n_reprogrammings": n, "alarms": alarms, "escalations": esc, "alarm_rate": alarms / n,
            "cp95_upper": C.cp_upper(alarms, n)}


def hide_h(log, need):
    return next((r["t_h"] for r in log if r["displacement"] >= need), None)


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    rng = np.random.default_rng(1)
    t = np.arange(0, 4, 1 / 3600)
    y = rng.normal(0, 3.0, t.size)                                         # white, ~0.08 counts per 1-min mean
    o = oc(t, y, (D_MIN, 0.0), n_sim=200, seed=2)
    assert runnable(o), o
    noisy = y + np.repeat(rng.normal(0, 6.0, t.size // 60 + 1), 60)[:t.size]   # 6-count wander per minute
    assert not runnable(oc(t, noisy, (D_MIN, 0.0), n_sim=200, seed=2))     # the check can fail
    w = oc(t, noisy + np.cumsum(rng.normal(0, 0.05, t.size)), (0.0,), paired=False, n_sim=100, seed=3)["d_0"]["hw_median"]
    p = oc(t, noisy + np.cumsum(rng.normal(0, 0.05, t.size)), (0.0,), paired=True, n_sim=100, seed=3)["d_0"]["hw_median"]
    assert w > p, (w, p)                                                   # mutation: unpaired is wider under drift
    T = np.full(t.size, 30.0)
    flat = np.full(t.size, 100.0)
    assert not any(r["alarm"] or r["escalated"] for r in escalate_run(t, flat, T, 0.5, 5, 0.0, 0.5, 2.0, 0.2))
    # transient: anchor 1 reads +0.9, try 1 of cycle 2 reads -0.9 (per-recal reject, cumulative fine), extended reads 0
    tr = flat + np.where((t >= 0.2) & (t < 0.2 + 5 / 60), 0.9, 0.0) + np.where((t >= 0.2 + 35 / 60) & (t < 0.2 + 40 / 60), -0.9, 0.0)
    on = escalate_run(t, tr, T, 0.5, 5, 0.0, 0.5, 2.0, 0.2)
    off = escalate_run(t, tr, T, 0.5, 5, 0.0, 0.5, 2.0, 0.2, escalate=False)
    assert on[1]["escalated"] and not on[1]["alarm"] and off[1]["alarm"], (on[1], off[1])   # escalation rescues it
    big = flat + np.where(t > 1.0, 1.5, 0.0)                               # 1.5 > k sigma on the cumulative bound
    assert any(r["alarm"] and not r["escalated"] for r in escalate_run(t, big, T, 0.5, 5, 0.0, 0.5, 2.0, 0.2))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", metavar="DIR")
    a = ap.parse_args(argv)
    _self_check()
    head = V._git("rev-parse", "HEAD")
    if not a.dry and V._git("status", "--porcelain", "--", "vlsi/r3/host/"):
        raise SystemExit("uncommitted analysis code: commit it first")
    models = json.loads((V.REPO / S.EXPLORE_JSON).read_text(encoding="utf-8"))["models"]
    g = S.leg1()
    t, y = g["t"], g["y"]
    env = {r["t_s"] / L.HOUR: r["env"] for r in map(json.loads, (V.REPO / X.RAW).read_text(encoding="utf-8").splitlines())
           if r.get("kind") == "readout"}
    T = np.array([env[x]["temp_c"] for x in t], float)
    rate = models["a_linear"]["params"][1]
    need = B.tolerance(C.SD11["measured"], C.THR11)["S_13_bias_detection_0p95"]["within_1s"]
    res = {"check": "r3_calib_route_stage1d", "label": S.LABEL, "tier": TIER, "git_sha": head, "batch_nonce": secrets.token_hex(8),
           "follows": "results/r3/b3e5254_20261103T094709Z_calib_route_stage1c.json",
           "registered_verdicts_unchanged": "A-R3-7 STOPPED, leg 1 INCONCLUSIVE (b317d73); nothing here is a gate"}

    d_vals = (D_MIN, -1.5, -1.0, 0.0, 1.0)
    o, om = oc(t, y, d_vals), oc(t, y, (D_MIN, 0.0), paired=False)
    res["effect_ladder_oc"] = {"tier": "planted step SW-SYNTHETIC on MEASURED-HW leg 1 readouts",
                               "rule": f"PASS iff CI95 upper <= {D_MIN / 2:g} counts and half-width <= {HW_MAX:g}; {N_PAIRS} pairs "
                                       f"of 1 min off / 1 min on; runnable iff P(PASS|d={D_MIN:g}) >= {OC_BAR_POWER} and P(PASS|0) <= {OC_BAR_NULL}",
                               "paired": o, "mutation_unpaired": om, "runnable": runnable(o), "n_sim": N_SIM, "seed": SEED,
                               "limit": "leg 1 had no waster: heating by the waster inside the on minute is not modelled"}
    assert om["d_0"]["hw_median"] > o["d_0"]["hw_median"], "mutation: removing the pairing must widen the CI"

    rows, cd = [], {}
    for I_h, Rm in CONFIGS:
        sig = B.sigma_anchor(t, y, I_h, Rm, rate, S.WARM_H)
        for k in KS:
            for esc in (True, False):
                ben = escalate_run(t, y, T, I_h, Rm, rate, sig, k, S.WARM_H, esc)
                att = escalate_run(t, y, T, I_h, Rm, rate, sig, k, S.WARM_H, esc, attack=True)
                rows.append({"interval_h": I_h, "recal_min": Rm, "k": k, "sigma_anchor": sig,
                             "escalation": "on" if esc else "off (mutation: immediate ALARM)",
                             "benign": per_24h(ben, I_h, Rm), "attack_max_displacement": max(r["displacement"] for r in att),
                             "attack_hours_to_hide_13": hide_h(att, need), "attack_alarms": sum(r["alarm"] for r in att)})
                if I_h == 0.5 and Rm == 5:
                    cd[f"k_{k:g}_{'esc' if esc else 'mut'}"] = check_d_boots(sig, k, rate, esc)
    res["escalation"] = {"tier": "SW-SYNTHETIC on MEASURED-HW leg 1", "rows": rows, "displacement_needed_13": need,
                         "check_d_reprogramming": cd,
                         "note": "per 24 h = per-cycle rate x cycles per 24 h, extrapolated from one 4 h leg (n 3-6 cycles); "
                                 "the cp95 upper column carries that n. Escalation adds 2R closed time per escalated cycle"}

    out_dir = Path(a.dry) if a.dry else V.REPO / "results" / "r3"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{head[:7]}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_calib_route_stage1d.json"
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, indent=1, default=float, allow_nan=False) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

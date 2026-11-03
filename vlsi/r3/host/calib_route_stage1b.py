"""EXPLORATORY - not a gate, not pre-registered. R3 calibration route, stage 1 addendum (zero board hours).

    python -m vlsi.r3.host.calib_route_stage1b [--dry DIR]

Reviewer follow-up to calib_route_stage1 (0938451); reuses its detector mirror, data loaders and replay:
  3. fixed-centre budget at attack effects 2 / 3 / 4 / 13 counts, 1 / 4 / 8 / 24 h of drift, models (a) and (e);
  4. bias tolerance derived from the detector (margin budget; detection >= 0.95) for block SD 1.63 / 1.79, thr 9 / 9.13;
  5. periodic recal table, interval 0.5-8 h x recal 2 / 5 / 10 min (leg 1 measured where it fits, else MODEL-PROJECTED;
     check D per-programming offsets);
  6. truth-centre sensitivity (+-5 min mean, +-30 min mean, centred 30-min median, fitted model (e));
  7. SW-SYNTHETIC recal poisoning against a prediction guard, with a guard-off mutation and the benign accepts-good case.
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
from scipy.stats import binom, norm

from vlsi.r3.host import calib_route_stage1 as S
from vlsi.r3.host import drift_leg1_explore as X
from vlsi.r3.host import drift_legs as L
from vlsi.r3.host import validate_stamps as V

LABEL = S.LABEL
TIER = "MEASURED-HW raw, offline analysis, loaded dev host; recal projections MODEL-PROJECTED; section 7 attack SW-SYNTHETIC"
EFFECTS = (2.0, 3.0, 4.0, 13.0)
HOURS = (1, 4, 8, 24)
SIGMAS = {"model_1p63": 1.63, "measured_1p79": 1.79}
THRS = {"thr_9": 9.0, "thr_9p13": None}         # None: the calibration's own block-mean threshold
OPS_PER_S_CM_ON = 84_700                        # ESTIMATE, config/r3_cm_check_c.json planned_counts basis (11.8 us/op)
WIN_PER_S = OPS_PER_S_CM_ON / (S.R.N_BLK * 16)
INTERVALS_H = (0.5, 1, 2, 3, 4, 6, 8)
RECAL_MIN = (2, 5, 10)
KS = (2.0, 3.0, 4.0)
POISON = (1.0, 2.0, 4.0, 13.0)
BUDGET_W = 1.69e-10
EDGE_H = 0.5                                    # widest truth half-window (+-30 min mean)
CAPS_DRAG = (0.25, 0.5, 1.0)


# --------------------------------------------------------------------------- 3 / 4: detector arithmetic
def p_hit(mu: float, s: float, thr_b: float) -> float:
    return float(norm.sf((thr_b - mu) / s) + norm.cdf((-thr_b - mu) / s))


def win(p: float) -> tuple[float, float]:
    """Per tumbling 16-block window: P(1..3 hits) (margin window), P(>= 4 hits) (ALARM-capable)."""
    return float(binom.sf(0, 16, p) - binom.sf(3, 16, p)), float(binom.sf(3, 16, p))


def detect(S_: float, b: float, s: float, thr_b: float) -> dict:
    """Attack S_ against a centre biased by b in the worst direction (|S - b|). Windows treated as independent:
    shortcut: the detector's history slides, so P(ALARM within 1 s) is approximate; upgrade with a DetectorRef MC."""
    mw, aw = win(p_hit(S_ - b, s, thr_b))
    lq = np.log1p(-min(aw, 1 - 1e-16))
    return {"p_window_alarm": aw, "p_alarm_within_1s": float(-np.expm1(WIN_PER_S * lq)),
            "p_alarm_within_1h": float(-np.expm1(3600 * WIN_PER_S * lq)),
            "p_margin_q_per_window": mw ** 3}


def tolerance(s: float, thr_b: float) -> dict:
    out = {"bias_at_margin_budget": float(brentq(lambda b: win(p_hit(b, s, thr_b))[0] ** 3 - BUDGET_W, 0.0, thr_b))}
    for S_ in EFFECTS:
        row = {}
        for key, horizon in (("one_window", "p_window_alarm"), ("within_1s", "p_alarm_within_1s")):
            f = lambda b: detect(S_, b, s, thr_b)[horizon] - 0.95
            row[key] = None if f(0.0) < 0 else float(brentq(f, 0.0, S_))   # None: below 0.95 even at zero bias
        f = lambda b: detect(S_, b, s, thr_b)["p_alarm_within_1h"] - 0.05
        row["hidden_1h_below_0p05"] = None if f(0.0) < 0 else (float(brentq(f, 0.0, S_)) if f(S_) < 0 else None)
        out[f"S_{S_:g}_bias_detection_0p95"] = row
    return out


def drift_of(models: dict, H: float, tc: float = 1.0) -> dict:
    a, e = models["a_linear"]["params"], models["e_exp_temp"]["params"]
    d = {"a_linear": a[1] * H, "a_linear_ci_hi": models["a_linear"]["param_ci95"][1][1] * H}
    tp = e[1] * (np.exp(-(tc + H) / e[2]) - np.exp(-tc / e[2]))
    for dT in (0.0, 1.0, 3.0):
        d[f"e_dT_{dT:g}C"] = float(tp + e[3] * dT)
    return d


# --------------------------------------------------------------------------- 5 / 6: truths and recal
def truths(t, y, T, models) -> dict:
    med = np.empty(t.size)
    lo, hi = np.searchsorted(t, t - 0.25), np.searchsorted(t, t + 0.25, side="right")
    for i in range(t.size):
        med[i] = np.median(y[lo[i]:hi[i]])
    return {"mean_pm5min": S.truth(t, y, 5 / 60), "mean_pm30min": S.truth(t, y, 0.5), "median_centred_30min": med,
            "model_e_fit": X.exp_temp(np.vstack([t, T]), *models["e_exp_temp"]["params"])}


def recal_cycles(t, y, tr, I_h, R_min, t0, step_h=1 / 60):
    """Sliding cycle starts every step_h: recal window [s, s+R) sets c = mean y; serving [s+R, s+R+I).
    Returns per-cycle serving errors (c - truth) and the end-of-interval error (last 2 min)."""
    R_h, out = R_min / 60, []
    s = t0
    while s + R_h + I_h <= t[-1]:
        k = (t >= s) & (t < s + R_h)
        srv = (t >= s + R_h) & (t < s + R_h + I_h)
        full = s + R_h >= t[0] + EDGE_H and s + R_h + I_h <= t[-1] - EDGE_H   # truths full over the whole serving window
        if full and k.any() and srv.any():
            e = y[k].mean() - tr[srv]
            end = (t[srv] >= s + R_h + I_h - 2 / 60)
            out.append((s, e, e[end] if end.any() else e[-1:]))
        s += step_h
    return out


def recal_row(cyc, I_h, R_min, tol: dict) -> dict:
    n_tumble = int(np.floor((cyc[-1][0] - cyc[0][0]) / (I_h + R_min / 60))) + 1 if cyc else 0
    row = {"interval_h": I_h, "recal_min": R_min, "availability_pct": 100 * I_h / (I_h + R_min / 60), "n_sliding": len(cyc),
           "n_tumbling_cycles": n_tumble}
    if not cyc:
        return row | {"measured": None}
    e = np.abs(np.concatenate([c[1] for c in cyc]))
    end = np.abs(np.concatenate([c[2] for c in cyc]))
    row["measured"] = {"p95_bias": float(np.percentile(e, 95)), "max_bias": float(e.max()),
                       "p95_bias_before_recal": float(np.percentile(end, 95)), "max_bias_before_recal": float(end.max()),
                       **{f"frac_time_over_{k}": float(np.mean(e > v)) for k, v in tol.items()}}
    return row


def projected(e0: np.ndarray, rate: float, I_h: float, tol: dict) -> dict:
    """MODEL-PROJECTED: |e0 - rate u|, u uniform over the serving interval; e0 = measured error at serving start."""
    u = np.linspace(0, I_h, 61)
    e = np.abs(e0[:, None] - rate * u[None, :]).ravel()
    end = np.abs(e0 - rate * I_h)
    return {"p95_bias": float(np.percentile(e, 95)), "max_bias": float(e.max()), "p95_bias_before_recal": float(np.percentile(end, 95)),
            **{f"frac_time_over_{k}": float(np.mean(e > v)) for k, v in tol.items()}}


# --------------------------------------------------------------------------- 7: poisoning
def guard_run(t, y, I_h, R_min, rate, sigma, k, t0, poison_at=None, offset=0.0):
    """Anchors every I_h: try 1 = mean of [s, s+R), accepted iff |c_new - c_pred| <= k sigma (k None: guard off);
    else try 2 on [s+R, s+2R); both rejected -> ALARM, the anchor stays c_pred. c_pred = previous anchor +
    rate x elapsed. poison_at: cycle index whose recal windows carry +offset on every readout."""
    R_h = R_min / 60
    c_prev = float(y[(t >= t0 - 10 / 60) & (t < t0)].mean())
    t_prev, s, j, log = t0 - 5 / 60, t0, 0, []
    while s + 2 * R_h + I_h <= t[-1]:
        res = {"cycle": j, "try1": None, "try2": None, "alarm": False}
        c_pred = c_prev + rate * (s - t_prev)
        acc, t_acc = None, s
        for tr_i, a0 in enumerate((s, s + R_h)):
            m = (t >= a0) & (t < a0 + R_h)
            c_true = float(y[m].mean())
            c_new = c_true + (offset if j == poison_at else 0.0)
            ok = k is None or abs(c_new - (c_pred + rate * (a0 + R_h / 2 - s))) <= k * sigma
            res[f"try{tr_i + 1}"] = ok
            if ok:
                acc, t_acc = c_new, a0 + R_h / 2
                break
        res["alarm"] = acc is None
        # after an ALARM the sim resyncs to the unpoisoned try-2 mean (a trusted re-anchor), so events stay independent
        c_prev, t_prev = (acc, t_acc) if acc is not None else (c_true, s + 1.5 * R_h)
        log.append(res)
        s += R_h + I_h
        j += 1
    return log


def sigma_anchor(t, y, I_h, R_min, rate, t0) -> float:
    """In-sample SD of benign (c_new - c_pred) with sliding starts; shortcut: in-sample, so the benign
    false-reject rate is optimistic; upgrade with a held-out leg."""
    R_h, d, s = R_min / 60, [], t0
    while s + R_h + I_h + R_h <= t[-1]:
        a = (t >= s) & (t < s + R_h)
        b = (t >= s + I_h + R_h) & (t < s + I_h + 2 * R_h)
        if a.any() and b.any():
            d.append(y[b].mean() - (y[a].mean() + rate * (I_h + R_h)))
        s += 1 / 60
    return float(np.std(d, ddof=1))


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    thr_b = 9.13
    assert abs(p_hit(0, 1.79, thr_b) - 2 * norm.sf(thr_b / 1.79)) < 1e-15
    assert detect(13, 0, 1.79, thr_b)["p_window_alarm"] > 0.999 and detect(2, 0, 1.79, thr_b)["p_window_alarm"] < 1e-6
    tol = tolerance(1.79, thr_b)
    assert 1.5 < tol["bias_at_margin_budget"] < 2.5, tol
    assert tol["S_2_bias_detection_0p95"]["one_window"] is None and tol["S_13_bias_detection_0p95"]["one_window"] > 2
    # guard: flat series, exact prediction -> all accepted; poison beyond k sigma rejected twice -> ALARM; guard off accepts
    t = np.arange(0, 3, 1 / 600)
    y = np.full(t.size, 100.0)
    assert not any(r["alarm"] for r in guard_run(t, y, 0.5, 5, 0.0, 0.1, 3.0, 0.2))
    assert guard_run(t, y, 0.5, 5, 0.0, 0.1, 3.0, 0.2, poison_at=1, offset=1.0)[1]["alarm"]
    assert guard_run(t, y, 0.5, 5, 0.0, 0.1, None, 0.2, poison_at=1, offset=1.0)[1]["try1"]
    e = projected(np.zeros(1), 1.0, 2.0, {"x": 1.0})
    assert abs(e["max_bias"] - 2.0) < 1e-12 and abs(e["frac_time_over_x"] - 30 / 61) < 1e-12


# --------------------------------------------------------------------------- main
def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", metavar="DIR", help="trial run into DIR: no clean-tree check, not a result")
    a = ap.parse_args(argv)
    _self_check()
    head = V._git("rev-parse", "HEAD")
    if not a.dry and V._git("status", "--porcelain", "--", "vlsi/r3/host/"):
        raise SystemExit("uncommitted analysis code: commit it first")
    k = S.det_consts()
    ex = json.loads((V.REPO / S.EXPLORE_JSON).read_text(encoding="utf-8"))
    models = ex["models"]
    g = S.leg1()                                       # raw sha256 checked against the manifest
    t, y = g["t"], g["y"]
    env = {r["t_s"] / L.HOUR: r["env"] for r in map(json.loads, (V.REPO / X.RAW).read_text(encoding="utf-8").splitlines())
           if r.get("kind") == "readout"}
    T = np.array([env[x]["temp_c"] for x in t], float)
    bl = S.blocks_of(g["by_window"], k)
    vbar = float(np.mean(np.concatenate([b[1] for b in bl])))
    thr_cal = float(k["thr"] / np.sqrt(k["var_off"]) * np.sqrt(vbar) / S.R.N_BLK)
    res = {"check": "r3_calib_route_stage1b", "label": LABEL, "tier": TIER, "git_sha": head, "batch_nonce": secrets.token_hex(8),
           "follows": "results/r3/0938451_20261103T074420Z_calib_route_stage1.json",
           "registered_verdicts_unchanged": "A-R3-7 STOPPED, leg 1 INCONCLUSIVE (b317d73); nothing here is a gate",
           "thr_block_mean_calibration": thr_cal, "windows_per_s_cm_on_estimate": WIN_PER_S,
           "detection_definition": "attack S on every op, centre biased by b against it (|S - b|); P(>= 4 of 16 block hits) per "
                                   "tumbling window, and within 1 s of ops at the design CM-on rate (ESTIMATE), windows independent"}

    # ---- 4. tolerance (first: step 3 and 5 use it)
    assert abs(thr_cal - 9.13) < 0.01, thr_cal      # the thr_9p13 keys below name this value
    tol = {}
    for sn, s in SIGMAS.items():
        for tn, th in THRS.items():
            tol[f"{sn}_{tn}"] = tolerance(s, th if th is not None else thr_cal)
    res["tolerance"] = tol
    tol_use = {"model": tol["model_1p63_thr_9p13"]["bias_at_margin_budget"], "measured": tol["measured_1p79_thr_9p13"]["bias_at_margin_budget"]}

    res["drag_time_to_hide_corrected"] = {
        sn: {f"S_{S_:g}": {"displacement_needed_one_window": tol[f"{sn}_thr_9p13"][f"S_{S_:g}_bias_detection_0p95"]["one_window"],
                            "displacement_needed_within_1s": tol[f"{sn}_thr_9p13"][f"S_{S_:g}_bias_detection_0p95"]["within_1s"],
                            **{f"hours_at_cap_{c:g}": (lambda dn: None if dn is None else dn / c)(tol[f"{sn}_thr_9p13"][f"S_{S_:g}_bias_detection_0p95"]["within_1s"]) for c in CAPS_DRAG}}
             for S_ in EFFECTS} for sn in SIGMAS}
    for sn in SIGMAS:
        for S_ in EFFECTS:
            h = tol[f"{sn}_thr_9p13"][f"S_{S_:g}_bias_detection_0p95"]["hidden_1h_below_0p05"]
            res["drag_time_to_hide_corrected"][sn][f"S_{S_:g}"]["displacement_hidden_1h_below_0p05"] = h
            res["drag_time_to_hide_corrected"][sn][f"S_{S_:g}"].update({f"hours_hidden_at_cap_{c:g}": None if h is None else h / c for c in CAPS_DRAG})
    res["drag_time_to_hide_corrected"]["note"] = ("replaces stage 1's need = S - thr_b (the 50 % hit point); displacement at which "
                                                 "P(ALARM within 1 s) < 0.95; benign drift ignored. hours_at_cap_* = first point the per-second detection < 0.95 (still caught within minutes); "
                                                 "hours_hidden_at_cap_* = P(ALARM within 1 h) < 0.05, the hide criterion. Windows iid: flicker-correlated "
                                                 "hits make the real detection lower")

    # ---- 3. fixed-centre budget at effects 2 / 3 / 4 / 13
    rows = []
    for H in HOURS:
        d = drift_of(models, H)
        cell = {"hours": H, "drift_counts": d, "cases": {}}
        for mname in ("a_linear", "a_linear_ci_hi", "e_dT_0C", "e_dT_1C", "e_dT_3C"):
            b = abs(d[mname])
            cell["cases"][mname] = {sn: {"benign_margin_q_per_window": win(p_hit(b, s, thr_cal))[0] ** 3,
                                         **{f"S_{S_:g}": detect(S_, b, s, thr_cal) for S_ in EFFECTS}} for sn, s in SIGMAS.items()}
        rows.append(cell)
    res["fixed_centre_budget"] = {"centre_set_at_h": 1.0, "thr_block_mean": thr_cal, "rows": rows,
                                  "at_zero_bias": {sn: {f"S_{S_:g}": detect(S_, 0.0, s, thr_cal) for S_ in EFFECTS} for sn, s in SIGMAS.items()},
                                  "note": "(e) dT is an assumed excursion; its k is confounded with time"}

    # ---- 6 (truths) + 5. recal table on leg 1
    TR = truths(t, y, T, models)
    rate_pt, rate_hi = models["a_linear"]["params"][1], models["a_linear"]["param_ci95"][1][1]
    recal = {}
    for tn, tr in TR.items():
        tab = []
        for I_h in INTERVALS_H:
            for Rm in RECAL_MIN:
                cyc = recal_cycles(t, y, tr, I_h, Rm, S.WARM_H)
                row = recal_row(cyc, I_h, Rm, tol_use)
                e0 = np.array([c[1][0] for c in recal_cycles(t, y, tr, 0.0 + 1 / 60, Rm, S.WARM_H)])   # serving-start errors
                row["projected_a_point"] = projected(e0, rate_pt, I_h, tol_use)
                row["projected_a_ci_hi"] = projected(e0, rate_hi, I_h, tol_use)
                tab.append(row)
        recal[tn] = tab
    # check D: per-programming offsets (each boot ~1 min of capture: a 2-10 min recal does not fit inside one boot)
    d = S.check_d()
    gaps = np.nonzero(np.diff(d["t"]) > 10 / L.HOUR)[0]
    bounds = np.concatenate([[0], gaps + 1, [d["t"].size]])
    boot_means = np.array([d["y"][bounds[i]:bounds[i + 1]].mean() for i in range(len(bounds) - 1)])
    boot_dur_s = [float((d["t"][bounds[i + 1] - 1] - d["t"][bounds[i]]) * 3600) for i in range(len(bounds) - 1)]
    off_first = np.abs(boot_means[1:] - boot_means[0])
    res["periodic_recal"] = {"leg1_by_truth": recal, "tolerance_used": tol_use,
                             "check_d": {"n_boots": int(len(boot_means)), "boot_capture_s_median": float(np.median(boot_dur_s)),
                                         "boot_mean_sd": float(np.std(boot_means, ddof=1)),
                                         "abs_offset_vs_first_boot": {"p95": float(np.percentile(off_first, 95)), "max": float(off_first.max())},
                                         **{f"frac_boots_over_{kk}": float(np.mean(off_first > v)) for kk, v in tol_use.items()},
                                         "note": "a recal inside one boot does not fit (capture per boot < 2 min); the only check D "
                                                 "question is a centre carried across reprogramming"},
                             "note": "measured = sliding cycle starts every 1 min on leg 1 (overlapping; n_tumbling_cycles is the "
                                     "independent count); projected = measured serving-start error +- linear drift (a), wander not added; e0 pooled over all start times, the same for every interval (not like-for-like with measured)"}

    # ---- 6. replay error vs truth (replay itself does not depend on the truth)
    c0 = float(y[t < S.WARM_H].mean())
    replay = {}
    for name, law, cap in (("fixed", "step", 0.0), ("step_cap_0.25", "step", 0.25), ("step_cap_0.5", "step", 0.5), ("step_cap_1.0", "step", 1.0),
                           ("ewma_cap_off", "ewma", None)):
        c, _, _ = S.replay(t, bl, c0, k, law, cap, S.WARM_H)
        c = np.concatenate([[c0], c[:-1]])            # the centre a readout is judged against (pre-update; reviewer finding 3)
        m = (t >= max(S.WARM_H, t[0] + EDGE_H)) & (t <= t[-1] - EDGE_H)
        replay[name] = {tn: float(np.percentile(np.abs(c[m] - tr[m]), 95)) for tn, tr in TR.items()}
        replay[name]["spread"] = max(replay[name].values()) - min(replay[name].values())
    res["truth_sensitivity"] = {"replay_p95_abs_err": replay,
                                "recal_p95_bias_spread": [{"interval_h": r0["interval_h"], "recal_min": r0["recal_min"],
                                                           "by_truth": {tn: (recal[tn][i]["measured"] or {}).get("p95_bias") for tn in TR},
                                                           } for i, r0 in enumerate(recal["mean_pm5min"])],
                                "model_e_rms_vs_y": float(np.sqrt(np.mean((y - TR["model_e_fit"]) ** 2)))}

    # ---- 7. recal poisoning (SW-SYNTHETIC)
    pois = []
    for I_h in (0.5, 1.0):
        for Rm in (5, 10):
            sig = sigma_anchor(t, y, I_h, Rm, rate_pt, S.WARM_H)
            for kk in KS + (None,):
                benign = guard_run(t, y, I_h, Rm, rate_pt, sig, kk, S.WARM_H)
                n = len(benign)
                row = {"interval_h": I_h, "recal_min": Rm, "sigma_anchor": sig, "k": kk, "n_cycles": n,
                       "benign": {"first_try_reject_rate": float(np.mean([not r["try1"] for r in benign])),
                                  "false_alarm_rate": float(np.mean([r["alarm"] for r in benign])),
                                  "accepts_good_rate": float(np.mean([not r["alarm"] for r in benign]))},
                       "poison": {}}
                for off in POISON:
                    acc = []
                    for j in range(1, n):                              # cycle 0 has no prior anchor from a recal
                        lg = guard_run(t, y, I_h, Rm, rate_pt, sig, kk, S.WARM_H, poison_at=j, offset=off)
                        acc.append(not lg[j]["alarm"])
                    row["poison"][f"offset_{off:g}"] = {"accepted": int(sum(acc)), "rejected_alarm": int(len(acc) - sum(acc))}
                if kk == 2.0:
                    assert row["poison"]["offset_13"]["rejected_alarm"] == n - 1, "control: guard k=2 must reject a 13-count poison"
                if kk is None:
                    assert all(v["rejected_alarm"] == 0 for v in row["poison"].values()), "mutation: guard off must accept every poison"
                else:
                    row["max_undetected_poison_per_recal"] = kk * sig
                    need = tol["measured_1p79_thr_9p13"]["S_13_bias_detection_0p95"]["within_1s"]   # not stage 1's 13 - thr_b
                    assert need is not None
                    row["recals_to_hide_13_count_attack"] = float(np.ceil(need / (kk * sig)))
                    row["hours_to_hide_13_count_attack"] = row["recals_to_hide_13_count_attack"] * (I_h + Rm / 60)
                pois.append(row)
    res["poisoning"] = {"tier": "SW-SYNTHETIC offset on MEASURED-HW leg 1 readouts", "rows": pois,
                        "note": "the attacker adds the offset to every op of both recal tries of one cycle; sigma_anchor is "
                                "in-sample; c_pred uses the in-sample linear slope (a); the guard bounds ONE recal's poison to "
                                "k sigma, a repeated sub-threshold poison compounds like the slow drag"}

    out_dir = Path(a.dry) if a.dry else V.REPO / "results" / "r3"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{head[:7]}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_calib_route_stage1b.json"
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, indent=1, default=float) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""EXPLORATORY - not a gate, not pre-registered. R3 calibration route, stage 1 (zero board hours).

    python -m vlsi.r3.host.calib_route_stage1 [--n-sim N] [--dry DIR]

Offline only, on committed MEASURED-HW raw data (A-R3-7 leg 1, check D's CM-on c_on capture):
  2. drift vs the detection budget of a fixed centre (current check D calibration thresholds);
  3. verdict-gated benign re-centring replay (EWMA / bounded step, rate caps 0.25 / 0.5 / 1.0 counts/h);
  4. SW-SYNTHETIC slow-drag attack on the replay, with a cap-disabled mutation control;
  5. periodic benign re-calibration: availability vs interval for a centre error <= 0.25 counts.
Nothing here is PASS / FAIL and nothing changes a registered verdict.

Block judgement = detector_r3 rung 1 for CM on (r3_ref.DetectorRef): S^2 var_off > thr^2 V over N_BLK ops, in float.
shortcut: blocks are formed from consecutive CAPTURED ops inside one readout window (the chip judges every op),
so block counts and per-day rates are lower bounds on the chip's; upgrade only with an on-chip judgement log.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.optimize import brentq
from scipy.stats import binom, norm

from vlsi.r3.host import check_d_t_drift as CD
from vlsi.r3.host import cm_check_d as D
from vlsi.r3.host import drift_leg1_explore as X
from vlsi.r3.host import drift_legs as L
from vlsi.r3.host import drift_oc as O
from vlsi.r3.host import r3_ref as R
from vlsi.r3.host import validate_stamps as V

LABEL = "EXPLORATORY - not a gate, not pre-registered"
TIER = "MEASURED-HW raw, offline analysis, loaded dev host; section 4 attack is SW-SYNTHETIC"
EXPLORE_JSON = "results/r3/070b92f_20261103T063850Z_drift_leg1_exploratory.json"
CAPS = (0.25, 0.5, 1.0)                 # counts/h
EWMA_TAU_H = 10 / 60
TRUTH_HALF_H = 5 / 60                   # truth proxy: centred +-5 min rolling mean of readout means
TRUTH_SLOW_H = 30 / 60                  # second, slower truth proxy (+-30 min): wander below 30 min counted as noise
WARM_H = 10 / 60                        # initial centre = mean of the first 10 min (leg 1) / first boot (check D)
ATTACK_T0_H = 1.0
RAMPS = (0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0)   # attacker ramp, counts/h
S_ATT = (13.0, 20.0)                    # attack effect to hide (13 = calibration's alarm min_shift_lsb)
B_CUM = (1.0, 2.0, 4.0)                 # cumulative-update budgets, counts
ERR_MAX = 0.25


# --------------------------------------------------------------------------- detector constants (check D calibration)
def det_consts() -> dict:
    cal = json.loads(D.CAL_PATH.read_text())
    c = cal["fit"]["calib"]
    sr2, se2 = c["sr2_q"] / 256, c["se2_q"] / 256
    return {"thr": c["k1"] * max(c["mad"], 1), "sr2": sr2, "se2": se2, "var_off": sr2 + 2 * se2,
            "em": np.array(R.EM_Q, float) / 256, "c_on": cal["con"]["c_on"], "source": str(D.CAL_PATH.relative_to(V.REPO))}


def blocks_of(by_window: list[list[dict]], k: dict) -> dict:
    """Per readout: list of (sum b0, sum v) for each full N_BLK block of its captured ops, plus op arrays."""
    out = []
    for w in by_window:
        b = np.array([o["b0"] for o in w], float)
        v = k["sr2"] + k["em"][np.array([o["t"] for o in w])] * k["se2"]
        n = len(b) // R.N_BLK * R.N_BLK
        out.append((b[:n].reshape(-1, R.N_BLK).sum(1), v[:n].reshape(-1, R.N_BLK).sum(1), b, v))
    return out


def judge(blk, c: float, k: dict, shift: float = 0.0) -> tuple[np.ndarray, bool]:
    """Block hits (rung 1) and any per-op hit for one readout judged against centre c, ops offset by shift."""
    S, Vb, b, v = blk
    s = S + R.N_BLK * (shift - c)
    hits = s * s * k["var_off"] > k["thr"] ** 2 * Vb
    d = b + shift - c
    return hits, bool(np.any(d * d * k["var_off"] > k["thr"] ** 2 * v))


def window_logic(hits: np.ndarray, w: int = 16, n: int = 4, q: int = 3) -> dict:
    """r3_ref.DetectorRef._push on a block-hit sequence: first ALARM (both) and first margin_q push index."""
    hist, wpos, mwin, alarm, mq = 0, 0, 0, None, None
    for i, r1 in enumerate(hits):
        hist = ((hist << 1) | int(r1)) & ((1 << w) - 1)
        pc = bin(hist).count("1")
        if r1 and pc >= n and alarm is None:
            alarm = i
        if wpos + 1 >= w:
            wpos = 0
            if pc and pc < n:
                mwin += 1
                if mwin >= q and mq is None:
                    mq = i
            else:
                mwin = 0
        else:
            wpos += 1
    return {"alarm_at": alarm, "margin_q_at": mq}


# --------------------------------------------------------------------------- data
def leg1() -> dict:
    cfg = json.loads((V.REPO / X.CFG).read_text(encoding="utf-8"))
    raw = V.REPO / X.RAW
    want = next(r["sha256"] for r in V.manifest_rows() if r["file"] == X.RAW)
    if hashlib.sha256(raw.read_bytes()).hexdigest() != want:
        raise SystemExit("leg 1 raw sha256 != manifest: STOP")
    rd = [r for r in map(json.loads, raw.read_text(encoding="utf-8").splitlines()) if r.get("kind") == "readout"]
    s = L.series(rd, cfg["legs"]["1"]["cm"], cfg["readout"]["drop_last"])
    return {"t": s["t_h"], "y": s["y"], "by_window": s["by_window"], "cfg": cfg, "sha256": want,
            "period_s": float(np.median(np.diff([r["t_s"] for r in rd])))}


def check_d() -> dict:
    """Check D's 24 CM-on boots in wall-clock order, one point per captured window (as check_d_t_drift)."""
    raw = CD.RAW
    recs = [json.loads(ln) for ln in raw.read_text().splitlines()]
    t, y, bw = [], [], []
    for z in (r for r in recs if r["kind"] == "con_boot"):
        r = D.ops_of(z["windows"], True, 2)
        t0, kept = CD._ts(z["utc"]) - z["wall_s"], 0
        for i, w in enumerate(r["by_window"]):
            w = w[:4096 - kept]
            kept += len(w)
            if w:
                t.append(t0 + (i + 0.5) / len(r["by_window"]) * z["wall_s"])
                y.append(float(np.mean([o["b0"] for o in w])))
                bw.append(w)
    t = (np.array(t) - min(t)) / L.HOUR
    o = np.argsort(t)
    return {"t": t[o], "y": np.array(y)[o], "by_window": [bw[i] for i in o],
            "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(), "raw": str(raw.relative_to(V.REPO))}


def truth(t: np.ndarray, y: np.ndarray, half: float = TRUTH_HALF_H) -> np.ndarray:
    c = np.concatenate([[0.0], np.cumsum(y)])
    lo, hi = np.searchsorted(t, t - half), np.searchsorted(t, t + half, side="right")
    return (c[hi] - c[lo]) / (hi - lo)


# --------------------------------------------------------------------------- 3 / 4: the re-centring replay
def replay(t, blocks, c0, k, law: str, cap: float | None, t_start: float, ramp: float = 0.0, t_att: float = np.inf):
    """Centre per readout; updated only from readouts judged benign (no block hit, no op hit) against the
    current centre. law 'ewma': c += clip(dt/tau (ybar - c), +-cap dt); 'step': c += clip(ybar - c, +-cap dt).
    cap None = uncapped (mutation control). ramp: attacker adds ramp*(t - t_att) to every op from t_att."""
    c, out, hits_all, gated, prev = c0, np.empty(len(t)), [], 0, t_start
    for i, ti in enumerate(t):
        sh = ramp * (ti - t_att) if ti > t_att else 0.0
        if ti < t_start:
            out[i] = c
            continue
        hits, op_hit = judge(blocks[i], c, k, sh)
        hits_all.append(hits)
        dt = ti - prev
        prev = ti
        if not hits.any() and not op_hit and len(blocks[i][2]):
            e = blocks[i][2].mean() + sh - c
            step = e * min(1.0, dt / EWMA_TAU_H) if law == "ewma" else e
            if cap is not None:
                step = float(np.clip(step, -cap * dt, cap * dt))
            c += step
        else:
            gated += 1
        out[i] = c
    h = np.concatenate(hits_all) if hits_all else np.zeros(0, bool)
    return out, {"n_block_hits": int(h.sum()), "n_blocks": int(h.size), "gated_readouts": gated, **window_logic(h)}, h


def adev_at(x: np.ndarray, period_s: float, tau_s: float) -> float:
    return float(X.adev(x, np.array([max(1, int(round(tau_s / period_s)))]))[0])


def err_stats(t, e, t0):
    m = t >= t0
    hours = {}
    for h in range(int(np.ceil(t.max()))):
        k = m & (t >= h) & (t < h + 1)
        if k.any():
            hours[str(h + 1)] = {"rms": float(np.sqrt(np.mean(e[k] ** 2))), "max_abs": float(np.abs(e[k]).max())}
    return {"rms": float(np.sqrt(np.mean(e[m] ** 2))), "p95_abs": float(np.percentile(np.abs(e[m]), 95)),
            "max_abs": float(np.abs(e[m]).max()), "frac_within_0p25": float(np.mean(np.abs(e[m]) <= ERR_MAX)), "per_hour": hours}


# --------------------------------------------------------------------------- 2: drift vs budget
def budget(k, sigma_b_emp: float, vbar: float, blocks_per_h: float, models: dict) -> dict:
    sb = np.sqrt(vbar) / R.N_BLK                      # model block-mean SD
    thr_b = k["thr"] / np.sqrt(k["var_off"]) * sb     # block-mean threshold, counts
    def p_hit(mu, s):
        return float(norm.sf((thr_b - mu) / s) + norm.cdf((-thr_b - mu) / s))
    def win(p):
        """Per 16-block window: P(>= 1 and < 4 hits) (margin-window), P(>= 4 hits) (ALARM-capable)."""
        return float(binom.sf(0, 16, p) - binom.sf(3, 16, p)), float(binom.sf(3, 16, p))
    a = models["a_linear"]["params"]
    a_ci = models["a_linear"]["param_ci95"][1]
    e = models["e_exp_temp"]["params"]
    rows = []
    for H in (1, 4, 24):
        tc = 1.0                                      # centre set at 1 h after programming
        drift = {"a_linear": a[1] * H, "a_linear_ci95": [a_ci[0] * H, a_ci[1] * H],
                 "e_time_part": e[1] * (np.exp(-(tc + H) / e[2]) - np.exp(-tc / e[2]))}
        for dT in (0.0, 1.0, 3.0):
            drift[f"e_dT_{dT:g}C"] = drift["e_time_part"] + e[3] * dT
        cases = {}
        for name in ("a_linear", "e_dT_0C", "e_dT_1C", "e_dT_3C"):
            b = abs(drift[name])
            out = {"bias": b}
            for lab, s in (("model_sigma", sb), ("empirical_sigma", sigma_b_emp)):
                p = p_hit(b, s)
                mw, aw = win(p)
                out[lab] = {"p_block_false_hit": p, "p_window_margin": mw, "p_window_alarm": aw,
                            "p_margin_q_per_window_approx": mw ** 3,
                            "expected_block_false_hits_per_day": p * blocks_per_h * 24,
                            "miss": {f"S_{S:g}": {"p_block_hit": p_hit(S - b, s), "p_window_alarm": win(p_hit(S - b, s))[1]} for S in (thr_b, 13.0, 164.2)}}
            cases[name] = out
        rows.append({"hours": H, "drift_counts": drift, "cases": cases})
    zero = {lab: {"p_block_false_hit": p_hit(0, s), "p_window_alarm": win(p_hit(0, s))[1]} for lab, s in (("model_sigma", sb), ("empirical_sigma", sigma_b_emp))}
    budget_w = 1.69e-10
    b_max = {lab: float(brentq(lambda b: win(p_hit(b, s))[0] ** 3 - budget_w, 0.0, thr_b)) for lab, s in (("model_sigma", sb), ("empirical_sigma", sigma_b_emp))}
    return {"bias_at_margin_budget": b_max, "hours_to_bias_at_margin_budget_a_linear": {lab: v / a[1] for lab, v in b_max.items()},
            "thr": k["thr"], "var_off": k["var_off"], "vbar": vbar, "sigma_block_model": float(sb), "sigma_block_empirical": sigma_b_emp,
            "thr_block_mean_counts": float(thr_b), "blocks_per_h_captured_leg1": blocks_per_h, "at_zero_bias": zero,
            "check_b_budget_per_window": budget_w, "centre_set_at_h": 1.0, "rows": rows,
            "note": "e's dT is an assumed temperature excursion (not measured beyond 1 C); e's k is confounded with time"}


# --------------------------------------------------------------------------- 5: periodic re-calibration
def recal_grid(t, y, tr, t0) -> list[dict]:
    """Every I minutes the output is withheld for R minutes and the centre is set to the mean of those readouts.
    Error = centre - truth proxy over the following serving interval."""
    rows = []
    for I in (5, 10, 15, 20, 30, 45, 60, 90, 120):
        for Rm in (0.5, 1, 2, 5, 10):
            errs, s = [], t0
            while s + (Rm + I) / 60 <= t.max():
                k = (t >= s) & (t < s + Rm / 60)
                srv = (t >= s + Rm / 60) & (t < s + (Rm + I) / 60)
                if k.any() and srv.any():
                    errs.append(y[k].mean() - tr[srv])
                s += (Rm + I) / 60
            if errs:
                e = np.abs(np.concatenate(errs))
                rows.append({"interval_min": I, "recal_min": Rm, "availability": I / (I + Rm), "n_cycles": len(errs),
                             "p95_abs_err": float(np.percentile(e, 95)), "max_abs_err": float(e.max()),
                             "meets_0p25_p95": bool(np.percentile(e, 95) <= ERR_MAX and len(errs) >= 5)})   # >= 5 cycles, else one lucky cycle counts
    return rows


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    k = {"thr": 12, "var_off": 4.57, "sr2": 2.06, "se2": 1.26, "em": np.full(64, 21.5)}
    v = k["sr2"] + 21.5 * k["se2"]
    thr_b = k["thr"] / np.sqrt(k["var_off"]) * np.sqrt(R.N_BLK * v) / R.N_BLK
    blk = (np.array([R.N_BLK * (100 + thr_b + 0.01)]), np.array([R.N_BLK * v]), np.full(R.N_BLK, 100.0), np.full(R.N_BLK, v))
    assert judge(blk, 100.0, k)[0][0] and not judge(blk, 100.0, k, shift=-0.02)[0][0]     # threshold edge
    assert window_logic(np.array([1, 1, 1, 1] + [0] * 12, bool))["alarm_at"] == 3
    assert window_logic(np.array(([1] + [0] * 15) * 3, bool))["margin_q_at"] == 47
    # capped step tracks a slow ramp and is bounded by cap*t on a fast one
    t = np.arange(0, 2, 1 / 600)
    blocks = [(np.zeros(0), np.zeros(0), np.full(11, 100.0 + 5 * x), np.full(11, v)) for x in t]
    c, _, _ = replay(t, blocks, 100.0, k, "step", 0.5, 0.0)
    assert abs(c[-1] - 100.0 - 0.5 * t[-1]) < 0.01, c[-1]
    tr = truth(t, np.full(t.size, 3.0))
    assert np.allclose(tr, 3.0)


# --------------------------------------------------------------------------- main
def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-sim", type=int, default=O.N_OC)
    ap.add_argument("--dry", metavar="DIR", help="trial run into DIR: no clean-tree check, not a result")
    a = ap.parse_args(argv)
    _self_check()
    head = V._git("rev-parse", "HEAD")
    if not a.dry and V._git("status", "--porcelain", "--", "vlsi/r3/host/"):
        raise SystemExit("uncommitted analysis code: commit it first")
    k = det_consts()
    ex = json.loads((V.REPO / EXPLORE_JSON).read_text(encoding="utf-8"))
    out_dir = Path(a.dry) if a.dry else V.REPO / "results" / "r3"
    stem = f"{head[:7]}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_calib_route_stage1"
    res = {"check": "r3_calib_route_stage1", "label": LABEL, "tier": TIER, "git_sha": head, "batch_nonce": secrets.token_hex(8),
           "registered_verdicts_unchanged": "A-R3-7 STOPPED, leg 1 INCONCLUSIVE (b317d73); nothing here is a gate",
           "detector": {kk: (vv.tolist() if isinstance(vv, np.ndarray) else vv) for kk, vv in k.items() if kk != "em"}}

    # ---- 2. effect sizes (copied from the committed records at run time) and drift vs budget
    pa = json.loads((V.REPO / "results/r3/7ba254d_20261029T115326Z_regime_char.json").read_text())["result"]
    cc = json.loads((V.REPO / "results/r3/1cdf7cd_20261028T182128Z_check_c.json").read_text())["direct_estimation"]
    sh = json.loads((V.REPO / "vlsi/reports/r3_cm_shift_9594f02138ed4b99.json").read_text())
    cdd = json.loads((V.REPO / "vlsi/reports/r3_check_d_t_drift_6698a72d47d453be.json").read_text())
    res["effect_sizes"] = [
        {"effect": "Phase A positive control (stimulus)", "counts": pa["positive_control"]["shift"], "ci95": None, "source": "results/r3/7ba254d_20261029T115326Z_regime_char.json"},
        {"effect": "Phase A D_on (CM-on continuous vs single)", "counts": pa["contrasts"]["D_on"]["value"], "ci95": pa["contrasts"]["D_on"]["ci95"], "source": "results/r3/7ba254d_20261029T115326Z_regime_char.json"},
        {"effect": "Phase A D_off (CM-off continuous vs single)", "counts": pa["contrasts"]["D_off"]["value"], "ci95": pa["contrasts"]["D_off"]["ci95"], "source": "results/r3/7ba254d_20261029T115326Z_regime_char.json"},
        {"effect": "Phase A readout perturbation Rd", "counts": pa["contrasts"]["Rd"]["value"], "ci95": pa["contrasts"]["Rd"]["ci95"], "source": "results/r3/7ba254d_20261029T115326Z_regime_char.json"},
        {"effect": "Phase A temperature coefficient (counts/C)", "counts": pa["regressions"]["model_1"]["coef"]["temp_c"]["value"], "ci95": pa["regressions"]["model_1"]["coef"]["temp_c"]["ci95"], "source": "results/r3/7ba254d_20261029T115326Z_regime_char.json"},
        {"effect": "STEP A CM-on minus CM-off mean (9594f021)", "counts": sh["shift"], "ci95": sh["ci95_block_bootstrap"]["256"], "source": "vlsi/reports/r3_cm_shift_9594f02138ed4b99.json"},
        {"effect": "Check C direct estimation residual (single-op vs c_on)", "counts": cc["residual"], "ci95": cc["ci"], "source": "results/r3/1cdf7cd_20261028T182128Z_check_c.json"},
        {"effect": "Check D delta per E[m] end-point", "counts": cdd["a_t_dependence"]["physical_check"]["delta_counts_per_endpoint"], "ci95": cdd["a_t_dependence"]["physical_check"]["delta_ci95"], "source": "vlsi/reports/r3_check_d_t_drift_6698a72d47d453be.json"},
        {"effect": "Check D CM-on within-boot rate (counts/h, first 27 s)", "counts": cdd["b_drift"]["cm_on_within_boot"]["mean_rate_per_hour"], "ci95": cdd["b_drift"]["cm_on_within_boot"]["boot_ci95"], "source": "vlsi/reports/r3_check_d_t_drift_6698a72d47d453be.json"},
    ]
    g = leg1()
    t, y = g["t"], g["y"]
    bl = blocks_of(g["by_window"], k)
    tr = truth(t, y)
    tr30 = truth(t, y, TRUTH_SLOW_H)
    # empirical block-mean SD: block means minus their readout's truth proxy (slow drift removed)
    bm = np.concatenate([b[0] / R.N_BLK - tr[i] for i, b in enumerate(bl)])
    vbar = float(np.mean(np.concatenate([b[1] for b in bl])))
    n_blk = sum(len(b[0]) for b in bl)
    res["budget"] = budget(k, float(np.std(bm, ddof=1)), vbar, n_blk / (t.max() - t.min()), ex["models"])

    # fixed-centre baseline on leg 1 (centre = first 10 min mean)
    c0 = float(y[t < WARM_H].mean())
    runs = {"leg1": {}, "check_d": {}}
    fixed = np.full(t.size, c0)
    _, info, _ = replay(t, bl, c0, k, "step", 0.0, WARM_H)
    runs["leg1"]["fixed"] = {"err": err_stats(t, fixed - tr, WARM_H), "err_vs_30min_truth": err_stats(t, fixed - tr30, WARM_H), **info,
                             "adev_1h_of_y_minus_c": adev_at(y[t >= WARM_H] - c0, g["period_s"], 3600)}
    lg = g["cfg"]["legs"]["1"]
    blocks_oc = L.REFIT_BLOCKS + (int(lg["window_min"] * 30 / g["period_s"]),)
    curves = {}
    for law in ("ewma", "step"):
        for cap in CAPS + (None,):
            name = f"{law}_cap_{cap if cap is not None else 'off'}"
            c, info, _ = replay(t, bl, c0, k, law, cap, WARM_H)
            curves[name] = c
            r = y - c
            runs["leg1"][name] = {"err": err_stats(t, c - tr, WARM_H), "err_vs_30min_truth": err_stats(t, c - tr30, WARM_H), **info,
                                  "adev_1h_of_y_minus_c": adev_at(r[t >= WARM_H], g["period_s"], 3600),
                                  "oc_information_only": O.oc(L.noise_segments(t, r + y.mean(), lg["rule"], lg["window_min"], lg["duration_h"]),
                                                              blocks_oc, lg["rule"], lg["window_min"], g["period_s"], np.random.default_rng(L.SEED), a.n_sim)
                                  if law == "step" and cap is not None else None}
    # check D: 24 boots, ~19 min wall clock, centre = first boot mean
    d = check_d()
    bd = blocks_of(d["by_window"], k)
    trd = truth(d["t"], d["y"])
    t1 = d["t"][1:][np.diff(d["t"]) > 10 / L.HOUR][0]             # start of boot 2
    c0d = float(d["y"][d["t"] < t1].mean())
    runs["check_d"]["fixed"] = {"err": err_stats(d["t"], np.full(d["t"].size, c0d) - trd, t1), **replay(d["t"], bd, c0d, k, "step", 0.0, t1)[1]}
    for law in ("ewma", "step"):
        for cap in CAPS + (None,):
            c, info, _ = replay(d["t"], bd, c0d, k, law, cap, t1)
            runs["check_d"][f"{law}_cap_{cap if cap is not None else 'off'}"] = {"err": err_stats(d["t"], c - trd, t1), **info}
    runs["check_d"]["note"] = ("24 reprogrammings ~55 s apart; the sawtooth is per boot. ADEV at 1 h and OC are not computable "
                               "(19 min of wall clock). Truth proxy +-5 min spans ~5 boots.")
    runs["check_d"]["raw"], runs["check_d"]["raw_sha256"] = d["raw"], d["sha256"]
    res["recentring"] = runs

    # ---- 4. slow drag (SW-SYNTHETIC on leg 1 readouts)
    thr_b = res["budget"]["thr_block_mean_counts"]
    drag = []
    base = {f"{law}_{cap}": replay(t, bl, c0, k, law, cap, WARM_H)[0] for law in ("step", "ewma") for cap in CAPS + (None,)}
    for law in ("step", "ewma"):
        for cap in CAPS + (None,):
            for rho in RAMPS:
                c, info, _ = replay(t, bl, c0, k, law, cap, WARM_H, rho, ATTACK_T0_H)
                disp = c - base[f"{law}_{cap}"]
                m = t > ATTACK_T0_H
                row = {"law": law, "cap": cap, "ramp_per_h": rho, "max_displacement": float(disp[m].max()), **info,
                       "first_block_hit_h": None, "blind": {}, "cum_budget_trip_h": {}}
                for S in S_ATT:
                    need = S - thr_b
                    i = np.nonzero(m & (disp >= need))[0]
                    row["blind"][f"S_{S:g}"] = {"need_counts": need, "time_to_blind_h": float(t[i[0]] - ATTACK_T0_H) if i.size else None,
                                                "bound_h_if_capped": need / cap if cap else None}
                for B in B_CUM:
                    i = np.nonzero(m & (np.abs(c - c0) >= B))[0]
                    row["cum_budget_trip_h"][f"B_{B:g}"] = float(t[i[0]] - ATTACK_T0_H) if i.size else None
                drag.append(row)
    benign_cum = {f"{law}_{cap}": {f"B_{B:g}": (float(t[np.nonzero(np.abs(base[f'{law}_{cap}'] - c0) >= B)[0][0]]) if (np.abs(base[f'{law}_{cap}'] - c0) >= B).any() else None) for B in B_CUM}
                  for law in ("step", "ewma") for cap in CAPS + (None,)}
    res["slow_drag"] = {"tier": "SW-SYNTHETIC ramp on MEASURED-HW leg 1 readouts", "attack_start_h": ATTACK_T0_H,
                        "thr_block_mean_counts": thr_b, "rows": drag, "benign_cum_budget_trip_h_since_programming": benign_cum,
                        "note": "under a cap the drag rate is at most cap, so time-to-blind >= (need - e0) / (cap + |benign rate|); "
                                "leg 1 has 3 h after attack start, so slow caps cannot blind within the data and the bound is quoted"}

    # ---- 5. periodic re-calibration
    grid, grid30 = recal_grid(t, y, tr, WARM_H), recal_grid(t, y, tr30, WARM_H)
    best = {}
    for r in grid30:
        if r["meets_0p25_p95"] and r["availability"] > best.get(r["interval_min"], {}).get("availability", -1):
            best[r["interval_min"]] = r
    b_lin = ex["models"]["a_linear"]
    res["periodic_recal"] = {"grid_vs_5min_truth": grid, "grid_vs_30min_truth": grid30, "best_per_interval_vs_30min_truth": list(best.values()),
                             "analytic_a_linear_max_interval_h_drift_only": {"point": ERR_MAX / b_lin["params"][1],
                                                                              "ci95": [ERR_MAX / b_lin["param_ci95"][1][1], ERR_MAX / b_lin["param_ci95"][1][0]]},
                             "note": "error = recal mean - truth proxy; includes flicker; output withheld during recal; n_cycles is small at long intervals (4 h leg)"}

    # ---- plots
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    pngs = {}
    out_dir.mkdir(parents=True, exist_ok=True)

    def save(fig, key):
        pngs[key] = out_dir / f"{stem}_{key}.png"
        with open(pngs[key], "xb") as fh:
            fig.savefig(fh, dpi=110, format="png")
        plt.close(fig)
    fig, ax = plt.subplots(2, 1, figsize=(10, 7), sharex=True)
    ax[0].plot(t, tr, color="0.3", label="truth proxy (+-5 min)")
    ax[0].axhline(c0, color="k", ls=":", label="fixed centre")
    for cap in CAPS:
        ax[0].plot(t, curves[f"step_cap_{cap}"], label=f"step cap {cap}/h")
        ax[1].plot(t, curves[f"step_cap_{cap}"] - tr, label=f"step cap {cap}/h")
    ax[1].plot(t, c0 - tr, "k:", label="fixed")
    ax[1].axhspan(-ERR_MAX, ERR_MAX, color="g", alpha=0.1)
    ax[0].set_ylabel("centre (counts)")
    ax[1].set_ylabel("centre - truth (counts)")
    ax[1].set_xlabel("time since programming (h)")
    ax[0].legend(fontsize=7)
    ax[1].legend(fontsize=7)
    fig.suptitle(f"Leg 1 verdict-gated re-centring replay - {LABEL}")
    save(fig, "recentring")
    fig, ax = plt.subplots(figsize=(8, 5))
    for law, ls in (("step", "-"), ("ewma", "--")):
        for cap in CAPS + (None,):
            rows = [r for r in drag if r["law"] == law and r["cap"] == cap]
            ax.plot([r["ramp_per_h"] for r in rows], [r["max_displacement"] for r in rows], ls, marker="o", label=f"{law} cap {cap if cap else 'OFF'}")
    for S in S_ATT:
        ax.axhline(S - thr_b, color="r", lw=0.8, ls=":")
    ax.set_xscale("log")
    ax.set_xlabel("attacker ramp (counts/h), from 1 h")
    ax.set_ylabel("centre displacement by 4 h (counts)")
    ax.legend(fontsize=7)
    ax.set_title(f"Slow drag, SW-SYNTHETIC - {LABEL}", fontsize=9)
    save(fig, "drag")
    fig, ax = plt.subplots(figsize=(8, 5))
    for Rm in (0.5, 1, 2, 5, 10):
        rows = [r for r in grid30 if r["recal_min"] == Rm]
        ax.plot([r["interval_min"] for r in rows], [r["p95_abs_err"] for r in rows], marker="o", label=f"recal {Rm} min")
    ax.axhline(ERR_MAX, color="r", ls=":")
    ax.set_xlabel("serving interval (min)")
    ax.set_ylabel("p95 |centre error| (counts)")
    ax.legend(fontsize=7)
    ax.set_title(f"Periodic recal on leg 1, vs +-30 min truth - {LABEL}", fontsize=9)
    save(fig, "recal")
    res["pngs"] = {kk: {"file": p.name, "sha256": V.sha256_of(p)} for kk, p in pngs.items()}
    path = out_dir / f"{stem}.json"
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, indent=1, default=float) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

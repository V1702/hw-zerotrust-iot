"""Check D STOP follow-up: T-dependence model comparison and drift, from the committed check D calibration
record. Read-only, no board. M0 constant centre; M1 centre linear in T; M2 centre linear in E[m|T].

    python -m vlsi.r3.host.check_d_t_drift

Tier: analysis of existing MEASURED-HW data (prod 6698a72d, loaded dev host). Not a new measurement. Sysmon
was not recorded in this calibration session (config/r3_cm_check_d.json reads it on the benign boot only).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import time

import numpy as np
from scipy.stats import chi2

from vlsi.r3.host import cm_check_d as D
from vlsi.r3.host import cm_model

REPO = D.REPO
RAW = REPO / "vlsi/reports/r3_cm_check_d_calib_6698a72d47d453be_20261031T065348Z.jsonl"
CAL = D.CAL_PATH
PHASE_A = REPO / "vlsi/reports/r3_regime_char_6698a72d47d453be_20261029T073112Z.jsonl"
SEED, N_BOOT, OFF_SECS, OFF_SUB = 4242, 4000, 600.0, 10
MODELS = ("M0", "M1", "M2")


def covariate(name: str, t: np.ndarray, em: dict) -> np.ndarray | None:
    return {"M0": None, "M1": t.astype(float), "M2": np.array([em[str(int(x))] for x in t], float)}[name]


def ic(rss: float, n: int, k: int, sum_log_w: float = 0.0) -> dict:
    """Gaussian AIC / BIC at the ML variance; k counts the mean parameters (the variance is added)."""
    ll = -0.5 * (n * (np.log(2 * np.pi * rss / n) + 1) + sum_log_w)
    return {"loglik": float(ll), "aic": float(2 * (k + 1) - 2 * ll), "bic": float((k + 1) * np.log(n) - 2 * ll)}


def group_sums(y: np.ndarray, x: np.ndarray | None, w: np.ndarray, g: np.ndarray) -> np.ndarray:
    """Per group [n_w, Sx, Sy, Sxx, Sxy, Syy] (weights 1/w): a fit over any resample of groups adds these."""
    x = np.zeros_like(y) if x is None else x
    u = 1 / w
    return np.array([[u[m].sum(), (u * x)[m].sum(), (u * y)[m].sum(), (u * x * x)[m].sum(), (u * x * y)[m].sum(), (u * y * y)[m].sum()]
                     for m in (g == k for k in np.unique(g))])


def fit_sums(S: np.ndarray, within: bool) -> tuple[float, float, float]:
    """(slope, intercept, RSS) from group sums: one common intercept, or one per group (within)."""
    if within:
        c = S[:, [3, 4, 5]] - np.c_[S[:, 1] ** 2, S[:, 1] * S[:, 2], S[:, 2] ** 2] / S[:, [0]]
        sxx, sxy, syy = c.sum(0)
        a = None
    else:
        n, sx, sy, xx, xy, yy = S.sum(0)
        sxx, sxy, syy = xx - sx * sx / n, xy - sx * sy / n, yy - sy * sy / n
    b = sxy / sxx if sxx > 1e-9 else 0.0
    if not within:
        a = (sy - b * sx) / n
    return float(b), None if a is None else float(a), float(syy - b * sxy)


def compare_models(y: np.ndarray, t: np.ndarray, g: np.ndarray, em: dict, w: np.ndarray | None = None,
                   within: bool = False, seed: int = SEED, n_boot: int = N_BOOT) -> dict:
    """M0/M1/M2 with a group (boot) bootstrap of the slope and of the AIC differences. w: relative variances."""
    w = np.ones_like(y) if w is None else w
    n, slw = len(y), float(np.log(w).sum())
    k_base = len(np.unique(g)) if within else 1
    S = {m: group_sums(y, covariate(m, t, em), w, g) for m in MODELS}
    out = {}
    for m in MODELS:
        b, a, rss = fit_sums(S[m], within)
        out[m] = {"slope": b if m != "M0" else None, "intercept": a, "rss_w": rss,
                  **ic(rss, n, k_base + (m != "M0"), slw)}
    rng = np.random.default_rng(seed)
    gs = len(S["M0"])
    draws = {k: [] for k in ("M1", "M2", "dM1_M0", "dM2_M1", "dM2_M0")}
    for _ in range(n_boot):
        p = rng.integers(0, gs, gs)
        r = {m: fit_sums(S[m][p], within) for m in MODELS}
        nb = S["M0"][p, 0].sum()                       # the AIC difference scales with the weighted count
        d = {m: nb * np.log(r[m][2]) + 2 * (m != "M0") for m in MODELS}
        draws["M1"].append(r["M1"][0])
        draws["M2"].append(r["M2"][0])
        draws["dM1_M0"].append(d["M1"] - d["M0"])
        draws["dM2_M1"].append(d["M2"] - d["M1"])
        draws["dM2_M0"].append(d["M2"] - d["M0"])
    pc = lambda v: [float(x) for x in np.percentile(v, [2.5, 97.5])]
    out["M1"]["slope_ci95"], out["M2"]["slope_ci95"] = pc(draws["M1"]), pc(draws["M2"])
    out["delta_aic"] = {"M1_minus_M0": out["M1"]["aic"] - out["M0"]["aic"], "M2_minus_M1": out["M2"]["aic"] - out["M1"]["aic"],
                        "M2_minus_M0": out["M2"]["aic"] - out["M0"]["aic"],
                        "M2_minus_M1_group_bootstrap_ci95": pc(draws["dM2_M1"]), "M1_minus_M0_group_bootstrap_ci95": pc(draws["dM1_M0"])}
    out["delta_bic_M2_minus_M1"] = out["M2"]["bic"] - out["M1"]["bic"]
    out["n"], out["groups"], out["within_group_intercepts"], out["weighted"] = n, gs, within, bool((w != 1).any())
    return out


def bin_residuals(y: np.ndarray, t: np.ndarray, g: np.ndarray, em: dict) -> dict:
    """Each model's residual per T bin (the 5 cm_model quantile bins of the gate), group means removed."""
    yc = y - np.array([y[g == k].mean() for k in g])
    res = {}
    for m in MODELS:
        x = covariate(m, t, em)
        if x is None:
            e = yc
        else:
            xc = x - np.array([x[g == k].mean() for k in g])
            e = yc - xc * (xc @ yc) / (xc @ xc)
        res[m] = e
    out = []
    for idx in cm_model.bins_by_t([int(x) for x in t], 5):
        tt = t[idx]
        out.append({"t_range": [int(tt.min()), int(tt.max())], "n": len(idx), **{m: float(res[m][idx].mean()) for m in MODELS}})
    return {"bins": out, "worst": {m: max(abs(b[m]) for b in out) for m in MODELS}}


def per_group_slopes(y: np.ndarray, t: np.ndarray, g: np.ndarray, em: dict) -> dict:
    """One fit per boot: is the slope stable? Cochran Q (fixed-effect homogeneity), slope vs boot index."""
    out = {}
    keys = np.unique(g)
    for m in ("M1", "M2"):
        x = covariate(m, t, em)
        b, se = [], []
        for k in keys:
            s = g == k
            xc, yc = x[s] - x[s].mean(), y[s] - y[s].mean()
            bk = xc @ yc / (xc @ xc)
            b.append(bk)
            se.append(((yc - bk * xc) @ (yc - bk * xc) / (s.sum() - 2) / (xc @ xc)) ** 0.5)
        b, se = np.array(b), np.array(se)
        u = 1 / se ** 2
        pooled = float((u * b).sum() / u.sum())
        q = float((u * (b - pooled) ** 2).sum())
        tr = np.polyfit(np.arange(len(b)), b, 1)[0]
        out[m] = {"per_boot": [float(x) for x in b], "se_median": float(np.median(se)), "mean": float(b.mean()), "sd": float(b.std(ddof=1)),
                  "min": float(b.min()), "max": float(b.max()), "n_negative": int((b < 0).sum()), "cochran_q": q, "df": len(b) - 1,
                  "cochran_p": float(chi2.sf(q, len(b) - 1)), "trend_per_boot": float(tr)}
    return out


def trend_models(t_h: np.ndarray, y: np.ndarray, seed: int = SEED, n_boot: int = 1000) -> dict:
    """Constant / linear / a + b exp(-t/tau) (tau on a geometric grid) on a time series, per-hour rates.
    The tau CI resamples (t, y) pairs; a tau on a grid edge is not identified and is counted."""
    span = float(np.ptp(t_h))
    grid = np.geomspace(span / 50, span * 10, 120)

    def expfit(tt, yy):
        best = (np.inf, None, None, None)
        for tau in grid:
            A = np.c_[np.ones_like(tt), np.exp(-(tt - t_h.min()) / tau)]
            co, *_ = np.linalg.lstsq(A, yy, rcond=None)
            r = float(((yy - A @ co) ** 2).sum())
            if r < best[0]:
                best = (r, float(tau), float(co[0]), float(co[1]))
        return best
    n = len(y)
    r0 = float(((y - y.mean()) ** 2).sum())
    lin = np.polyfit(t_h, y, 1)
    r1 = float(((y - np.polyval(lin, t_h)) ** 2).sum())
    r2, tau, a, b = expfit(t_h, y)
    rng = np.random.default_rng(seed)
    slopes, taus = [], []
    for _ in range(n_boot):
        i = rng.integers(0, n, n)
        if np.ptp(t_h[i]) == 0:
            continue
        slopes.append(np.polyfit(t_h[i], y[i], 1)[0])
        taus.append(expfit(t_h[i], y[i])[1])
    edge = float(np.mean([x <= grid[0] or x >= grid[-1] for x in taus]))
    fits = {"constant": ic(r0, n, 1), "linear": ic(r1, n, 2), "exponential": ic(r2, n, 3)}
    return {"n": n, "span_h": span, "linear_per_hour": float(lin[0]), "linear_ci95": [float(x) for x in np.percentile(slopes, [2.5, 97.5])],
            "exp_tau_h": tau, "exp_tau_min": tau * 60, "exp_tau_ci95_min": [float(x) * 60 for x in np.percentile(taus, [2.5, 97.5])],
            "exp_tau_on_grid_edge_frac": edge, "exp_asymptote": a, "exp_amplitude": b, **{f"{k}_aic": v["aic"] for k, v in fits.items()},
            **{f"{k}_bic": v["bic"] for k, v in fits.items()}, "rss": {"constant": r0, "linear": r1, "exponential": r2}}


def _ts(utc: str) -> float:
    return dt.datetime.strptime(utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()


def main() -> int:
    if D._git("status", "--porcelain", "--untracked-files=no"):
        print("REFUSED: tracked files modified; the stamp needs a committed tree")
        return 2
    recs = [json.loads(ln) for ln in RAW.read_text().splitlines()]
    bs = [r for r in recs if r["kind"] == "con_boot"]
    cal = json.loads(CAL.read_text())
    se2, sr2 = cal["se2_q"] / 256, cal["sr2_q"] / 256
    em = cm_model.em_table()["e_m_given_t"]
    em = {k: float(v) for k, v in em.items()}
    y, t, g, tw, bw = [], [], [], [], []
    series_on, within_on = [], []
    for z in bs:
        r = D.ops_of(z["windows"], True, 2)
        t0 = _ts(z["utc"]) - z["wall_s"]
        kept = 0
        for i, w in enumerate(r["by_window"]):
            w = w[:4096 - kept]
            kept += len(w)
            if not w:
                continue
            frac = (i + 0.5) / len(r["by_window"]) * z["wall_s"]
            for o in w:
                y.append(o["b0"]); t.append(o["t"]); g.append(z["boot"]); tw.append(t0 + frac); bw.append(i)
            within_on.append({"boot": z["boot"], "s": frac, "mean": float(np.mean([o["b0"] for o in w]))})
        series_on.append({"boot": z["boot"], "t": t0 + z["wall_s"] / 2, "mean": z["mean"]})
    y, t, g = np.array(y, float), np.array(t), np.array(g)
    v = np.array([sr2 + em[str(int(x))] * se2 for x in t])
    v = v / v.mean()
    em_mean = float(np.mean([em[str(int(x))] for x in t]))

    a = {"pooled_ols": compare_models(y, t, g, em), "boot_intercepts_ols": compare_models(y, t, g, em, within=True),
         "boot_intercepts_wls": compare_models(y, t, g, em, w=v, within=True)}
    a["residuals_per_t_bin_boot_means_removed"] = bin_residuals(y, t, g, em)
    a["per_boot"] = per_group_slopes(y, t, g, em)
    a["e_m_op_mean"] = em_mean

    # CM off in the same session: 6 boots x 600 s (no stamps per window: time by window index, end-of-boot utc)
    off_sub, off_boot = [], []
    within_off = np.full((len(cal["boots"]), OFF_SUB), np.nan)
    for k, bt in enumerate(cal["boots"]):
        t1 = _ts(bt["utc"])
        wins = [w["b0"][1:-2] for w in bt["windows"] if w["ok"]]
        s = np.array_split(np.arange(len(wins)), OFF_SUB)
        all_m = float(np.mean(wins))
        off_boot.append({"boot": k, "t": t1 - OFF_SECS / 2, "mean": all_m})
        for j, idx in enumerate(s):
            m = float(np.mean([wins[i] for i in idx]))
            within_off[k, j] = m - all_m
            off_sub.append({"boot": k, "t": t1 - OFF_SECS + (j + 0.5) * OFF_SECS / OFF_SUB, "mean": m})

    t00 = min(x["t"] for x in off_sub)
    arr = lambda rows: (np.array([(x["t"] - t00) / 3600 for x in rows]), np.array([x["mean"] for x in rows]))
    ton, yon = arr(series_on)
    toff, yoff = arr(off_boot)
    toffs, yoffs = arr(off_sub)
    # within a boot: time since this boot's programming + the pre-burst link set-up
    w_on_s = np.array([x["s"] for x in within_on])
    w_on_y = np.array([x["mean"] for x in within_on]) - np.array([series_on[x["boot"]]["mean"] for x in within_on])
    prof_on = [float(w_on_y[np.floor(w_on_s / bs[0]["wall_s"] * 4).astype(int) == q].mean()) for q in range(4)]
    b_on = [np.polyfit(w_on_s[[x["boot"] == k for x in within_on]], w_on_y[[x["boot"] == k for x in within_on]], 1)[0] * 3600 for k in range(len(bs))]
    tsub = (np.arange(OFF_SUB) + 0.5) * OFF_SECS / OFF_SUB / 3600
    prof_off = np.nanmean(within_off, axis=0)
    b_off = [np.polyfit(tsub, within_off[k], 1)[0] for k in range(len(within_off))]
    rng = np.random.default_rng(SEED)
    bci = lambda b: [float(x) for x in np.percentile(rng.choice(b, size=(N_BOOT, len(b))).mean(1), [2.5, 97.5])]
    b = {"tier_note": "CM-on boots are 24 fresh programmings ~55 s apart; CM-off 6 fresh programmings ~10.5 min apart. Every across-boot series crosses a reprogram.",
         "cm_on_across_boots": trend_models(ton, yon), "cm_off_across_boots_means": trend_models(toff, yoff),
         "cm_off_across_session_1min_sub_blocks": trend_models(toffs, yoffs),
         "cm_on_within_boot": {"mean_rate_per_hour": float(np.mean(b_on)), "boot_ci95": bci(b_on), "span_s": bs[0]["wall_s"],
                               "profile_quarters_vs_boot_mean": prof_on},
         "cm_off_within_boot": {"mean_rate_per_hour": float(np.mean(b_off)), "boot_ci95": bci(b_off), "span_s": OFF_SECS,
                                "profile_tenths_vs_boot_mean": [float(x) for x in prof_off],
                                "per_boot_rate_per_hour": [float(x) for x in b_off]},
         "timeline_hours_from_first_cm_off_block": {"cm_off": [float(toff.min()), float(toff.max())], "cm_on": [float(ton.min()), float(ton.max())]},
         "cm_off_sawtooth_counts": {"fall_within_a_boot": float(np.mean(b_off)) * OFF_SECS / 3600,
                                    "step_per_boot_across_boots": float(np.polyfit(toff, yoff, 1)[0] * np.mean(np.diff(toff))),
                                    "rise_at_reprogram_implied": float(np.polyfit(toff, yoff, 1)[0] * np.mean(np.diff(toff)) - np.mean(b_off) * OFF_SECS / 3600)},
         "cm_on_span_min": float(np.ptp(ton)) * 60, "first6_last6_cm_on": [float(yon[:6].mean()), float(yon[-6:].mean())],
         "sysmon": "NOT RECORDED in this session: no temperature / VCCINT comparison is possible on these data"}

    # the physical reading of M2: delta per snapshot end-point. If the whole CM-on shift were delta x (m - 2),
    # then CM-on at m = 2 extrapolates to the CM-off level
    d2 = a["boot_intercepts_ols"]["M2"]
    co = float(y.mean())
    last_off = off_boot[-1]["mean"]
    delta = d2["slope"]
    a["physical_check"] = {"delta_counts_per_endpoint": delta, "delta_ci95": d2["slope_ci95"], "e_m_op_mean": em_mean, "cm_on_mean": co,
                           "cm_off_mean_last_boot": last_off, "cm_off_mean_all": float(np.mean([x["mean"] for x in off_boot])),
                           "c0_at_m0": co - delta * em_mean, "predicted_at_m2": co - delta * (em_mean - 2),
                           "predicted_minus_cm_off_last_boot": co - delta * (em_mean - 2) - last_off,
                           "shift_explained_counts": delta * (em_mean - 2), "shift_measured_vs_last_off": co - last_off}

    # single-op cell C of Phase A (same bitstream, per-op T recorded): is delta a property of the regime?
    pa = [json.loads(ln) for ln in PHASE_A.read_text().splitlines()]
    cb = [r for r in pa if r["kind"] == "block" and r["cell"] == "C" and isinstance(r["round"], int)]
    yc = np.array([x for r in cb for x in r["b0"]], float)
    tc = np.array([x for r in cb for x in r["t"]])
    gc = np.array([r["round"] for r in cb for _ in r["b0"]])
    a["single_op_phase_a_cell_c"] = {k: v for k, v in compare_models(yc, tc, gc, em, within=True).items()}

    out = {"analysis": "check_d_t_drift", "git_sha": D._git("rev-parse", "HEAD"), "batch_nonce": os.environ.get("ZT_BATCH_NONCE") or secrets.token_hex(8), "tier": "analysis of existing MEASURED-HW data, loaded dev host (prod 6698a72d); nothing new measured",
           "sources": [str(p.relative_to(REPO).as_posix()) for p in (RAW, CAL, PHASE_A)],
           "seed": SEED, "n_boot": N_BOOT, "a_t_dependence": a, "b_drift": b}
    # append-only: a new file per run, never over the committed report
    p = D.RESULTS / f"{out['git_sha'][:7]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_check_d_t_drift.json"
    p.write_text(json.dumps(out, indent=1) + "\n", newline="\n")
    print(p.relative_to(REPO))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

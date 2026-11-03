"""EXPLORATORY - not a gate, not pre-registered. A-R3-7 v3 leg 1 raw data (b317d73), after the STOP.

    python -m vlsi.r3.host.drift_leg1_explore [--n-sim N]

Reads the committed leg 1 raw (sha256 checked against the manifest first), writes one stamped JSON and PNGs
under results/r3/. Nothing here changes or re-decides the registered verdict (INCONCLUSIVE): every number is
information for the reviewer. Uses the registered series / noise_segments / oc / delta_table code paths.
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
from scipy.optimize import curve_fit

from vlsi.r3.host import drift_legs as L
from vlsi.r3.host import drift_oc as O
from vlsi.r3.host import validate_stamps as V

LABEL = "EXPLORATORY - not a gate, not pre-registered"
TIER = "MEASURED-HW (analysis), loaded dev host"
RAW = "vlsi/reports/r3_drift_leg1_6698a72d47d453be_20261102T150113Z.jsonl"
CFG = "config/r3_drift_legs_v3.json"
SLOPE_BOUND = 0.1           # counts/h, the registered settle bound: used only to report a time, never a verdict
TIME_BELOW = ("b_exp", "c_exp2", "e_exp_temp")   # models with a decaying trend; T held fixed for e (reported, not observed slope)
N_BOOT = 300
BLOCK_MIN = 10              # moving-block bootstrap on 1-min means: keeps 10-min autocorrelation in the CIs


# --------------------------------------------------------------------------- models (t in h, T in degC)
def lin(t, a, b):
    return a + b * t


def exp1(t, c, A, tau):
    return c + A * np.exp(-t / tau)


def exp2(t, c, A1, t1, A2, t2):
    return c + A1 * np.exp(-t / t1) + A2 * np.exp(-t / t2)


def temp_lin(X, a, k):
    return a + k * X[1]


def exp_temp(X, c, A, tau, k):
    return c + A * np.exp(-X[0] / tau) + k * X[1]


MODELS = {   # name -> (f, uses_T, p0, bounds)
    "a_linear": (lin, False, [4620, 0.3], (-np.inf, np.inf)),
    "b_exp": (exp1, False, [4625, -5, 0.5], ([-np.inf, -np.inf, 1 / 60], [np.inf, np.inf, 200])),
    "c_exp2": (exp2, False, [4625, -5, 0.1, -5, 3], ([-np.inf, -np.inf, 1 / 60, -np.inf, 1 / 60], [np.inf, np.inf, 200, np.inf, 200])),
    "d_temp": (temp_lin, True, [4600, 0.8], (-np.inf, np.inf)),
    "e_exp_temp": (exp_temp, True, [4600, -5, 0.5, 0.8], ([-np.inf, -np.inf, 1 / 60, -np.inf], [np.inf, np.inf, 200, np.inf])),
}


def _x(name, t, T):
    return np.vstack([t, T]) if MODELS[name][1] else t


def fit(name, t, T, y, p0=None):
    f, _, p, b = MODELS[name]
    popt, _ = curve_fit(f, _x(name, t, T), y, p0=p0 if p0 is not None else p, bounds=b, maxfev=20000)
    return popt


def slope_of(name, popt, t):
    """d model / dt at time t (counts/h), the trend part only (T held fixed)."""
    if name in ("a_linear",):
        return np.full_like(t, popt[1])
    if name == "b_exp":
        return -popt[1] / popt[2] * np.exp(-t / popt[2])
    if name == "c_exp2":
        return -popt[1] / popt[2] * np.exp(-t / popt[2]) - popt[3] / popt[4] * np.exp(-t / popt[4])
    if name == "e_exp_temp":
        return -popt[1] / popt[2] * np.exp(-t / popt[2])
    return np.zeros_like(t)


def time_below(name, popt, horizon_h=1000.0):
    """First time since programming after which |trend slope| stays < SLOPE_BOUND; None if not within horizon."""
    g = np.concatenate([np.linspace(0, 10, 10001), np.linspace(10, horizon_h, 20000)])
    above = np.abs(slope_of(name, popt, g)) >= SLOPE_BOUND
    if not above.any():
        return 0.0
    i = np.nonzero(above)[0][-1]
    return None if i == len(g) - 1 else float(g[i + 1])


def aic(rss, n, k):
    return float(n * np.log(rss / n) + 2 * k)


def block_boot(name, t, T, y, popt, rng, n_boot=N_BOOT, block=BLOCK_MIN):
    """Moving-block bootstrap of the residuals: parameter and time-below CIs (95 % percentile)."""
    fitted = MODELS[name][0](_x(name, t, T), *popt)
    r = y - fitted
    n, ps, tb = len(y), [], []
    for _ in range(n_boot):
        starts = rng.integers(0, n - block + 1, size=n // block + 1)
        rb = np.concatenate([r[s:s + block] for s in starts])[:n]
        try:
            p = fit(name, t, T, fitted + rb, p0=popt)
        except (RuntimeError, ValueError):
            continue
        ps.append(p)
        if name in TIME_BELOW:
            tb.append(time_below(name, p))
    ps = np.array(ps)
    ci = np.percentile(ps, [2.5, 97.5], axis=0).T.tolist() if len(ps) else None
    finite = [x for x in tb if x is not None]
    return {"n_ok": len(ps), "param_ci95": ci,
            "time_below_ci95_h": np.percentile(finite, [2.5, 97.5]).tolist() if finite else None,
            "time_below_none_frac": float(1 - len(finite) / len(tb)) if tb else None}


# --------------------------------------------------------------------------- Allan deviation
def adev(x: np.ndarray, ms: np.ndarray) -> np.ndarray:
    """Overlapping Allan deviation of the series x (one value per readout) at averaging lengths ms (samples)."""
    c = np.concatenate([[0.0], np.cumsum(x)])
    out = []
    for m in ms:
        a = (c[m:] - c[:-m]) / m                      # running means of length m
        d = a[m:] - a[:-m]
        out.append(np.sqrt(0.5 * np.mean(d * d)) if len(d) else np.nan)
    return np.array(out)


def adev_regions(tau_s: np.ndarray, ad: np.ndarray) -> list[dict]:
    """Local log-log slope by decade: about -0.5 white, 0 flicker, +0.5 random walk, +1 drift."""
    out, lt, la = [], np.log10(tau_s), np.log10(ad)
    for lo in np.arange(np.floor(lt.min()), lt.max(), 1.0):
        m = (lt >= lo) & (lt < lo + 1) & np.isfinite(la)
        if m.sum() < 3:
            continue
        s = float(np.polyfit(lt[m], la[m], 1)[0])
        kind = "white" if s < -0.3 else "flicker" if s < 0.25 else "random walk" if s < 0.75 else "drift"
        out.append({"tau_s": [float(10 ** lo), float(10 ** (lo + 1))], "loglog_slope": s, "kind": kind})
    return out


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    rng = np.random.default_rng(1)
    t = np.arange(240) / 60
    y = 4630 - 8 * np.exp(-t / 0.4) + rng.normal(0, 0.05, t.size)
    p = fit("b_exp", t, t, y)
    assert abs(p[2] - 0.4) < 0.05 and abs(p[1] + 8) < 0.5, p
    tb = time_below("b_exp", p)                       # analytic 0.4 * ln(8 / (0.4 * 0.1)) = 2.12 h
    assert abs(tb - 0.4 * np.log(8 / 0.04)) < 0.1, tb
    w = rng.normal(0, 1, 20000)
    ms = np.array([1, 10, 100, 1000])
    s = np.polyfit(np.log10(ms), np.log10(adev(w, ms)), 1)[0]
    assert abs(s + 0.5) < 0.1, s                      # white noise: -1/2
    rw = np.cumsum(w)
    s = np.polyfit(np.log10(ms[1:]), np.log10(adev(rw, ms[1:])), 1)[0]
    assert abs(s - 0.5) < 0.15, s                     # random walk: +1/2


# --------------------------------------------------------------------------- main
def _minute_means(t, y, T, V_):
    rows = []
    for m in range(int(np.ceil(t.max() * 60))):
        k = (t >= m / 60) & (t < (m + 1) / 60)
        if k.any():
            rows.append((t[k].mean(), y[k].mean(), T[k].mean(), V_[k].mean()))
    return np.array(rows).T


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-sim", type=int, default=O.N_OC)
    ap.add_argument("--dry", metavar="DIR", help="trial run into DIR: no clean-tree check, not a result")
    a = ap.parse_args(argv)
    _self_check()
    repo = V.REPO
    raw = repo / RAW
    want = next(r["sha256"] for r in V.manifest_rows() if r["file"] == RAW)
    got = hashlib.sha256(raw.read_bytes()).hexdigest()
    if got != want:
        raise SystemExit(f"raw sha256 {got} != manifest {want}: STOP")
    head = V._git("rev-parse", "HEAD")
    if not a.dry and V._git("status", "--porcelain", "--", "vlsi/r3/host/"):
        raise SystemExit("uncommitted analysis code: commit it first")
    cfg = json.loads((repo / CFG).read_text(encoding="utf-8"))
    recs = [json.loads(ln) for ln in raw.read_text(encoding="utf-8").splitlines() if ln.strip()]
    rd = [r for r in recs if r["kind"] == "readout"]
    Lg, RO = cfg["legs"]["1"], cfg["readout"]
    s = L.series(rd, Lg["cm"], RO["drop_last"])
    t, y = s["t_h"], s["y"]
    env = {r["t_s"] / L.HOUR: r["env"] for r in rd}
    T = np.array([env[x]["temp_c"] for x in t], float)
    Vc = np.array([env[x]["vccint_v"] for x in t], float)
    period = float(np.median(np.diff([r["t_s"] for r in rd])))
    utc = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stem = f"{head[:7]}_{utc}_drift_leg1_exploratory"
    out_dir = Path(a.dry) if a.dry else repo / "results" / "r3"

    # 4. ten-minute table
    ten = []
    for k in range(int(np.ceil(t.max() * 6))):
        m = (t >= k / 6) & (t < (k + 1) / 6)
        if m.any():
            ten.append({"min_from": 10 * k, "n": int(m.sum()), "mean": float(y[m].mean()), "sd": float(y[m].std(ddof=1)) if m.sum() > 1 else None,
                        "temp_c": float(T[m].mean()), "vccint_v": float(Vc[m].mean())})

    # 5. trend models on 1-min means
    tm, ym, Tm, Vm = _minute_means(t, y, T, Vc)
    rng = np.random.default_rng(L.SEED)
    models = {}
    for name, (f, _, _, _) in MODELS.items():
        try:
            p = fit(name, tm, Tm, ym)
        except (RuntimeError, ValueError) as ex:
            models[name] = {"error": str(ex)}
            continue
        rss = float(np.sum((ym - f(_x(name, tm, Tm), *p)) ** 2))
        models[name] = {"params": p.tolist(), "rss": rss, "n": int(tm.size), "k": len(p), "aic": aic(rss, tm.size, len(p)),
                        "slope_at_4h": float(slope_of(name, p, np.array([4.0]))[0]),
                        "time_below_0p1_h": time_below(name, p) if name in TIME_BELOW else None,
                        **block_boot(name, tm, Tm, ym, p, rng)}
    models = {k: m for k, m in models.items() if "error" not in m} | {k: m for k, m in models.items() if "error" in m}
    best = min(m["aic"] for m in models.values() if "aic" in m)
    for m in (m for m in models.values() if "aic" in m):
        m["delta_aic"] = m["aic"] - best

    # 6. Allan deviation of full-rate residuals; exploratory OC on residuals
    ms = np.unique(np.round(np.logspace(0, np.log10(L.HOUR / period), 40)).astype(int))
    tau_s = ms * period
    blocks = L.REFIT_BLOCKS + (int(Lg["window_min"] * 30 / period),)
    ad, oc = {}, {}
    oc["registered_raw_reproduced"] = O.oc(L.noise_segments(t, y, Lg["rule"], Lg["window_min"], Lg["duration_h"]),
                                           blocks, Lg["rule"], Lg["window_min"], period, np.random.default_rng(L.SEED), a.n_sim)
    for name, m in ((k, m) for k, m in models.items() if "params" in m):
        f = MODELS[name][0]
        r = y - f(_x(name, t, T), *m["params"])
        a_ = adev(r, ms)
        ad[name] = {"tau_s": tau_s.tolist(), "adev": a_.tolist(), "regions": adev_regions(tau_s, a_)}
        if name in TIME_BELOW:
            oc[name] = O.oc(L.noise_segments(t, r + y.mean(), Lg["rule"], Lg["window_min"], Lg["duration_h"]),
                            blocks, Lg["rule"], Lg["window_min"], period, np.random.default_rng(L.SEED), a.n_sim)

    # 7. delta per hour (registered delta_table) vs die temperature
    delta = L.delta_table(s["by_window"], t, L.em_model()[0], Lg["duration_h"], Lg["delta_rule"])
    for h in (h for h in delta.get("hours", []) if h.get("delta") is not None):
        k = (t >= h["hour"] - 1) & (t < h["hour"])
        h["temp_c"] = float(T[k].mean())
        h["ci95"] = [h["delta"] - h["hw"], h["delta"] + h["hw"]]
    hd = np.array([[h["temp_c"], h["delta"]] for h in delta.get("hours", []) if "temp_c" in h]).reshape(-1, 2)
    delta_vs_temp = {"per_c": float(np.polyfit(hd[:, 0], hd[:, 1], 1)[0]), "n_hours": len(hd),
                     "note": "3 hourly points: descriptive only"} if len(hd) >= 2 else None

    # 8. early segment vs check D's transient
    e = tm < 20 / 60
    pe, cov = np.polyfit(tm[e], ym[e], 1, cov=True)
    early = {"first_20min_slope_per_h": float(pe[0]), "se_naive": float(np.sqrt(cov[0, 0])), "n_minutes": int(e.sum())}
    e60 = tm < 1.0
    try:
        p60 = fit("b_exp", tm[e60], Tm[e60], ym[e60])
        early["first_60min_exp"] = {"A": float(p60[1]), "tau_min": float(p60[2] * 60), "c": float(p60[0]),
                                    "initial_slope_per_h": float(-p60[1] / p60[2])}
    except RuntimeError as ex:
        early["first_60min_exp"] = {"error": str(ex)}
    early["temp_first_20min_c"] = [float(Tm[e].min()), float(Tm[e].max())]
    for lim in (60, 600):                         # readout level: check D's -82/h was its first 27 s after a boot
        k = t * L.HOUR < lim
        pk, ck = np.polyfit(t[k], y[k], 1, cov=True)
        early[f"first_{lim}s_slope_per_h"] = {"slope": float(pk[0]), "se_naive": float(np.sqrt(ck[0, 0])), "n": int(k.sum()),
                                              "t_first_s": float(t[k].min() * L.HOUR)}
    early["check_d_reference"] = ("current_state.md 2026-10-31 / results/r3/b5946b1_*_check_d_t_drift.json: CM-on first 27 s after "
                                  "a boot -82 counts/h [-118, -44]; CM-on across 24 boots -3.68/h over 19 min; CM-off 1-min blocks "
                                  "tau 15 min [8.5, 43] across 6 reprograms (not a warm-up constant); no temperature recorded")

    # plots
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    pngs = {}
    out_dir.mkdir(parents=True, exist_ok=True)

    def save(fig, key):                           # "xb": never overwrite a file
        pngs[key] = out_dir / f"{stem}_{key}.png"
        with open(pngs[key], "xb") as fh:
            fig.savefig(fh, dpi=110, format="png")
        plt.close(fig)
    fig, ax = plt.subplots(3, 1, figsize=(10, 8), sharex=True)
    ax[0].plot(t, y, ",", color="0.75", label="readout")
    ax[0].plot(tm, ym, "-", color="C0", label="1-min mean")
    ax[0].plot([r["min_from"] / 60 + 1 / 12 for r in ten], [r["mean"] for r in ten], "o", color="C1", label="10-min mean")
    lo, hi = np.percentile(y, [0.5, 99.5])
    ax[0].set_ylim(lo, hi)
    ax[0].set_ylabel("B0 (counts)")
    ax[0].legend(loc="lower right")
    ax[1].plot(tm, Tm, color="C3")
    ax[1].set_ylabel("die temp (C)")
    ax[2].plot(tm, Vm, color="C2")
    ax[2].set_ylabel("VCCINT (V)")
    ax[2].set_xlabel("time since programming (h)")
    fig.suptitle(f"A-R3-7 leg 1 - {LABEL}")
    save(fig, "timeseries")
    fig, ax = plt.subplots(len(MODELS), 1, figsize=(10, 11), sharex=True)
    for i, (name, m) in enumerate((k, m) for k, m in models.items() if "params" in m):
        f = MODELS[name][0]
        ax[i].plot(tm, ym - f(_x(name, tm, Tm), *m["params"]), color="C0")
        ax[i].axhline(0, color="0.5")
        ax[i].set_ylabel(name, fontsize=8)
    ax[-1].set_xlabel("time since programming (h)")
    fig.suptitle(f"Residuals of 1-min means - {LABEL}")
    save(fig, "residuals")
    fig, ax = plt.subplots(figsize=(8, 6))
    for name, d in ad.items():
        ax.loglog(d["tau_s"], d["adev"], ".-", label=name)
    ax.set_xlabel("tau (s)")
    ax.set_ylabel("Allan deviation (counts)")
    ax.legend()
    ax.grid(True, which="both", alpha=0.3)
    ax.set_title(f"ADEV of residuals - {LABEL}")
    save(fig, "adev")

    nonce = secrets.token_hex(8)
    res = {"check": "r3_drift_leg1_exploratory", "label": LABEL, "tier": TIER, "git_sha": head, "batch_nonce": nonce,
           "registered_verdict_unchanged": "INCONCLUSIVE (b317d73); nothing in this file is a gate or changes it",
           "raw": RAW, "raw_sha256": got,
           "notes": ["time_below_0p1_h is the model trend slope with T held fixed (e_exp_temp), not the registered observed slope",
                     "time_below CIs drop bootstrap replicates that never fall below 0.1 within 1000 h; their share is time_below_none_frac",
                     "Allan deviation treats readouts as uniform at the median period; windows with no usable ops are dropped, so tau is approximate across gaps",
                     "parameter CIs: moving-block bootstrap (10-min blocks) of 1-min-mean residuals, 95 % percentile"], "config": CFG, "n_readouts": len(rd), "period_s_median": period,
           "ten_minute": ten, "models": models, "allan": ad, "oc_on_residuals_information_only": oc,
           "delta": delta, "delta_vs_temp": delta_vs_temp, "early_vs_check_d": early,
           "pngs": {k: {"file": p.name, "sha256": V.sha256_of(p)} for k, p in pngs.items()}}
    path = out_dir / f"{stem}.json"
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, indent=1, default=float) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

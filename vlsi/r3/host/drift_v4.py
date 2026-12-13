"""L-08 drift legs v4: the temperature-conditioned slope judge and its operating characteristic (C-09, #30).

The gated statistic is the slope of b0_diff over the leg's final window after regressing out the XADC die temperature
(one k fitted per leg): y = a + k*T + s*t. The raw slope is reported. SW-SYNTHETIC OC; nothing here touches a board.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

from vlsi.r3.host import drift_oc

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "config" / "r3_drift_legs_v4.json"
TEMP_REGRESSOR = True            # switched off only by the guard-off mutation test: the conditioned slope then equals the raw slope
_SHA = re.compile(r"[0-9a-f]{64}")


class DriftV4ConfigError(Exception):
    """The registered constants are unusable: judge nothing."""


def load_config(path: Path | None = None) -> dict:
    cfg = json.loads(Path(path or CONFIG).read_text(encoding="utf-8"))
    if not (isinstance(cfg.get("bitstream_sha256"), str) and _SHA.fullmatch(cfg["bitstream_sha256"])):
        raise DriftV4ConfigError(f"bitstream_sha256 is not a 64-hex SHA-256 ({cfg.get('bitstream_sha256')!r})")
    if cfg.get("version") != 4 or cfg.get("gated_stat") != "t_conditioned_slope":
        raise DriftV4ConfigError("not a v4 temperature-conditioned config")
    for k in ("legs", "settle", "coverage_min", "readout_period_s"):
        if k not in cfg:
            raise DriftV4ConfigError(f"config lacks {k}")
    return cfg


def _moments(t, y, T):
    tc, Tc, yc = t - t.mean(axis=-1, keepdims=True), T - T.mean(axis=-1, keepdims=True), y - y.mean(axis=-1, keepdims=True)
    return tc, Tc, yc, (tc * tc).sum(-1), (Tc * Tc).sum(-1), (tc * Tc).sum(-1), (tc * yc).sum(-1), (Tc * yc).sum(-1)


def _solve(Stt, STT, StT, Sty, STy):
    """(slope, k) of y ~ a + k*T + s*t from centred sums; NaN when T and t are (numerically) collinear."""
    det = STT * Stt - StT ** 2
    with np.errstate(divide="ignore", invalid="ignore"):
        ok = det > 1e-9 * STT * Stt
        s = np.where(ok, (STT * Sty - StT * STy) / det, np.nan)
        k = np.where(ok, (Stt * STy - StT * Sty) / det, np.nan)
    return s, k


def conditioned_slope(t_h: np.ndarray, y: np.ndarray, temp_c: np.ndarray, window_min: float, t_end: float | None = None) -> dict:
    """OLS fit over the final window_min minutes ending at t_end (default: the last readout). Only readouts with a finite
    time, value and temperature are used. {"slope", "k", "raw_slope", "ci95", "n"}: ci95 is reported, never gated."""
    t, y, T = (np.asarray(a, float) for a in (t_h, y, temp_c))
    end = float(t[np.isfinite(t)].max()) if t_end is None else t_end
    m = np.isfinite(t) & np.isfinite(y) & np.isfinite(T) & (t > end - window_min / 60) & (t <= end + 1e-9)
    t, y, T = t[m], y[m], T[m]
    nan = {"slope": float("nan"), "k": float("nan"), "raw_slope": float("nan"), "ci95": [float("nan")] * 2, "n": int(m.sum())}
    if t.size < 4:
        return nan
    tc, Tc, yc, Stt, STT, StT, Sty, STy = _moments(t, y, T)
    raw = float(Sty / Stt)
    if TEMP_REGRESSOR:
        s, k = (float(v) for v in _solve(Stt, STT, StT, Sty, STy))
    else:
        s, k = raw, float("nan")
    if not math.isfinite(s):
        return {**nan, "raw_slope": raw}
    resid = yc - s * tc - (k * Tc if TEMP_REGRESSOR and math.isfinite(k) else 0.0)
    phi = float(np.clip((resid[:-1] @ resid[1:]) / max(resid @ resid, 1e-300), 0.0, 0.95))       # AR(1) inflation of the OLS SE
    denom = (Stt - StT ** 2 / STT) if TEMP_REGRESSOR and STT > 0 else Stt
    se = math.sqrt((resid @ resid) / max(t.size - 3, 1) / denom * (1 + phi) / (1 - phi))
    return {"slope": s, "k": k, "raw_slope": raw, "ci95": [s - 1.96 * se, s + 1.96 * se], "n": int(t.size)}


def judge_leg(rec: dict, cfg: dict, leg: str) -> dict:
    """Coverage first (a short or gappy leg is INCONCLUSIVE, never a PASS on fewer readouts; a NaN T is a missing readout), then
    PASS iff |conditioned slope| <= settle. A slope that cannot be estimated (T collinear with time) is INCONCLUSIVE."""
    L = cfg["legs"][leg]
    t, y, T = (np.asarray(rec[k], float) for k in ("t_h", "y", "temp_c"))
    end = float(L["duration_h"])
    expected = round(L["window_min"] * 60 / cfg["readout_period_s"])
    inwin = np.isfinite(t) & (t > end - L["window_min"] / 60) & (t <= end + 1e-9)
    valid = inwin & np.isfinite(y) & np.isfinite(T)
    # one readout per acquisition slot at the registered cadence: repeated timestamps are one readout, not many
    slot = np.rint((t - (end - L["window_min"] / 60)) * 3600 / cfg["readout_period_s"]).astype(np.int64, copy=False) if t.size else t
    first = np.zeros(t.size, bool)
    first[np.flatnonzero(valid)[np.unique(slot[valid], return_index=True)[1]]] = True
    coverage = float(first.sum() / expected)
    t, y, T = t[first | ~valid], y[first | ~valid], T[first | ~valid]
    out = {"leg": leg, "coverage": coverage, "coverage_min": cfg["coverage_min"], "expected_readouts": expected}
    if round(coverage, 9) < cfg["coverage_min"]:
        return {"verdict": "INCONCLUSIVE", "reason": "coverage below the registered minimum", **out}
    fit = conditioned_slope(t, y, T, L["window_min"], end)
    out |= {k: fit[k] for k in ("slope", "k", "raw_slope", "ci95")}
    if not math.isfinite(fit["slope"]):
        return {"verdict": "INCONCLUSIVE", "reason": "slope not estimable (temperature collinear with time)", **out}
    return {"verdict": "PASS" if round(abs(fit["slope"]), 9) <= round(cfg["settle"], 9) else "FAIL", **out}


def _temperature_paths(model: dict, n: int, window_min: float, batch: int, rng) -> np.ndarray:
    """(batch, n) die temperature: an AR(1) at one-minute resolution, linearly interpolated to the readouts, quantised to the XADC LSB."""
    m = int(math.ceil(window_min)) + 1
    x = drift_oc.ar1_series(math.exp(-1.0 / model["tau_min"]), model["sd_c"], m, batch, rng)
    pos = np.linspace(0, m - 1, n)
    i0 = np.minimum(pos.astype(int), m - 2)
    f = pos - i0
    T = x[:, i0] * (1 - f) + x[:, i0 + 1] * f
    return np.round(T / model["lsb_c"]) * model["lsb_c"]


def drift_v4_oc(gens: dict, temp_model: dict, cfg: dict, rng, n_sim: int = drift_oc.N_OC, leg: str = "1") -> dict:
    """RC-R3-1 form: RUNNABLE iff P(PASS | true slope 0) >= 0.90 and P(PASS | |true slope| = 0.2/h) <= 0.05, worst over the noise
    models. The conditioned slope is linear in y and absorbs k*T exactly, so one simulation of noise + T gives both rates; the
    raw slope (reported) shows what the temperature term would have cost. gens: name -> gen(n, batch) of readout noise."""
    L = cfg["legs"][leg]
    n = int(L["window_min"] * 60 / cfg["readout_period_s"])
    t = np.linspace(0, L["window_min"] / 60, n)
    k_true, settle, by = temp_model.get("k", 0.42), cfg["settle"], {}
    for name, gen in gens.items():
        s_hat, raw_hat, r2 = [], [], []
        for _ in range(-(-n_sim // drift_oc.BATCH)):
            noise = gen(n, drift_oc.BATCH)
            T = _temperature_paths(temp_model, n, L["window_min"], drift_oc.BATCH, rng)
            tt = np.broadcast_to(t, noise.shape)
            tc, Tc, yc, Stt, STT, StT, Sty, STy = _moments(tt, noise, T)
            s, _ = _solve(Stt, STT, StT, Sty, STy)
            s_hat.append(s)
            raw_hat.append((Sty + k_true * (tc * Tc).sum(-1)) / Stt)
            r2.append(StT ** 2 / (Stt * np.maximum(STT, 1e-300)))
        s_hat, raw_hat = np.concatenate(s_hat)[:n_sim], np.concatenate(raw_hat)[:n_sim]
        with np.errstate(invalid="ignore"):
            by[name] = {"p_pass_true_0": float((np.abs(s_hat) <= settle).mean()),
                        "p_pass_true_0.2": max(float((np.abs(s_hat + 0.2) <= settle).mean()), float((np.abs(s_hat - 0.2) <= settle).mean())),
                        "raw_p_pass_true_0": float((np.abs(raw_hat) <= settle).mean()),
                        "stat_sd": float(np.nanstd(s_hat)), "median_t_vs_time_r2": float(np.median(np.concatenate(r2)))}
    p0 = min((v["p_pass_true_0"] for v in by.values()), default=0.0)
    p2 = max((v["p_pass_true_0.2"] for v in by.values()), default=1.0)
    return {"rule": "t_conditioned_slope", "window_min": L["window_min"], "n_sim_per_model": n_sim, "by_noise_model": by,
            "worst_p_pass_true_0": p0, "worst_p_pass_true_0.2": p2,
            "runnable": bool(by and p0 >= drift_oc.P_PASS_MIN and p2 <= drift_oc.P_FAIL_MAX),
            "temperature_model": {**temp_model, "k": k_true}}

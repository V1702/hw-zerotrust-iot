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


def _slope_draws(gen, temp_model: dict, cfg: dict, rng, n_sim: int, leg: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """n_sim draws of the conditioned slope (flat leg), the raw slope with k_true*T leaking in, and the T-vs-time r2. The conditioned slope
    is linear in y and absorbs k*T exactly, so one simulation of noise + T gives the flat and the +-0.2/h rates."""
    L = cfg["legs"][leg]
    n = int(L["window_min"] * 60 / cfg["readout_period_s"])
    t = np.linspace(0, L["window_min"] / 60, n)
    k_true = temp_model.get("k", 0.42)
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
    return np.concatenate(s_hat)[:n_sim], np.concatenate(raw_hat)[:n_sim], np.concatenate(r2)


def drift_v4_oc(gens: dict, temp_model: dict, cfg: dict, rng, n_sim: int = drift_oc.N_OC, leg: str = "1") -> dict:
    """RC-R3-1 form: RUNNABLE iff P(PASS | true slope 0) >= 0.90 and P(PASS | |true slope| = 0.2/h) <= 0.05, worst over the noise
    models. The slope gate alone: the full leg verdict is joint_leg_oc. gens: name -> gen(n, batch) of readout noise."""
    L = cfg["legs"][leg]
    settle, by = cfg["settle"], {}
    for name, gen in gens.items():
        s_hat, raw_hat, r2 = _slope_draws(gen, temp_model, cfg, rng, n_sim, leg)
        with np.errstate(invalid="ignore"):
            by[name] = {"p_pass_true_0": float((np.abs(s_hat) <= settle).mean()),
                        "p_pass_true_0.2": max(float((np.abs(s_hat + 0.2) <= settle).mean()), float((np.abs(s_hat - 0.2) <= settle).mean())),
                        "raw_p_pass_true_0": float((np.abs(raw_hat) <= settle).mean()),
                        "stat_sd": float(np.nanstd(s_hat)), "median_t_vs_time_r2": float(np.median(r2))}
    p0 = min((v["p_pass_true_0"] for v in by.values()), default=0.0)
    p2 = max((v["p_pass_true_0.2"] for v in by.values()), default=1.0)
    return {"rule": "t_conditioned_slope", "window_min": L["window_min"], "n_sim_per_model": n_sim, "by_noise_model": by,
            "worst_p_pass_true_0": p0, "worst_p_pass_true_0.2": p2,
            "runnable": bool(by and p0 >= drift_oc.P_PASS_MIN and p2 <= drift_oc.P_FAIL_MAX),
            "temperature_model": {**temp_model, "k": temp_model.get("k", 0.42)}}


# ---------------------------------------------------------------- D-14: the full leg verdict (smoke, delta spread, conditioned slope)
def scale_delta_stats(stats: np.ndarray, x: float) -> np.ndarray:
    """Window stats (sxx, sxy, syy, n) with the z series scaled by x: b0 -> b0_diff noise is x sqrt(2) in the OC (the delta scales with it,
    which leaves the spread test in units of its own noise)."""
    out = np.array(stats, float)
    out[:, 1] *= x
    out[:, 2] *= x * x
    return out


def judge_smoke(rec: dict, cfg: dict) -> dict:
    """The L-08 smoke (CM-off ring burst, before leg 1's power-off): live guard on, no bad ops, every kept b0 in the registered range, the
    full duration, enough readouts, the UNCAL cadence. A b0_range that is still PENDING refuses the verdict. rec: {live_guard, n_readouts,
    duration_s, cadence_s, b0: [min, max], bad_ops}."""
    S = cfg["smoke"]
    rng = S.get("b0_range")
    if not (isinstance(rng, list) and len(rng) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in rng)):
        return {"verdict": "FAIL", "reason": f"smoke b0_range is not registered ({str(rng)[:40]}): PENDING until the L-07 calibration centre exists", "fails": ["b0_range"]}
    fails = []
    if rec.get("live_guard") is not True:
        fails.append("the live guard was disabled")
    if not isinstance(rec.get("bad_ops"), int) or isinstance(rec.get("bad_ops"), bool) or rec["bad_ops"] != 0:
        fails.append(f"bad ops: {rec.get('bad_ops')}")
    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)

    b0 = rec.get("b0")
    if not (isinstance(b0, list) and len(b0) == 2 and all(num(v) for v in b0) and rng[0] <= b0[0] <= b0[1] <= rng[1]):
        fails.append(f"b0 {b0} outside {rng}")
    d = rec.get("duration_s")
    if not num(d) or d < S["duration_s"] - 2 * cfg["readout"]["burst_s"]:
        fails.append(f"ran {d} s of {S['duration_s']} s")
    nr = rec.get("n_readouts")
    if not isinstance(nr, int) or isinstance(nr, bool) or nr < S["min_readouts"]:
        fails.append(f"{nr} readouts, need {S['min_readouts']}")
    c = rec.get("cadence_s")
    if not num(c) or c <= 0 or c > S["max_cadence_s"]:
        fails.append(f"cadence {c} s, limit {S['max_cadence_s']} s")
    return {"verdict": "FAIL" if fails else "PASS", "fails": fails}


def joint_leg_oc(gens: dict, temp_model: dict, cfg: dict, rng, n_sim: int, stats: np.ndarray | None, leg: str = "1", nw_hour: int | None = None) -> dict:
    """The leg verdict as RC-R3-3 states it: SETTLES (conditioned slope) AND, on leg 1, STABLE (hourly-delta spread <= the bound; spread_only).
    P(leg PASS | flat) >= P_JOINT_MIN (0.95), P(leg PASS | +-0.2/h) <= 0.05, delta stable >= 0.95 when it should be and a 0.06 step caught >= 0.95,
    worst over the noise models. Delta windows (check D, CM-on) are drawn into hours independently of the slope noise, as in drift_joint.
    Coverage and the smoke are deterministic gates (judge_leg, judge_smoke) and not noise. SW-SYNTHETIC."""
    from vlsi.r3.host import drift_joint as J
    L = cfg["legs"][leg]
    has_delta = bool(L.get("delta"))
    if has_delta and stats is None:
        raise ValueError("leg has a delta component but no window stats were given")
    ok = np.ones(n_sim, bool)
    step = np.ones(n_sim, bool)
    if has_delta:
        nw = nw_hour or int(3600 / cfg["readout_period_s"])
        hours = int(L["duration_h"]) - 1
        ok, step = np.empty(n_sim, bool), np.empty(n_sim, bool)
        for i in range(n_sim):
            r = J.delta_from_stats(stats[rng.integers(0, len(stats), (hours, nw))].sum(1), nw)
            ok[i], step[i] = r["spread_ok"], r["step_fails"]
    settle, by = cfg["settle"], {}
    for name, gen in gens.items():
        s_hat = _slope_draws(gen, temp_model, cfg, rng, n_sim, leg)[0]
        with np.errstate(invalid="ignore"):
            flat = np.abs(s_hat) <= settle
            bad = np.maximum((np.abs(s_hat + 0.2) <= settle) & ok, (np.abs(s_hat - 0.2) <= settle) & ok)
        by[name] = {"p_leg_pass_flat": float((flat & ok).mean()), "p_leg_pass_slope_0.2": float(bad.mean()), "p_settle_flat": float(flat.mean()),
                    "p_stable": float(ok.mean()), "p_step_caught": float(step.mean()) if has_delta else None}
    pf = min((v["p_leg_pass_flat"] for v in by.values()), default=0.0)
    pb = max((v["p_leg_pass_slope_0.2"] for v in by.values()), default=1.0)
    delta_ok = (not has_delta) or (float(ok.mean()) >= J.P_STABLE_MIN and float(step.mean()) >= J.P_STEP_FAIL_MIN)
    return {"rule": "settles_and_stable" if has_delta else "settles", "delta_component": has_delta, "n_sim_per_model": n_sim, "by_noise_model": by,
            "worst_p_leg_pass_flat": pf, "worst_p_leg_pass_slope_0.2": pb,
            "runnable": bool(by and pf >= drift_oc.P_JOINT_MIN and pb <= drift_oc.P_FAIL_MAX and delta_ok)}

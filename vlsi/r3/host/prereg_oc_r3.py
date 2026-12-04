"""EXPLORATORY - not a gate. Operating characteristics for two DRAFT pre-registrations (zero board hours).

    python -m vlsi.r3.host.prereg_oc_r3 [--dry DIR]

Effect ladder (D2): primary mean-shift check unchanged at N_PAIRS pairs; secondary verdict check on the waster-on
    MINUTE: a minute reaches ALARM iff some readout has >= 4 rung-1 block hits among its 5 contiguous blocks (offline
    replay of calib_route_stage1.judge on the measured ops; sufficient for the on-die 4-of-16 ALARM). PASS iff the
    exact CP95 lower bound on the alarmed fraction is >= 0.95; NOT-EVALUABLE if |primary mean| < MDS 8.75.
Temp step (D3): span 4 degC; C1 k CI half-width <= 25 % of k; C2 = RC-R3-11 plateau hysteresis rule; C3 lag reported;
    C4 held-out half predicted within 2.0 counts.
Both: SW-SYNTHETIC effects planted on MEASURED-HW leg 1 readouts (6698a72d, b317d73 raw, manifest-checked).
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.stats import beta

from vlsi.r3.host import calib_route_stage1 as S
from vlsi.r3.host import calib_route_stage1d as G
from vlsi.r3.host import validate_stamps as V

TIER = "planted effects SW-SYNTHETIC on MEASURED-HW leg 1 readouts, offline, loaded dev host"
SEED = 20261103
# ---- H2 registered constants (D2, owner 2026-11-03): the unit is the waster-on MINUTE
N_ALARM = 4               # ALARM = 4 block hits in a 16-block window
N_PAIRS = 72              # all-alarm 72/72 gives a two-sided CP95 lower bound 0.95005 >= 0.95 (71/72 does not)
ON_MIN_LO = 0.95          # CP95 lower bound on the fraction of on-minutes reaching ALARM
MDS = 8.75                # |primary mean| below this: verdict check NOT-EVALUABLE (detector limit)
ANCHOR_MIN = 10           # centre = op mean of the last 10 min before the first pair (inside the hold-off)
D_GRID = (0.0, G.D_MIN, -8.75, -12.0, -164.0)
N_SIM_V = 300
# ---- H3 registered constants (DRAFT)
K_REL_HW = 0.25           # retired C2a only (reported, not a criterion)
K_ABS_HW = 0.10           # RC-R3-12: C1 k CI95 half-width <= 0.10 counts/degC (absolute; defined at k = 0)
K_NOISE_X = 2.0           # RC-R3-12 OC: B0 noise scaled so the half-width roughly doubles; C1 must then FAIL
BIAS_TOL = 2.0            # counts, held-out 10-min means
PLATEAU_MIN, TAU_TH_MIN = 30, 5.0
SCHEDULE = (0, +1, 0, -1, 0, +1, -1, 0)      # base warm base cool base warm cool base (draft section 3)
STEP_C = 2.0              # D3: TEMP_SPAN 4 degC = +-2.0 degC about base
KEEP_SLOPE = 0.05         # degC/min, plateau kept after |dT/dt| < this for 2 min
XADC_LSB = 503.975 / 4096
N_BOOT_T, N_SIM_T = 200, 200
N_BOOT_APPROACH = 2000
K_GRID = (0.42, 1.0, 2.24)
APPROACH_HW = 0.5         # counts: RC-R3-11 plateau hysteresis rule, CI95 half-width bar
LAG_FALLBACK_MIN = 2      # min: |lag| >= this, C2b uses T delayed by the lag (registered in the temp-step draft)
APPROACH_ALPHA = 0.01     # RC-R3-11: the contains-0 test uses the 99 % CI so the null passes >= 0.95 (a 95 % CI cannot)


# --------------------------------------------------------------------------- H2
def cp(x: int, n: int) -> tuple[float, float]:
    """Exact (Clopper-Pearson) two-sided 95 % interval."""
    lo = 0.0 if x == 0 else float(beta.ppf(0.025, x, n - x + 1))
    hi = 1.0 if x == n else float(beta.ppf(0.975, x + 1, n - x))
    return lo, hi


def minutes_needed(bar: float = ON_MIN_LO) -> int:
    """Zero-miss n at which the two-sided CP95 lower bound reaches bar (one-sided 97.5 %)."""
    return int(np.ceil(np.log(0.025) / np.log(bar)))


def minute_check(alarmed: list[bool], primary_mean: float, cp_lo=None) -> dict:
    """D2. NOT-EVALUABLE if the primary point estimate is inside the detector's MDS; else PASS iff the exact lower
    bound on the on-minute ALARM fraction is >= ON_MIN_LO. cp_lo exists only for the guard-off mutation test."""
    x, n = int(sum(alarmed)), len(alarmed)
    lo = (cp_lo or (lambda x_, n_: cp(x_, n_)[0]))(x, n)
    if abs(primary_mean) < MDS:
        v = "NOT-EVALUABLE"
    else:
        v = "PASS" if n >= N_PAIRS and lo >= ON_MIN_LO else "FAIL"
    return {"minutes": n, "alarmed": x, "cp95_lo": lo, "verdict": v}


def flat_blocks(blk) -> dict:
    """Every kept block of leg 1 in time order: block sums S and variances Vb, with per-readout block and op ranges."""
    nb = np.array([b[0].size for b in blk])
    return {"S": np.concatenate([b[0] for b in blk]), "Vb": np.concatenate([b[1] for b in blk]),
            "b_at": np.concatenate([[0], np.cumsum(nb)]),
            "op_sum": np.concatenate([[0], np.cumsum([b[2].sum() for b in blk])]),
            "op_n": np.concatenate([[0], np.cumsum([b[2].size for b in blk])])}


def readout_hits(F, k, i0: int, i1: int, c: float, d: float) -> np.ndarray:
    """Block hits per readout i0..i1-1 (calib_route_stage1.judge rung 1, ops offset by d, centre c)."""
    s = F["S"][F["b_at"][i0]:F["b_at"][i1]] + S.R.N_BLK * (d - c)
    h = s * s * k["var_off"] > k["thr"] ** 2 * F["Vb"][F["b_at"][i0]:F["b_at"][i1]]
    c = np.concatenate([[0], np.cumsum(h.astype(int))])
    return c[F["b_at"][i0 + 1:i1 + 1] - F["b_at"][i0]] - c[F["b_at"][i0:i1] - F["b_at"][i0]]   # 0 for a readout with no block


def minute_alarmed(F, k, i0: int, i1: int, c: float, d: float) -> bool:
    """A minute reaches ALARM iff some readout has >= 4 hits among its contiguous blocks: those blocks sit inside
    one 16-block window, so the on-die rule would ALARM (sufficient condition; readout-aligned blocks)."""
    return bool(np.any(readout_hits(F, k, i0, i1, c, d) >= N_ALARM))


def pairs_run(t, y, F, k, rng, d: float, n: int = N_PAIRS) -> dict:
    """n consecutive 2-min pairs from a random start after warm-up; random on/off order per pair; d added to the on
    minute's ops. Primary: per-pair on-minus-off readout-mean difference. Secondary: per on-minute ALARM."""
    t0 = rng.uniform(t[0] + S.WARM_H + ANCHOR_MIN / 60, t[-1] - n * G.PAIR_H)
    a0, a1 = np.searchsorted(t, [t0 - ANCHOR_MIN / 60, t0])
    c = (F["op_sum"][a1] - F["op_sum"][a0]) / (F["op_n"][a1] - F["op_n"][a0])
    diffs, alarmed, starts = [], [], t0 + np.arange(n) * G.PAIR_H
    for a in starts:
        i0, im, i1 = np.searchsorted(t, [a, a + G.PAIR_H / 2, a + G.PAIR_H])
        (on, off) = ((i0, im), (im, i1)) if rng.random() < 0.5 else ((im, i1), (i0, im))
        diffs.append(y[on[0]:on[1]].mean() + d - y[off[0]:off[1]].mean())
        alarmed.append(minute_alarmed(F, k, *on, c, d))
    return {"diffs": np.array(diffs), "alarmed": alarmed, "starts": starts}


def ladder_oc(t, y, F, k, T, n_sim: int = N_SIM_V, seed: int = SEED, n: int = N_PAIRS) -> dict:
    rng, res = np.random.default_rng(seed), {}
    for d in D_GRID:
        prim, sec, dts = [], [], []
        for _ in range(n_sim):
            r = pairs_run(t, y, F, k, rng, d, n)
            p = G.verdict(r["diffs"])
            prim.append(p)
            sec.append(minute_check(r["alarmed"], p["mean"]))
            m = lambda a, b: float(T[(t >= a) & (t < b)].mean())
            dts.append(np.mean([m(s + G.PAIR_H / 2, s + G.PAIR_H) - m(s, s + G.PAIR_H / 2) for s in r["starts"]]))
        res[f"d_{d:g}"] = {"primary_p_pass": float(np.mean([x["pass"] for x in prim])),
                           "primary_hw_median": float(np.median([x["hw"] for x in prim])),
                           **{f"verdict_p_{v}": float(np.mean([x["verdict"] == v for x in sec])) for v in ("PASS", "FAIL", "NOT-EVALUABLE")},
                           "median_minutes_alarmed": float(np.median([x["alarmed"] for x in sec])),
                           "null_dT_pairmean_abs_median_C": float(np.median(np.abs(dts)))}
    return res


def ladder_runnable(o: dict) -> bool:
    return (o[f"d_{G.D_MIN:g}"]["primary_p_pass"] >= 0.95 and o["d_0"]["primary_p_pass"] <= 0.05
            and o["d_-164"]["verdict_p_PASS"] >= 0.95 and o["d_0"]["verdict_p_PASS"] == 0 and o[f"d_{G.D_MIN:g}"]["verdict_p_NOT-EVALUABLE"] >= 0.95)


# --------------------------------------------------------------------------- H3
def schedule(k_up: float, k_dn: float, lag_min: float, resid: np.ndarray, rng, step_c: float = STEP_C, h_off: float = 0.0) -> dict:
    """Minute grid over the 8 plateaus. True die T: first-order lag TAU_TH_MIN to each set point. Logged T: sysmon
    (XADC 12-bit, 0.1 degC rounding) averaged per minute. B0 responds to the true T delayed by lag_min, with gain
    k_up on rising and k_dn on falling increments (k_up == k_dn: no hysteresis), plus leg 1 minute residuals
    (circular, random start)."""
    n = PLATEAU_MIN * len(SCHEDULE)
    m = np.arange(n, dtype=float)
    sp = np.repeat(np.array(SCHEDULE, float) * step_c, PLATEAU_MIN)
    Tt = np.empty(n)
    Tt[0] = 0.0
    for i in range(1, n):
        Tt[i] = Tt[i - 1] + (sp[i] - Tt[i - 1]) * (1 - np.exp(-1 / TAU_TH_MIN))
    Tlog = np.round(np.round((Tt + 36.0 + 273.15) / XADC_LSB) * XADC_LSB - 273.15, 1) - 36.0
    Td = np.interp(m - lag_min, m, Tt)
    dT = np.diff(Td, prepend=Td[0])
    yT = np.cumsum(np.where(dT > 0, k_up, k_dn) * dT)          # path-dependent: rising increments k_up, falling k_dn
    r = np.resize(np.roll(resid, -int(rng.integers(resid.size))), n)
    sgn = np.sign(np.diff(np.array(SCHEDULE, float), prepend=0.0))     # direction of each plateau's approach
    last = np.array([next((x for x in sgn[p::-1] if x), 0.0) for p in range(len(SCHEDULE))])
    y = yT + h_off * np.repeat(last, PLATEAU_MIN) + r                  # offset hysteresis: +h after rising, -h after falling
    slope = np.abs(np.gradient(Tlog))
    keep = np.zeros(n, bool)
    for p in range(len(SCHEDULE)):
        seg = slice(p * PLATEAU_MIN, (p + 1) * PLATEAU_MIN)
        s = slope[seg]
        ok = np.flatnonzero([np.all(s[max(i - 1, 0):i + 1] < KEEP_SLOPE) for i in range(PLATEAU_MIN)])
        if ok.size:
            keep[seg.start + ok[0]:seg.stop] = True
    return {"m": m, "T": Tlog, "Ttrue": Tt, "y": y, "keep": keep, "plateau": (m // PLATEAU_MIN).astype(int)}


def _fit(m, T, y):
    X = np.column_stack([np.ones_like(m), m / 60, T])
    return np.linalg.lstsq(X, y, rcond=None)[0]


def _step_k(s: dict, b: float) -> tuple[float, float]:
    """k from each step between adjacent plateaus (plateau means, kept minutes), corrected for the time slope b;
    split into steps with T rising and T falling."""
    pm = [(s["m"][s["keep"] & (s["plateau"] == p)].mean(), s["T"][s["keep"] & (s["plateau"] == p)].mean(),
           s["y"][s["keep"] & (s["plateau"] == p)].mean()) for p in range(len(SCHEDULE))]
    up, dn = [], []
    for (m0, T0, y0), (m1, T1, y1) in zip(pm, pm[1:]):
        if abs(T1 - T0) > 0.5:
            (up if T1 > T0 else dn).append((y1 - y0 - b * (m1 - m0) / 60) / (T1 - T0))
    return float(np.mean(up)), float(np.mean(dn))


def _lag(s: dict, max_lag: int = 10) -> int:
    T, y = s["T"] - s["T"].mean(), s["y"] - s["y"].mean()
    cc = [np.dot(T[:T.size - L], y[L:]) if L >= 0 else np.dot(T[-L:], y[:L]) for L in range(-max_lag, max_lag + 1)]
    return int(np.argmax(cc) - max_lag)


def plateau_pass(ci99, ci95) -> bool:
    """RC-R3-11 C2: the 99 % CI of (from below - from above) contains 0 and the 95 % half-width is <= APPROACH_HW."""
    return bool(ci99[0] <= 0 <= ci99[1] and (ci95[1] - ci95[0]) / 2 <= APPROACH_HW)


def _delayed(s: dict, lag: int) -> np.ndarray:
    """T(m - lag): lag > 0 means B0 lags T (the cross-correlation peak is at +lag), so T is shifted later to meet it."""
    return np.interp(s["m"] - lag, s["m"], s["T"])


def temp_step_check(s: dict, rng, n_boot: int = N_BOOT_T) -> dict:
    kp = s["keep"]
    m, T, y = s["m"][kp], s["T"][kp], s["y"][kp]
    c, b, k = _fit(m, T, y)
    ku, kd = _step_k(s, b)
    fit = c + b * m / 60 + k * T
    e = y - fit
    blocks = np.array_split(np.arange(m.size), max(m.size // 10, 2))        # 10-min moving blocks of residual minutes
    kb, db = [], []
    for _ in range(n_boot):
        es = np.concatenate([e[blocks[i]] for i in rng.integers(len(blocks), size=len(blocks))])[:m.size]
        ys = fit + np.resize(es, m.size)
        kb.append(_fit(m, T, ys)[2])
        sb = dict(s, y=s["y"].copy())
        sb["y"][kp] = ys
        u, d_ = _step_k(sb, b)
        db.append(u - d_)
    k_hw = float(np.diff(np.percentile(kb, [2.5, 97.5]))[0] / 2)
    d_ci = np.percentile(db, [2.5, 97.5]) - np.mean(db) + (ku - kd)
    d_hw = float((d_ci[1] - d_ci[0]) / 2)
    half = s["plateau"] < len(SCHEDULE) // 2
    c1, b1, k1 = _fit(s["m"][kp & half], s["T"][kp & half], s["y"][kp & half])
    two = kp & ~half
    pred, obs = c1 + b1 * s["m"][two] / 60 + k1 * s["T"][two], s["y"][two]
    seg = np.array_split(np.arange(pred.size), max(pred.size // 10, 1))
    err = float(max(abs(obs[g].mean() - pred[g].mean()) for g in seg))
    base = [p for p in range(1, len(SCHEDULE)) if SCHEDULE[p] == 0]
    frm = {p: np.sign(SCHEDULE[p - 1]) for p in base}                  # +1: approached from above (warm), -1: from below
    def approach(res_y):
        rr = np.zeros_like(s["y"])
        rr[kp] = res_y
        mean = lambda sg: np.mean([rr[kp & (s["plateau"] == p)].mean() for p in base if frm[p] == sg])
        return float(mean(-1) - mean(+1))
    lag = _lag(s)
    ea = e
    if abs(lag) >= LAG_FALLBACK_MIN:                                    # registered fallback: C2b on T delayed by the lag
        Tl = _delayed(s, lag)[kp]
        ea = y - (lambda q: q[0] + q[1] * m / 60 + q[2] * Tl)(_fit(m, Tl, y))
    ap = approach(ea)
    apb = [approach(np.resize(np.concatenate([ea[blocks[i]] for i in rng.integers(len(blocks), size=len(blocks))]), m.size))
           for _ in range(N_BOOT_APPROACH)]                             # enough draws for the 0.5 / 99.5 percentiles
    ap_ci = np.percentile(apb, [2.5, 97.5]) - np.mean(apb) + ap
    ap_wide = np.percentile(apb, [50 * APPROACH_ALPHA, 100 - 50 * APPROACH_ALPHA]) - np.mean(apb) + ap
    return {"approach_offset": ap, "approach_ci": [float(ap_ci[0]), float(ap_ci[1])],
            "approach_ci99": [float(ap_wide[0]), float(ap_wide[1])],
            "approach_pass": plateau_pass(ap_wide, ap_ci),
            "k": float(k), "k_hw": k_hw, "k_pass": k_hw <= K_ABS_HW,
            "k_up": ku, "k_dn": kd, "hyst_ci": [float(d_ci[0]), float(d_ci[1])],
            "hyst_pass": bool(d_ci[0] <= 0 <= d_ci[1] and d_hw <= K_REL_HW * abs(k)),
            "lag_min": lag, "heldout_max_err": err, "heldout_pass": err <= BIAS_TOL}


def temp_oc(resid: np.ndarray, n_sim: int = N_SIM_T, seed: int = SEED, step_c: float = STEP_C) -> dict:
    rng, res = np.random.default_rng(seed), {}
    cases = {f"k_{k:g}": (k, k, 0.0) for k in K_GRID}
    cases = {n: c + (0.0,) for n, c in cases.items()}
    cases |= {"k_2.24_lag_3": (2.24, 2.24, 3.0, 0.0), "ratchet_2.24_vs_1.12": (2.24, 1.12, 0.0, 0.0),
              "offset_hyst_2.24_h_1": (2.24, 2.24, 0.0, 1.0), "k_0": (0.0, 0.0, 0.0, 0.0)}
    cases["k_0.42_noise_x2"] = (0.42, 0.42, 0.0, 0.0)
    for name, (ku, kd, lag, h) in cases.items():
        rs = resid * K_NOISE_X if name.endswith("noise_x2") else resid
        v = [temp_step_check(schedule(ku, kd, lag, rs, rng, step_c, h), rng) for _ in range(n_sim)]
        res[name] = {"p_k_pass": float(np.mean([x["k_pass"] for x in v])), "p_hyst_pass": float(np.mean([x["hyst_pass"] for x in v])),
                     "p_heldout_pass": float(np.mean([x["heldout_pass"] for x in v])),
                     "p_approach_pass": float(np.mean([x["approach_pass"] for x in v])),
                     "p_lag_within_1": float(np.mean([abs(x["lag_min"] - lag) <= 1 for x in v])),
                     "median_k_hw": float(np.median([x["k_hw"] for x in v])), "median_k": float(np.median([x["k"] for x in v]))}
    return res


def k_runnable(oc: dict) -> bool:
    """RC-R3-12 OC bar: C1 passes >= 0.95 at k = 0 and at Phase A's k = 0.42, and <= 0.05 when the noise is doubled.
    k = 1 and 2.24 (leg 1, confounded with time) are reported without a bar: their pass rates are lower (~0.93)."""
    return bool(all(oc[n]["p_k_pass"] >= 0.95 for n in ("k_0", "k_0.42"))
                and oc["k_0.42_noise_x2"]["p_k_pass"] <= 0.05)


def leg1_minute_resid(t, y) -> np.ndarray:
    """Leg 1 1-min means after warm-up with one quadratic removed: the wander stays in, the settling trend goes."""
    mm = np.floor(t * 60).astype(int)
    keep = t >= S.WARM_H + 0.5
    u = np.unique(mm[keep])
    r = np.array([y[keep & (mm == i)].mean() for i in u])
    x = u / 60
    return r - np.polyval(np.polyfit(x, r, 2), x)


def _self_check() -> None:
    assert minutes_needed() == 72 == N_PAIRS and cp(72, 72)[0] >= ON_MIN_LO > cp(71, 72)[0]
    assert minute_check([True] * 72, -164.0)["verdict"] == "PASS"
    assert minute_check([True] * 71 + [False], -164.0)["verdict"] == "FAIL"
    assert minute_check([True] * 71, -164.0)["verdict"] == "FAIL"                 # fewer than N_PAIRS minutes
    assert minute_check([False] * 72, -3.0)["verdict"] == "NOT-EVALUABLE"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", metavar="DIR")
    a = ap.parse_args(argv)
    _self_check()
    head = V._git("rev-parse", "HEAD")
    if not a.dry and V._git("status", "--porcelain", "--", "vlsi/r3/host/"):
        raise SystemExit("uncommitted analysis code: commit it first")
    g, k = S.leg1(), S.det_consts()
    t, y = g["t"], g["y"]
    F = flat_blocks(S.blocks_of(g["by_window"], k))
    raw = [json.loads(r) for r in (V.REPO / S.X.RAW).read_text(encoding="utf-8").splitlines()]
    env = {r["t_s"] / 3600: r["env"]["temp_c"] for r in raw if r.get("kind") == "readout"}
    T = np.array([env[x] for x in t], float)
    res = {"check": "r3_prereg_oc", "label": "EXPLORATORY - not a gate; operating characteristics of DRAFT pre-regs",
           "tier": TIER, "git_sha": head, "batch_nonce": secrets.token_hex(8), "leg1_raw_sha256": g["sha256"]}
    o = ladder_oc(t, y, F, k, T)
    res["effect_ladder_oc"] = {"rule": {"primary": f"unchanged: PASS iff CI95 upper <= {G.D_MIN / 2:g} and half-width <= {G.HW_MAX:g}",
                                        "verdict": f"minute unit (D2): PASS iff CP95 lower of on-minutes reaching ALARM >= {ON_MIN_LO} "
                                                   f"over {N_PAIRS} on-minutes; NOT-EVALUABLE if |primary mean| < {MDS}; a minute reaches "
                                                   f"ALARM iff a readout has >= {N_ALARM} hits among its contiguous blocks"},
                               "n_pairs": N_PAIRS, "oc": o, "runnable": ladder_runnable(o), "n_sim": N_SIM_V, "seed": SEED,
                               "verdict_tier": "MEASURED-HW raw, offline rule replay; the on-die verdict path is untested until check E",
                               "off_side": "removed (D2): the false-ALARM <= 1 % criterion moves to the R3 24 h benign gate",
                               "limit": "leg 1 had no waster (no heating modelled); blocks are readout-aligned, not die-aligned"}
    resid = leg1_minute_resid(t, y)
    res["h3_temp_step_oc"] = {"rule": f"C1 (RC-R3-12) k CI95 half-width <= {K_ABS_HW} counts/degC; C2 (RC-R3-11) base approached from below minus from above: CI99 contains 0 "
                                      f"and CI95 half-width <= {APPROACH_HW} counts, on T delayed by the lag if |lag| >= {LAG_FALLBACK_MIN} min; "
                                      f"retired C2a (k_up vs k_dn) reported only; C3 lag reported; C4 held-out 10-min means within {BIAS_TOL} counts",
                              "oc": (oc3 := temp_oc(resid)), "c1_runnable": k_runnable(oc3),
                              "resid_minutes": int(resid.size), "resid_sd": float(resid.std()),
                              "n_sim": N_SIM_T, "n_boot": N_BOOT_T, "step_C": STEP_C, "span_C": 2 * STEP_C, "tau_thermal_min": TAU_TH_MIN,
                              "limit": f"leg 1 has {resid.size} residual minutes, fewer than the 240-min schedule: used circularly"}
    out_dir = Path(a.dry) if a.dry else V.REPO / "results" / "r3"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{head[:7]}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_prereg_oc.json"
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, indent=1, default=float, allow_nan=False) + "\n")
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

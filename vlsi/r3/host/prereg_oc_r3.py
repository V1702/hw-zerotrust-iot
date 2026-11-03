"""EXPLORATORY - not a gate. Operating characteristics for two DRAFT pre-registrations (zero board hours).

    python -m vlsi.r3.host.prereg_oc_r3 [--dry DIR]

H2  docs/prereg_r3_effect_ladder_DRAFT.md section 3b, secondary check on DETECTOR VERDICTS during the same 30 pairs.
    The 6698a72d ring keeps 64 ops per readout (~61 kept = 5 complete 11-op blocks); one ALARM window is 16 blocks
    (176 ops), so no readout holds a window. Each kept block is judged offline by the detector rule
    (calib_route_stage1.judge, threshold ~9.13 counts at 11 ops) against the hold-off anchor; the window ALARM
    (>= 4 of 16 hits) and margin (1-3 of 16) probabilities are the binomial image of the block hit rate, a
    MODEL step that assumes independent blocks inside a 2 ms window. Exact 95 % CI: Clopper-Pearson on the pooled
    blocks, mapped through the monotone binomial tail.
H3  docs/prereg_r3_temp_step_DRAFT.md section 4b: k CI half-width <= 25 % of k; no hysteresis; lag recovered;
    held-out half predicted within 2.0 counts.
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
from scipy.stats import beta, binom

from vlsi.r3.host import calib_route_stage1 as S
from vlsi.r3.host import calib_route_stage1d as G
from vlsi.r3.host import validate_stamps as V

TIER = "planted effects SW-SYNTHETIC on MEASURED-HW leg 1 readouts, offline, loaded dev host"
SEED = 20261103
# ---- H2 registered constants (DRAFT)
WIN, N_ALARM = 16, 4
ON_ALARM_LO = 0.95        # waster-on: window ALARM probability, lower 95 % bound >= this
OFF_ALARM_HI = 0.01       # waster-off: false window ALARM probability, upper 95 % bound <= this
ANCHOR_MIN = 10           # centre = mean of the last 10 min before the first pair (inside the hold-off)
D_GRID = (0.0, G.D_MIN, -8.75, -12.0, -164.0)
N_SIM_V = 300
# ---- H3 registered constants (DRAFT)
K_REL_HW = 0.25           # k CI half-width <= 25 % of k
BIAS_TOL = 2.0            # counts, held-out 10-min means
PLATEAU_MIN, TAU_TH_MIN = 30, 5.0
SCHEDULE = (0, +1, 0, -1, 0, +1, -1, 0)      # base warm base cool base warm cool base (draft section 3)
STEP_C = 1.5              # +-1.5 degC about base: the draft's >= 3 degC coolest-to-warmest
KEEP_SLOPE = 0.05         # degC/min, plateau kept after |dT/dt| < this for 2 min
XADC_LSB = 503.975 / 4096
N_BOOT_T, N_SIM_T = 200, 200
K_GRID = (0.42, 1.0, 2.24)
APPROACH_HW = 0.5         # counts: PROPOSED replacement hysteresis check, CI half-width bar


# --------------------------------------------------------------------------- H2
def cp(x: int, n: int) -> tuple[float, float]:
    """Exact (Clopper-Pearson) two-sided 95 % interval."""
    lo = 0.0 if x == 0 else float(beta.ppf(0.025, x, n - x + 1))
    hi = 1.0 if x == n else float(beta.ppf(0.975, x + 1, n - x))
    return lo, hi


def p_alarm(p: float) -> float:
    return float(binom.sf(N_ALARM - 1, WIN, p))


def p_margin(p: float) -> float:
    return float(binom.cdf(N_ALARM - 1, WIN, p) - binom.pmf(0, WIN, p))


def window_view(x: int, n: int) -> dict:
    lo, hi = cp(x, n)
    return {"blocks": n, "hits": x, "block_hit_cp95": [lo, hi], "alarm_cp95": [p_alarm(lo), p_alarm(hi)],
            "margin_cp95_hi": max(p_margin(q) for q in np.linspace(lo, hi, 64))}


def verdict_check(on: tuple[int, int], off: tuple[int, int]) -> dict:
    a, b = window_view(*on), window_view(*off)
    return {"on": a, "off": b, "on_pass": a["alarm_cp95"][0] >= ON_ALARM_LO, "off_pass": b["alarm_cp95"][1] <= OFF_ALARM_HI}


def minutes_needed(bar: float, upper: bool) -> int:
    """Zero-failure exact n for a bound at bar when the MINUTE (not the block) is the unit."""
    return int(np.ceil(np.log(0.025) / np.log(1 - bar if upper else bar)))


def flat_blocks(blk) -> dict:
    """Every kept block of leg 1 in time order: block sums S and variances Vb, with per-readout block and op ranges."""
    nb = np.array([b[0].size for b in blk])
    return {"S": np.concatenate([b[0] for b in blk]), "Vb": np.concatenate([b[1] for b in blk]),
            "b_at": np.concatenate([[0], np.cumsum(nb)]),
            "op_sum": np.concatenate([[0], np.cumsum([b[2].sum() for b in blk])]),
            "op_n": np.concatenate([[0], np.cumsum([b[2].size for b in blk])])}


def hits_in(F, k, i0: int, i1: int, c: float, d: float) -> tuple[int, int]:
    """Blocks of readouts i0..i1-1 judged as calib_route_stage1.judge (rung 1), ops offset by d, centre c."""
    s = F["S"][F["b_at"][i0]:F["b_at"][i1]] + S.R.N_BLK * (d - c)
    h = s * s * k["var_off"] > k["thr"] ** 2 * F["Vb"][F["b_at"][i0]:F["b_at"][i1]]
    return int(h.sum()), int(h.size)


def pair_hits(t, F, k, rng, d: float, n: int = G.N_PAIRS):
    """n consecutive pairs from a random start after warm-up; centre = op mean of the ANCHOR_MIN before the first
    pair; random on/off order per pair; d added to the on minute's ops. Pooled (hits, blocks) on and off."""
    t0 = rng.uniform(t[0] + S.WARM_H + ANCHOR_MIN / 60, t[-1] - n * G.PAIR_H)
    a0, a1 = np.searchsorted(t, [t0 - ANCHOR_MIN / 60, t0])
    c = (F["op_sum"][a1] - F["op_sum"][a0]) / (F["op_n"][a1] - F["op_n"][a0])
    on, off = [0, 0], [0, 0]
    starts = t0 + np.arange(n) * G.PAIR_H
    for a in starts:
        i0, im, i1 = np.searchsorted(t, [a, a + G.PAIR_H / 2, a + G.PAIR_H])
        (r_on, r_off) = ((i0, im), (im, i1)) if rng.random() < 0.5 else ((im, i1), (i0, im))
        for acc, r, dd in ((on, r_on, d), (off, r_off, 0.0)):
            x, m = hits_in(F, k, *r, c, dd)
            acc[0], acc[1] = acc[0] + x, acc[1] + m
    return tuple(on), tuple(off), starts


def verdict_oc(t, F, k, T, n_sim: int = N_SIM_V, seed: int = SEED) -> dict:
    rng, res = np.random.default_rng(seed), {}
    for d in D_GRID:
        v, dts = [], []
        for _ in range(n_sim):
            on, off, starts = pair_hits(t, F, k, rng, d)
            v.append(verdict_check(on, off))
            m = lambda a, b: float(T[(t >= a) & (t < b)].mean())
            dts.append(np.mean([m(s + G.PAIR_H / 2, s + G.PAIR_H) - m(s, s + G.PAIR_H / 2) for s in starts]))
        res[f"d_{d:g}"] = {"p_on_pass": float(np.mean([x["on_pass"] for x in v])),
                           "p_off_pass": float(np.mean([x["off_pass"] for x in v])),
                           "median_on_alarm_lo": float(np.median([x["on"]["alarm_cp95"][0] for x in v])),
                           "median_off_alarm_hi": float(np.median([x["off"]["alarm_cp95"][1] for x in v])),
                           "median_off_margin_hi": float(np.median([x["off"]["margin_cp95_hi"] for x in v])),
                           "median_blocks_per_minute": float(np.median([x["on"]["blocks"] for x in v]) / G.N_PAIRS),
                           "null_second_minus_first_minute_dT_abs_median_C": float(np.median(np.abs(dts)))}
    return res


def verdict_runnable(o: dict) -> bool:
    return o["d_-164"]["p_on_pass"] >= 0.95 and o["d_0"]["p_on_pass"] <= 0.05 and o["d_0"]["p_off_pass"] >= 0.95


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
    ap = approach(e)
    apb = [approach(np.resize(np.concatenate([e[blocks[i]] for i in rng.integers(len(blocks), size=len(blocks))]), m.size))
           for _ in range(n_boot)]
    ap_ci = np.percentile(apb, [2.5, 97.5]) - np.mean(apb) + ap
    return {"approach_offset": ap, "approach_ci": [float(ap_ci[0]), float(ap_ci[1])],
            "approach_pass": bool(ap_ci[0] <= 0 <= ap_ci[1] and (ap_ci[1] - ap_ci[0]) / 2 <= APPROACH_HW),
            "k": float(k), "k_hw": k_hw, "k_pass": k_hw <= K_REL_HW * abs(k),
            "k_up": ku, "k_dn": kd, "hyst_ci": [float(d_ci[0]), float(d_ci[1])],
            "hyst_pass": bool(d_ci[0] <= 0 <= d_ci[1] and d_hw <= K_REL_HW * abs(k)),
            "lag_min": _lag(s), "heldout_max_err": err, "heldout_pass": err <= BIAS_TOL}


def temp_oc(resid: np.ndarray, n_sim: int = N_SIM_T, seed: int = SEED, step_c: float = STEP_C) -> dict:
    rng, res = np.random.default_rng(seed), {}
    cases = {f"k_{k:g}": (k, k, 0.0) for k in K_GRID}
    cases = {n: c + (0.0,) for n, c in cases.items()}
    cases |= {"k_2.24_lag_3": (2.24, 2.24, 3.0, 0.0), "ratchet_2.24_vs_1.12": (2.24, 1.12, 0.0, 0.0),
              "offset_hyst_2.24_h_1": (2.24, 2.24, 0.0, 1.0), "k_0": (0.0, 0.0, 0.0, 0.0)}
    for name, (ku, kd, lag, h) in cases.items():
        v = [temp_step_check(schedule(ku, kd, lag, resid, rng, step_c, h), rng) for _ in range(n_sim)]
        res[name] = {"p_k_pass": float(np.mean([x["k_pass"] for x in v])), "p_hyst_pass": float(np.mean([x["hyst_pass"] for x in v])),
                     "p_heldout_pass": float(np.mean([x["heldout_pass"] for x in v])),
                     "p_approach_pass": float(np.mean([x["approach_pass"] for x in v])),
                     "p_lag_within_1": float(np.mean([abs(x["lag_min"] - lag) <= 1 for x in v])),
                     "median_k_hw": float(np.median([x["k_hw"] for x in v])), "median_k": float(np.median([x["k"] for x in v]))}
    return res


def leg1_minute_resid(t, y) -> np.ndarray:
    """Leg 1 1-min means after warm-up with one quadratic removed: the wander stays in, the settling trend goes."""
    mm = np.floor(t * 60).astype(int)
    keep = t >= S.WARM_H + 0.5
    u = np.unique(mm[keep])
    r = np.array([y[keep & (mm == i)].mean() for i in u])
    x = u / 60
    return r - np.polyval(np.polyfit(x, r, 2), x)


def _self_check() -> None:
    assert cp(0, 72)[0] == 0 and cp(72, 72)[0] >= 0.95 > cp(71, 71)[0]        # 72 zero-failure minutes for 0.95
    assert minutes_needed(ON_ALARM_LO, False) == 72 and minutes_needed(OFF_ALARM_HI, True) == 368
    assert p_alarm(0.0) == 0 and p_alarm(1.0) == 1 and p_alarm(0.2) < p_alarm(0.3)
    good = verdict_check((600, 600), (0, 600))
    assert good["on_pass"] and good["off_pass"]
    assert not verdict_check((60, 600), (0, 600))["on_pass"]                   # 10 % block hits: ALARM ~ 0.07
    assert not verdict_check((600, 600), (90, 600))["off_pass"]                # 15 % false block hits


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
    o = verdict_oc(t, F, k, T)
    res["h2_verdict_oc"] = {"rule": f"on: window ALARM CP95 lower >= {ON_ALARM_LO}; off: false window ALARM CP95 upper <= {OFF_ALARM_HI}; "
                                    "block unit, binomial 4-of-16 image (MODEL: independent blocks inside a window)",
                            "oc": o, "runnable": verdict_runnable(o), "n_sim": N_SIM_V, "seed": SEED,
                            "minute_unit_zero_failure_n": {"on": minutes_needed(ON_ALARM_LO, False), "off": minutes_needed(OFF_ALARM_HI, True)},
                            "limit": "no 16-block window exists in one readout; leg 1 had no waster (no heating modelled); "
                                     "a minute-unit bound needs the n above, not 30"}
    resid = leg1_minute_resid(t, y)
    res["h3_temp_step_oc"] = {"rule": f"k CI95 half-width <= {K_REL_HW} k; owner hysteresis: CI95 of k_up-k_dn contains 0 and half-width <= "
                                      f"{K_REL_HW} k; PROPOSED hysteresis: base approached from below minus from above, CI95 contains 0 "
                                      f"and half-width <= {APPROACH_HW}; lag recovered within 1 min; held-out 10-min means within {BIAS_TOL} counts",
                              "oc": temp_oc(resid),
                              "oc_step_2C": temp_oc(resid, step_c=2.0),
                              "resid_minutes": int(resid.size), "resid_sd": float(resid.std()),
                              "n_sim": N_SIM_T, "n_boot": N_BOOT_T, "step_C": STEP_C, "tau_thermal_min": TAU_TH_MIN,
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

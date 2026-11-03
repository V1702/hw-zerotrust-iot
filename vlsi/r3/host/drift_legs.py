"""R3 drift legs, A-R3-7 (config/r3_drift_legs_v3.json, docs/prereg_A-R3-7_drift_v3.md, registered before any leg data).

    python -m vlsi.r3.host.drift_legs mutations        # no board: every planted case through the real analysis
    python -m vlsi.r3.host.drift_legs power_off LEG    # no lock: polls until the board's USB comes back
    python -m vlsi.r3.host.drift_legs power_off_reported LEG1_RESULT PULLED_UTC   # leg 2 after a host shutdown: off
                                                       # from the later of the reported pull and leg 1's last contact
    python -m vlsi.r3.host.drift_legs spread_query     # no board: why the delta-step controls FAIL
    python -m vlsi.r3.host.drift_legs smoke            # board, lock: CM-off ring burst, before leg 1's power-off (RC-R3-6)
    python -m vlsi.r3.host.drift_legs leg LEG [LEG1_RESULT]    # board; needs the lock (run_locked.sh)
    python -m vlsi.r3.host.drift_legs resume RAW       # board; a crashed leg, no reprogram
    python -m vlsi.r3.host.drift_legs analyze RAW      # re-derive a leg's result from its raw record
    python -m vlsi.r3.host.drift_legs close_verify     # phase close: re-run every manifest raw at this HEAD (RC-R3-5)

Never calibrated: leg 1 QUARANTINED (CM on), leg 2 UNCAL (CM off); output closed throughout. Tier: legs
MEASURED-HW, loaded dev host; mutations SW-SYNTHETIC.
"""
from __future__ import annotations

import functools
import hashlib
import json
import multiprocessing as mp
import os
import subprocess
import sys
import time
from pathlib import Path

from collections import Counter

import numpy as np

from vlsi.r3.host import check_d_t_drift as A
from vlsi.r3.host import cm_check_c, cm_model
from vlsi.r3.host import drift_char as C
from vlsi.r3.host import drift_oc as O
from vlsi.r3.host import validate_stamps as V

D = C.D
REPO, RESULTS, REPORTS = D.REPO, D.RESULTS, D.REPORTS
CFG_PATH = REPO / "config" / "r3_drift_legs_v3.json"
SEED = 4242
HOUR = 3600.0
NOISE_FROM_H = 1.0                  # the first hour's transient is not noise
REFIT_BLOCKS = (1, 16, 64, 256, 1024, 4096)     # plus half the window: slow noise is what moves a slope
RESUME_TOL_S = 10.0                 # a reprogram + enrolment takes far longer than this
OP_SD_ON, OP_SD_OFF = 5.7, 2.0      # op SDs, cm_model capture (9594f021); synthetic only
CKPT_DIR = REPORTS / "r3_drift_raw" / "ckpt"     # gitignored: not evidence, the stamped result is
HOST_RAM_MIN = 4 * 2 ** 30          # RC-R3-8 host pre-flight, bytes free
HEAVY_TOOLS = ("vivado", "vivado_lab", "xsim", "xelab", "xvlog", "xvhdl", "vitis", "vitis_hls", "verilator", "yosys", "iverilog", "vvp")
GUARD_STEP_S = 0.002                # live_guard_control: simulated time per readout, so every run reads the same count
FLAT_RUNS = 500                     # flat-leg controls: runs per case
SYN_G = 6                           # synthetic op gap, clks
SLOW_SD = 0.4                       # counts, with a 30 min correlation time: wander that only the re-check can catch


@functools.lru_cache(maxsize=1)
def em_model() -> tuple[dict, dict]:
    """(E[m|T], P(T)) from the exact schedule enumeration."""
    m = cm_model.em_table()
    return {k: float(v) for k, v in m["e_m_given_t"].items()}, m["p_t"]


# --------------------------------------------------------------------------- record <-> ring window
def compact(w: dict) -> dict:
    """One ring window at about 800 bytes: 4 h is ~36,000 of them, so cycle stamps go as differences."""
    return {"seq0": w["seq0"], "cyc0": w["cyc"][0], "dcyc": np.diff(w["cyc"]).tolist(), "b0": w["b0"], "t_last": w["t_last"],
            "bad": [i for i, ok in enumerate(w["ok"]) if not ok], "both": w["both"], "margin_q": w["margin_q"]}


def expand(c: dict) -> dict:
    bad = set(c["bad"])
    return {"cyc": np.concatenate([[c["cyc0"]], c["cyc0"] + np.cumsum(c["dcyc"])]).tolist(), "b0": c["b0"], "t_last": c["t_last"],
            "ok": [i not in bad for i in range(len(c["b0"]))]}


# --------------------------------------------------------------------------- analysis (pure)
def series(recs: list[dict], cm: bool, drop: int) -> dict:
    res = D.ops_of([expand(r["w"]) for r in recs], cm, drop)
    t = np.array([r["t_s"] for r in recs], float) / HOUR
    keep = np.array([len(k) > 0 for k in res["by_window"]])
    y = np.array([np.mean([o["b0"] for o in k]) if k else np.nan for k in res["by_window"]])
    return {"t_h": t[keep], "y": y[keep], "by_window": [k for k in res["by_window"] if k], "guards": {k: res[k] for k in ("g", "bad", "t_bad", "anchor_match", "bad_frac", "t_ok_frac")}}


def rule_span_h(rule: str, window_min: int) -> float:
    return (2 * window_min if rule == "level" else window_min) / 60


def rule_stat(t: np.ndarray, y: np.ndarray, rule: str, window_min: int, leg_h: float) -> float:
    """The registered statistic: counts/h over the final window, or the difference of the last two windows."""
    w = window_min / 60
    if rule == "level":
        return float(y[t >= leg_h - w].mean() - y[(t >= leg_h - 2 * w) & (t < leg_h - w)].mean())
    m = t >= leg_h - w
    return float(np.polyfit(t[m], y[m], 1)[0])


def noise_segments(t: np.ndarray, y: np.ndarray, rule: str, window_min: int, leg_h: float) -> list[np.ndarray]:
    """In-leg noise: the rule's span with only its own line removed, so a real final trend is not counted as noise;
    before it, from hour 1 on, ONE quadratic for the transient, so hour-scale wander stays in. Slower noise than
    these spans can show remains unobserved."""
    start = leg_h - rule_span_h(rule, window_min)
    m = t >= start
    segs = [y[m] - np.polyval(np.polyfit(t[m], y[m], 1), t[m])]
    pre = y[(t >= NOISE_FROM_H) & (t < start)]
    return ([C.detrend(pre)] if len(pre) >= 16 else []) + segs


def delta_table(by_window: list[list[dict]], t: np.ndarray, em: dict, leg_h: float, rule: str) -> dict:
    """Per hour from hour 2 (1..2 h since programming): delta from ops within their own ring window, so the
    window-mean noise does not enter. Stable iff max - min <= the bound, and under ci_and_spread every hour's CI
    holds the pooled delta too."""
    hours = []
    s_all = np.zeros(2)
    n_all = 0
    rss_all = 0.0
    for a in np.arange(1.0, leg_h, 1.0):
        sxx = sxy = syy = 0.0
        n = wins = 0
        for k, tt in zip(by_window, t):
            if not a <= tt < a + 1 or len(k) < 3:
                continue
            x = np.array([em[str(o["t"])] for o in k], float)
            z = np.array([o["b0"] for o in k], float)
            x -= x.mean()
            z -= z.mean()
            sxx += x @ x
            sxy += x @ z
            syy += z @ z
            n += len(k)
            wins += 1
        if not sxx:
            hours.append({"hour": int(a) + 1, "delta": None, "hw": None, "n_ops": n})
            continue
        b = sxy / sxx
        rss = syy - b * sxy
        hours.append({"hour": int(a) + 1, "delta": float(b), "hw": float(1.96 * np.sqrt(rss / (n - wins - 1) / sxx)), "n_ops": n})
        s_all += (sxx, sxy)
        rss_all += syy
        n_all += n - wins
    good = [h for h in hours if h["delta"] is not None]
    if len(good) != len(hours) or not good:
        return {"hours": hours, "stable": False, "why": "an hour has no delta"}
    b = s_all[1] / s_all[0]
    hw = float(1.96 * np.sqrt((rss_all - b * s_all[1]) / (n_all - 1) / s_all[0]))
    ds = [h["delta"] for h in good]
    overlap = all(abs(h["delta"] - b) <= h["hw"] for h in good)
    spread = float(max(ds) - min(ds))
    return {"hours": hours, "pooled": float(b), "pooled_hw": hw, "spread": spread, "bound": C.DELTA_SPREAD_MAX, "all_overlap_pooled": bool(overlap),
            "rule": rule, "stable": bool(spread <= C.DELTA_SPREAD_MAX and (overlap or rule == "spread_only")), "unit": "counts per unit E[m|T]"}


def hour_table(recs: list[dict], s: dict, period_s: float) -> list[dict]:
    """Per hour: slope with an AR(1)-corrected half-width, temperature, VCCINT, coverage. Reported."""
    t, y = s["t_h"], s["y"]
    out = []
    ts = np.array([r["t_s"] for r in recs]) / HOUR
    tc = np.array([np.nan if r["env"]["temp_c"] is None else r["env"]["temp_c"] for r in recs], float)
    vc = np.array([np.nan if r["env"]["vccint_v"] is None else r["env"]["vccint_v"] for r in recs], float)
    for a in np.arange(0.0, np.ceil(t.max() if len(t) else 0), 1.0):
        m = (t >= a) & (t < a + 1)
        q = (ts >= a) & (ts < a + 1)
        row = {"hour": int(a) + 1, "n": int(m.sum()), "coverage": float(m.sum() * period_s / HOUR), "sysmon_gaps": int(np.isnan(tc[q]).sum())}
        if m.sum() >= 16:
            f = np.polyfit(t[m], y[m], 1)
            r = y[m] - np.polyval(f, t[m])
            phi = max(C.lag1([r]), 0.0)
            row |= {"slope": float(f[0]), "hw_ar1": C.ols_slope_hw(float(r.std()), int(m.sum()), float(np.ptp(t[m]))) * float(np.sqrt((1 + phi) / (1 - phi))), "mean": float(y[m].mean())}
        if q.sum() and not np.isnan(tc[q]).all():
            row |= {"temp_c": float(np.nanmean(tc[q])), "vccint_v": float(np.nanmean(vc[q]))}
        out.append(row)
    return out


def temp_slope(recs: list[dict], s: dict, frm_h: float) -> dict | None:
    """Reported: B0 against die temperature, per degC."""
    tmap = {r["t_s"] / HOUR: r["env"]["temp_c"] for r in recs if r["env"]["temp_c"] is not None}
    a = np.array([(tmap[t], y) for t, y in zip(s["t_h"], s["y"]) if t in tmap and t >= frm_h], float)
    if len(a) < 16 or np.ptp(a[:, 0]) == 0:
        return None
    return {"per_c": float(np.polyfit(a[:, 0], a[:, 1], 1)[0]), "temp_range_c": float(np.ptp(a[:, 0])), "n": len(a)}


def guard_fails(recs: list[dict], L: dict) -> list[str]:
    """Every sample in the right state, output closed, no counter movement, the run ended."""
    cm = L["cm"]
    rd = [r for r in recs if r["kind"] == "readout"]
    fails = [r["reason"] for r in recs if r["kind"] in ("abort", "stop")]
    opened = [r["i"] for r in rd if r["out_open"]]
    wrong = [r["i"] for r in rd if r["state"] != L["state"] or r["cm"] != cm or r["calibrated"]]
    if opened:
        fails.append(f"output open at {len(opened)} readouts, first {opened[0]}")
    if wrong:
        fails.append(f"state / CM / calibrated wrong at {len(wrong)} readouts, first {wrong[0]}")
    cps = [r for r in recs if r["kind"] == "checkpoint"]
    if len(cps) < 2:
        fails.append(f"{len(cps)} checkpoints: counters not compared")
    if any(c["alarm_cnt"] != cps[0]["alarm_cnt"] or c["margin_cnt"] != cps[0]["margin_cnt"] for c in cps):
        fails.append("ALARM or margin counter moved")
    if any(c["released"] != cps[0]["released"] for c in cps):     # status is sampled with ops stopped: this covers the bursts
        fails.append("released counter moved: output opened during ops")
    if not any(r["kind"] == "end" for r in recs):
        fails.append("no end record: the leg did not complete")
    fails += [f"HEAD at the leg's end {r.get('git_sha_at_end')} is not the stamped commit" + (f" ({r['error']})" if r.get("error") else "")
              for r in recs if r["kind"] == "head_check" and not r["ok"]]
    return fails


def verdict_reason(fails: list[str], runnable: bool, stat: float, settles: bool, bound: float, delta: dict | None) -> str:
    """Why the verdict came out as it did, in the order the verdict is decided."""
    if fails:
        return "guards: " + "; ".join(fails)
    if not runnable:
        return "in-leg noise re-check not runnable"
    why = [] if settles else [f"|slope {stat}| > {bound} counts/h"]
    if delta and not delta["stable"]:
        why.append(f"spread {delta['spread']} > {delta['bound']} per unit E[m|T]" if "spread" in delta else delta["why"])
    return "; ".join(why) or "settles, stable, re-check runnable"


def analyze_records(recs: list[dict], cfg: dict, leg: str, n_sim: int = O.N_OC, seed: int = SEED, report: bool = True) -> dict:
    """The leg's verdict from its raw records. Real and synthetic data both come through here."""
    L, RO = cfg["legs"][leg], cfg["readout"]
    cm, rule, w, leg_h = L["cm"], L["rule"], L["window_min"], L["duration_h"]
    rd = [r for r in recs if r["kind"] == "readout"]
    fails = guard_fails(recs, L)
    opened = [r["i"] for r in rd if r["out_open"]]
    out = {"leg": leg, "rule": rule, "window_min": w, "duration_h": leg_h, "n_readouts": len(rd), "start_temp_c": next((r["temp_c"] for r in recs if r["kind"] == "start_env"), None)}
    if len(rd) < 64:
        return out | {"verdict": "FAIL", "verdict_reason": "too few readouts", "fails": fails + ["too few readouts"], "settles": None, "delta": None, "delta_stable": None if L["delta"] else "NOT-APPLICABLE", "oc_refit": None}
    s = series(rd, cm, RO["drop_last"])
    t, y = s["t_h"], s["y"]
    period = float(np.median(np.diff([r["t_s"] for r in rd])))
    table = hour_table(rd, s, period)
    low = [h["hour"] for h in table if h["coverage"] < cfg["coverage_min"] and h["hour"] <= leg_h]
    if low:
        fails.append(f"hours under coverage {cfg['coverage_min']}: {low} (data lost)")
    if t.max() < leg_h - 2 * period / HOUR or t.max() > leg_h + 2 * period / HOUR:
        fails.append(f"last readout at {t.max():.4f} h, leg {leg_h} h")
    g = s["guards"]
    if g["bad_frac"] > RO["max_bad_frac"]:
        fails.append(f"bad_frac {g['bad_frac']}")
    if cm and (g["anchor_match"] < D.ANCHOR_MIN or g["t_ok_frac"] < D.T_OK_MIN):
        fails.append(f"T derivation: anchor {g['anchor_match']}, t_ok {g['t_ok_frac']}")
    stat = rule_stat(t, y, rule, w, leg_h)
    settles = bool(abs(stat) <= cfg["settle"])
    rng = np.random.default_rng(seed)
    refit = O.oc(noise_segments(t, y, rule, w, leg_h), REFIT_BLOCKS + (int(w * 30 / period),), rule, w, period, rng, n_sim)
    delta = delta_table(s["by_window"], t, em_model()[0], leg_h, L["delta_rule"]) if L["delta"] else None
    stable = delta["stable"] if delta else True
    if fails:
        verdict = "FAIL"
    elif not refit["runnable"]:
        verdict = "INCONCLUSIVE"
    elif settles and stable:
        verdict = "PASS"
    else:
        verdict = "FAIL"
    tau = None
    if report:                                      # tau from 1-min means, time since programming: reported only
        means = [(m / 60, y[(t >= m / 60) & (t < (m + 1) / 60)].mean()) for m in range(int(leg_h * 60)) if ((t >= m / 60) & (t < (m + 1) / 60)).any()]
        tau = A.trend_models(*np.array(means).T)
    return out | {"verdict": verdict, "verdict_reason": verdict_reason(fails, refit["runnable"], stat, settles, cfg["settle"], delta), "fails": fails, "statistic": stat, "settles": settles, "bound": cfg["settle"], "statistic_hw_worst_noise": 1.96 * refit["worst_stat_sd"],
                  "oc_refit": refit, "delta": delta, "delta_stable": ("PASS" if stable else "FAIL") if delta else "NOT-APPLICABLE", "hours": table, "guards": g, "period_s_median": period,
                  "tau_reported": tau and {k: tau[k] for k in ("exp_tau_min", "exp_tau_ci95_min", "exp_amplitude", "exp_asymptote", "linear_per_hour")},
                  "b0_vs_temp_reported": {"whole_leg": temp_slope(rd, s, 0.0), "final_window": temp_slope(rd, s, leg_h - rule_span_h(rule, w))},
                  "windows_out_open": len(opened)}


def analyze_smoke(recs: list[dict], cfg: dict) -> dict:
    """The CM-off ring-burst smoke: not a drift gate. Guards, counts in range, the live guard on, full duration."""
    S, G = cfg["smoke"], cfg["legs"]["2"]
    rd = [r for r in recs if r["kind"] == "readout"]
    fails = guard_fails(recs, G)
    if not any(r["kind"] == "start" and r.get("live_guard") is True for r in recs):
        fails.append("the live guard was disabled")
    lo, hi = S["b0_range"]
    res = D.ops_of([expand(r["w"]) for r in rd], False, cfg["readout"]["drop_last"]) if rd else None
    n_ops = len(res["ops"]) if res else 0
    outside = sum(not lo <= o["b0"] <= hi for o in res["ops"]) if res else 0
    if outside:
        fails.append(f"{outside} of {n_ops} kept ops outside {S['b0_range']}")
    if res and res["bad"]:
        fails.append(f"{res['bad']} bad ops")
    if not rd or rd[-1]["t_s"] < S["duration_s"] - 2 * cfg["readout"]["burst_s"]:
        fails.append(f"ran {rd[-1]['t_s'] if rd else 0:.1f} s of {S['duration_s']} s")
    if len(rd) < S["min_readouts"]:
        fails.append(f"{len(rd)} readouts, need {S['min_readouts']}")
    cadence = float(np.median(np.diff([r["t_s"] for r in rd]))) if len(rd) > 1 else None
    if cadence is None or cadence > S["max_cadence_s"]:
        fails.append(f"UNCAL cadence {cadence} s, limit {S['max_cadence_s']} s")
    return {"verdict": "FAIL" if fails else "PASS", "fails": fails, "n_readouts": len(rd), "n_ops": n_ops, "b0_range": [lo, hi], "cadence_s_median": cadence,
            "b0_seen": [min(o["b0"] for o in res["ops"]), max(o["b0"] for o in res["ops"])] if n_ops else None, "smoke_is_not_a_drift_gate": True,
            "guards": {"n": len(rd), "states": dict(Counter(r["state"] for r in rd)), "cm_on_n": sum(bool(r["cm"]) for r in rd),
                       "out_open_n": sum(bool(r["out_open"]) for r in rd), "calibrated_n": sum(bool(r["calibrated"]) for r in rd)}}


# --------------------------------------------------------------------------- synthetic legs (mutation controls)
def synth_leg(cfg: dict, leg: str, noise_gen, rng, drift_per_h: float = 0.0, delta_step: float = 0.0, noise_mult: float = 1.0, period_s: float = O.PERIOD_S,
              delta: float = 0.102, step_at_h: float = 3.0, slow_sd: float = 0.0, slow_tau_h: float = 0.5) -> list[dict]:
    """A leg's raw records. Each window's mean is set by the noise generator (+ drift); the ops only add T
    dependence and op noise inside the window, so the slope sees exactly the planted series."""
    L = cfg["legs"][leg]
    cm = L["cm"]
    n = int(L["duration_h"] * HOUR / period_s)
    t_s = (np.arange(1, n + 1)) * period_s
    win = 4620.0 + noise_mult * noise_gen(n, 1)[0] + drift_per_h * t_s / HOUR
    if slow_sd:
        win = win + O.ar1_series(float(np.exp(-period_s / (slow_tau_h * HOUR))), slow_sd, n, 1, rng)[0]
    em, p_t = em_model()
    tv = np.array(sorted(int(k) for k in em))
    em_of_t = np.zeros(tv.max() + 1)
    em_of_t[tv] = [em[str(k)] for k in tv]
    pt = np.array([p_t[str(k)] for k in tv])
    recs: list[dict] = [{"kind": "start_env", "temp_c": 36.0}, {"kind": "checkpoint", "alarm_cnt": 0, "margin_cnt": 0, "released": 0}]
    sd = (OP_SD_ON if cm else OP_SD_OFF) * noise_mult
    clk0 = D.PERIOD_BASE + SYN_G
    for i in range(n):
        tt = rng.choice(tv, 64, p=pt) if cm else np.zeros(64, int)
        e = rng.normal(0, sd, 64)
        if cm:
            x = em_of_t[tt]
            d = delta + (delta_step if t_s[i] >= step_at_h * HOUR else 0.0)
            e = e + d * (x - x[1:-2].mean())
        e -= e[1:-2].mean()
        dc = clk0 + 8 * tt[1:]
        recs.append({"kind": "readout", "i": i, "t_s": float(t_s[i]), "state": L["state"], "cm": cm, "calibrated": False, "out_open": False,
                     "env": {"temp_c": 36.0 + t_s[i] / HOUR * 0.1, "vccint_v": 1.0, "read_s": 0.004},
                     "w": {"seq0": i * 64, "cyc0": i * 10 ** 6, "dcyc": dc.tolist(), "b0": np.rint(win[i] + e).astype(int).tolist(), "t_last": int(tt[-1]), "bad": [], "both": 0, "margin_q": 0}})
    recs += [{"kind": "checkpoint", "alarm_cnt": 0, "margin_cnt": 0, "released": 0}, {"kind": "end"}]
    return recs


@functools.lru_cache(maxsize=1)
def _check_d_residuals() -> tuple:
    d = C.load_check_d()
    return O.residuals_at(d["on_segs"], d["on_period_s"], O.PERIOD_S)[0], O.residuals_at(d["off_segs"], d["off_period_s"], O.PERIOD_S)[0]


def check_d_noise(rng) -> dict:
    on, off = _check_d_residuals()
    return {"on": lambda n, b: O.mbb_series(on, C.BLOCKS["on"][-1], n, b, rng), "off": lambda n, b: O.mbb_series(off, 256, n, b, rng)}


def planted_ok(r: dict, want: str, reason: str | None) -> bool:
    """The required verdict, for the planted reason: another guard's FAIL does not satisfy a control."""
    return r["verdict"] == want and (not r["fails"] if reason is None else any(reason in f for f in r["fails"]))


MUT_CASES = (("drift_0.3_cm_on", "1", "on", {"drift_per_h": 0.3}, "FAIL"), ("drift_-0.3_cm_on", "1", "on", {"drift_per_h": -0.3}, "FAIL"),
             ("delta_step_0.06_cm_on", "1", "on", {"delta_step": 0.06}, "FAIL"), ("noise_2x_cm_off_model_cm_on", "1", "off", {"noise_mult": 2.0}, "INCONCLUSIVE"),
             ("slow_wander_cm_on", "1", "on", {"slow_sd": SLOW_SD}, "INCONCLUSIVE"),
             ("drift_0.3_cm_off", "2", "off", {"drift_per_h": 0.3}, "FAIL"), ("noise_2x_cm_off", "2", "off", {"noise_mult": 2.0}, "INCONCLUSIVE"),
             ("slow_wander_cm_off", "2", "off", {"slow_sd": SLOW_SD}, "INCONCLUSIVE"),
             ("delta_step_0.06_from_2h_cm_on", "1", "on", {"delta_step": 0.06, "step_at_h": 2.0}, "FAIL"))   # last: the cases above keep their noise


def spread_query(cfg: dict, n_sim: int = O.N_OC) -> dict:
    """The delta-step controls on their own mutation noise: hourly deltas, spread, reason. Proven by counterfactual:
    the same records with the spread bound lifted must PASS, or something other than the spread failed them."""
    rng = np.random.default_rng(SEED)
    g = check_d_noise(rng)
    out = {}
    for name, leg, m, kw, _ in MUT_CASES:
        recs = synth_leg(cfg, leg, g[m], rng, **kw)
        if "delta_step" not in name:
            continue
        r = analyze_records(recs, cfg, leg, n_sim, report=False)
        saved = C.DELTA_SPREAD_MAX
        C.DELTA_SPREAD_MAX = float("inf")
        try:
            lifted = analyze_records(recs, cfg, leg, n_sim, report=False)["verdict"]
        finally:
            C.DELTA_SPREAD_MAX = saved
        d = r["delta"]
        out[name] = {"hourly_delta": {h["hour"]: h["delta"] for h in d["hours"]}, "spread": d["spread"], "bound": d["bound"], "unit": d["unit"], "rule": d["rule"], "ci_all_overlap_reported_only": d["all_overlap_pooled"],
                     "verdict": r["verdict"], "verdict_reason": r["verdict_reason"], "fails": r["fails"], "settles": r["settles"], "statistic": r["statistic"], "recheck_runnable": r["oc_refit"]["runnable"],
                     "verdict_with_spread_bound_lifted": lifted, "ok": bool(r["verdict"] == "FAIL" and r["verdict_reason"].startswith("spread ") and ";" not in r["verdict_reason"] and d["spread"] > d["bound"] and lifted == "PASS")}
    return out


def mutations(cfg: dict, n_sim: int = O.N_OC) -> dict:
    """Every control through analyze_records. Noise: check D's residuals, moving blocks; one fixed seed."""
    rng = np.random.default_rng(SEED)
    g = check_d_noise(rng)
    out = {}
    for name, leg, m, kw, want in MUT_CASES:
        recs = synth_leg(cfg, leg, g[m], rng, **kw)
        r = analyze_records(recs, cfg, leg, n_sim, report=False)
        planted = not r["fails"] and ("delta_step" not in name or r["delta_stable"] == "FAIL") and ("drift" not in name or not r["settles"])     # the statistic, not a guard
        out[name] = {"want": want, "got": r["verdict"], "ok": r["verdict"] == want and planted, "statistic": r["statistic"], "settles": r["settles"], "fails": r["fails"],
                     "oc_p0": r["oc_refit"]["worst_p_pass_true_0"], "oc_p02": r["oc_refit"]["worst_p_pass_true_0.2"],
                     "delta_spread": r["delta"] and r["delta"]["spread"], "delta_stable": r["delta_stable"]}
        print(name, json.dumps(out[name]), flush=True)
    # guards, on one flat leg: the verdict must fall on a single planted sample
    base = synth_leg(cfg, "2", g["off"], rng)
    for name, f, want, reason in (("one_output_open_sample", lambda r: r[1000].__setitem__("out_open", True), "FAIL", "output open"),
                                  ("wrong_state_sample", lambda r: r[1000].__setitem__("state", "TRUSTED"), "FAIL", "state / CM"),
                                  ("no_end_record", lambda r: r.pop(), "FAIL", "no end record"),
                                  ("alarm_counter_moved", lambda r: r[-2].__setitem__("alarm_cnt", 1), "FAIL", "ALARM or margin"),
                                  ("released_counter_moved", lambda r: r[-2].__setitem__("released", 1), "FAIL", "released counter"),
                                  ("hour_of_data_lost", None, "FAIL", "under coverage"),
                                  ("head_moved_during_leg", lambda r: r.append({"kind": "head_check", "git_sha_at_end": "0" * 40, "ok": False}), "FAIL", "not the stamped commit")):
        recs = [dict(r) for r in base]
        if f:
            f(recs)
        else:
            recs = [r for r in recs if r["kind"] != "readout" or not 2 * HOUR <= r["t_s"] < 2.5 * HOUR]
        r = analyze_records(recs, cfg, "2", 200, report=False)
        out[name] = {"want": want, "planted_reason": reason, "got": r["verdict"], "ok": planted_ok(r, want, reason), "fails": r["fails"]}
        print(name, json.dumps(out[name]), flush=True)
    out |= smoke_mutations(cfg, g["off"], rng)
    out |= live_guard_control(cfg)
    out |= stamp_controls()
    out |= flat_rates(cfg, n_sim=n_sim)
    return out


def checkpointed(imap, fn, jobs: list, name: str) -> list:
    """Results in job order, each saved as it lands: a re-run at the same HEAD and nonce skips those saved, so a stop loses
    no finished job (RC-R3-7). Only for jobs that seed themselves. No nonce, no file. With a nonce every result takes the JSON round trip,
    so a resumed run and an unbroken one are the same values."""
    nonce = os.environ.get("ZT_BATCH_NONCE")
    if not nonce:
        return list(imap(fn, jobs))
    head = D.head_sha()
    key = hashlib.sha256(repr((name, jobs)).encode()).hexdigest()[:12]
    path = CKPT_DIR / f"{head[:12]}_{nonce}_{name}_{key}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = take_lock(path.with_suffix(".lock"))
    try:
        return _checkpointed(imap, fn, jobs, name, path)
    finally:
        if not lock.exists():                     # removed by hand while held: say so, never mask the run's own outcome
            print(f"WARNING: checkpoint lock {lock} was removed while this run held it", flush=True)
        lock.unlink(missing_ok=True)


def _proc_start(pid: int) -> int | None:
    """Creation time of a running process (100 ns ticks), or None if it is not running. Never signals it: on Windows
    os.kill(pid, 0) would terminate the process."""
    if os.name != "nt":                                  # shortcut: no PID-reuse check off Windows; the runs are on Windows
        try:
            os.kill(pid, 0)
            return 0
        except ProcessLookupError:
            return None
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000 | 0x0400, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION | QUERY_INFORMATION
    if not h:
        return None
    try:
        code = wintypes.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:     # 259 = STILL_ACTIVE
            return None
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return None
        return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime
    finally:
        k.CloseHandle(h)


def take_lock(lock: Path) -> Path:
    """Exclusive lock for one checkpoint key (user 2026-11-02): PID + process start time, created with O_EXCL. A second
    run refuses. A lock left by a dead (or reused) PID is reported and refused too, never broken here: removing it is a
    human decision, after checking nothing still writes the checkpoint."""
    me = {"pid": os.getpid(), "start": _proc_start(os.getpid()), "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if me["start"] is None:
        raise RuntimeError("REFUSED: cannot read this process's start time for the checkpoint lock")
    try:
        with open(lock, "x", encoding="utf-8") as f:
            f.write(json.dumps(me) + "\n")
        return lock
    except FileExistsError:
        pass
    try:
        held = json.loads(lock.read_text(encoding="utf-8"))
        live = _proc_start(int(held["pid"])) == held["start"]       # same PID and same start: not a reused PID
    except (ValueError, KeyError, TypeError) as e:
        raise RuntimeError(f"REFUSED: checkpoint lock {lock} is unreadable ({e}); check and remove it by hand") from e
    if live:
        raise RuntimeError(f"REFUSED: checkpoint {lock.stem} is held by running PID {held['pid']} since {held.get('utc')}")
    raise RuntimeError(f"REFUSED: STALE checkpoint lock {lock}: PID {held['pid']} (started {held.get('utc')}) is not running. "
                       "Not broken automatically; check that no run writes the checkpoint, then delete the lock by hand")


def _checkpointed(imap, fn, jobs: list, name: str, path: Path) -> list:
    done = []
    if path.exists():
        raw = path.read_bytes()
        raw = raw[:raw.rfind(b"\n") + 1]           # a stop mid-write leaves a partial last line
        path.write_bytes(raw)
        done = [json.loads(x) for x in raw.splitlines()]
        if len(done) > len(jobs):
            raise ValueError(f"{path}: {len(done)} rows for {len(jobs)} jobs; two runs wrote to it")
        print(f"checkpoint {name}: {len(done)} of {len(jobs)} jobs already done", flush=True)
    with open(path, "a", newline="\n") as f:
        for r in imap(fn, jobs[len(done):]):
            line = json.dumps(r, default=lambda x: x.item())
            f.write(line + "\n")
            f.flush()
            done.append(json.loads(line))
    return done


def stamp_controls() -> dict:
    """RC-R3-8: a git failure at stamping raises before anything is written; a good HEAD stamps. Planted at the real
    git call (GIT_DIR pointed nowhere), as git failed under low memory on 2026-11-02."""
    import tempfile
    out = {}
    for name, plant, want in (("stamp_planted_git_failure_writes_nothing", True, "raised, nothing written"), ("stamp_good_head_accepted", False, "stamped at HEAD")):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            saved = os.environ.get("GIT_DIR")
            if plant:
                os.environ["GIT_DIR"] = str(d / "no_git_here")
            try:
                C.write_result({"check": "r3_stamp_control", **C._stamp()}, "stamp_control", d)
                err = None
            except Exception as exc:              # noqa: BLE001 -- the control records what was raised
                err = type(exc).__name__
            finally:
                if saved is None:
                    os.environ.pop("GIT_DIR", None)
                else:
                    os.environ["GIT_DIR"] = saved
            files = list(d.glob("*.json"))
            got = f"{err or 'no exception'}, {len(files)} files written"
            if plant:
                ok = err is not None and not files
            else:
                sha = json.loads(files[0].read_text())["git_sha"] if len(files) == 1 else None
                ok = err is None and sha is not None and sha == D.head_sha() and files[0].name.startswith(sha[:7])
        out[name] = {"want": want, "got": got, "ok": bool(ok)}
        print(name, json.dumps(out[name]), flush=True)
    return out


def wilson_upper(p: float, n: int, z: float = 1.96) -> float:
    """Upper 95% Wilson bound of a rate."""
    return float((p + z * z / (2 * n) + z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n))


def _flat_one(cfg: dict, n_sim: int, job: tuple) -> tuple:
    name, leg, model, case, i = job
    rng = np.random.default_rng(np.random.SeedSequence((SEED, case, i)))
    r = analyze_records(synth_leg(cfg, leg, check_d_noise(rng)[model], rng), cfg, leg, n_sim, report=False)
    return name, r["verdict"], r["delta_stable"], bool(r["fails"])


def flat_rates(cfg: dict, n_runs: int = FLAT_RUNS, n_sim: int = O.N_OC, procs: int | None = None) -> dict:
    """A flat leg's PASS is a rate, not one draw: the real analyze_records on fresh seeds, against 0.95 (RC-R3-3): fails if the rate is significantly under it.
    A point bar on 500 legs would miss by chance in about 27% of batches with the joint OC exactly right."""
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    cases = [("flat_cm_on", "1", "on"), ("flat_cm_on_at_cm_off_noise", "1", "off"), ("flat_cm_off", "2", "off")]
    jobs = [(name, leg, model, case, i) for case, (name, leg, model) in enumerate(cases) for i in range(n_runs)]
    with mp.Pool(procs or max((os.cpu_count() or 2) - 1, 1)) as pool:
        got = checkpointed(functools.partial(pool.imap, chunksize=5), functools.partial(_flat_one, cfg, n_sim), jobs, f"flat_{n_sim}")
    out = {}
    for name, leg, _ in cases:
        rows = [g for g in got if g[0] == name]
        rate = {v: sum(g[1] == v for g in rows) / n_runs for v in ("PASS", "INCONCLUSIVE", "FAIL")}
        stable = sorted({str(g[2]) for g in rows})
        bad_stable = stable != ["NOT-APPLICABLE"] if leg == "2" else "NOT-APPLICABLE" in stable
        upper = wilson_upper(rate["PASS"], n_runs)
        out[name] = {"want": f"PASS rate not significantly under {O.P_JOINT_MIN}: Wilson 95% upper >= it", "got": rate, "pass_rate_wilson_upper": upper, "point_rate_under_bar_reported": bool(rate["PASS"] < O.P_JOINT_MIN), "runs": n_runs, "delta_stable_values": stable, "guard_fails": sum(g[3] for g in rows),
                     "ok": bool(upper >= O.P_JOINT_MIN and not bad_stable and not any(g[3] for g in rows))}
        print(name, json.dumps(out[name]), flush=True)
    return out


def smoke_mutations(cfg: dict, gen, rng) -> dict:
    """A clean 5 min leg-2 readout, then each guard's violation through the real analysis."""
    short = {**cfg, "legs": {**cfg["legs"], "2": {**cfg["legs"]["2"], "duration_h": cfg["smoke"]["duration_s"] / HOUR}}}
    base = [{"kind": "start", "smoke": True, "live_guard": True}] + synth_leg(short, "2", gen, rng)
    hi = cfg["smoke"]["b0_range"][1]

    def out_of_range(r):
        r[100]["w"] = {**r[100]["w"], "b0": [hi + 1] * 64}

    def slow_cadence(r):                            # 0.501 s: the full duration and enough readouts, so only the cadence can fail it
        for x in r:
            if x["kind"] == "readout":
                x["t_s"] *= 1.25

    out = {}
    for name, f, want, reason in (("smoke_clean", None, "PASS", None),
                                  ("smoke_live_guard_disabled_flag", lambda r: r[0].__setitem__("live_guard", False), "FAIL", "live guard"),
                                  ("smoke_open_sample_live_guard_did_not_stop", lambda r: r[100].__setitem__("out_open", True), "FAIL", "output open"),
                                  ("smoke_wrong_state_sample", lambda r: r[100].__setitem__("state", "TRUSTED"), "FAIL", "state / CM"),
                                  ("smoke_counts_out_of_range", out_of_range, "FAIL", "outside"),
                                  ("smoke_alarm_counter_moved", lambda r: r[-2].__setitem__("alarm_cnt", 1), "FAIL", "ALARM or margin"),
                                  ("smoke_released_counter_moved", lambda r: r[-2].__setitem__("released", 1), "FAIL", "released counter"),
                                  ("smoke_no_end_record", lambda r: r.pop(), "FAIL", "no end record"),
                                  ("smoke_stopped_early", lambda r: r.__setitem__(slice(200, -2), []), "FAIL", "ran "),
                                  ("smoke_uncal_cadence_too_slow", slow_cadence, "FAIL", "UNCAL cadence")):
        recs = [dict(r) for r in base]
        if f:
            f(recs)
        r = analyze_smoke(recs, cfg)
        out[name] = {"want": want, "planted_reason": reason, "got": r["verdict"], "ok": planted_ok(r, want, reason), "cadence_s_median": r["cadence_s_median"], "fails": r["fails"]}
        print(name, json.dumps(out[name]), flush=True)
    return out


class _StubStatus:
    def __init__(self, state, open_):
        self.state, self.cm, self.calibrated, self.out_open = state, False, False, open_


class _StubBoard:
    """Reports UNCAL, with the output open on one sample only if open_at is set."""

    def __init__(self, state, open_at):
        self.n, self.state, self.open_at = 0, state, open_at

    def status(self):
        self.n += 1
        return _StubStatus(self.state, self.n == self.open_at)


def live_guard_control(cfg: dict, open_at: int = 3, end_s: float = 0.3) -> dict:
    """The real leg_loop against a stub board, then the real analyze_smoke: the guard on, and the guard disabled."""
    cyc = np.cumsum(np.full(64, D.PERIOD_BASE + SYN_G)).tolist()
    window = {"seq0": 0, "cyc": cyc, "b0": [cfg["smoke"]["b0_range"][0] + 30] * 64, "t_last": 0, "ok": [True] * 64, "both": 0, "margin_q": 0}

    t = [0.0]

    def clock():
        return t[0]

    def read(b, sm, s):
        t[0] += GUARD_STEP_S                        # simulated time: the readout count is the same on every run (RC-R3-8)
        return {"window": window, "env": {"temp_c": 36.0, "vccint_v": 1.0, "read_s": 0.0}}

    def cp(b, i, t):
        return {"kind": "checkpoint", "i": i, "t_s": t, "alarm_cnt": 0, "margin_cnt": 0, "released": 0}

    def loop(at, guard):
        rec = [{"kind": "start", "smoke": True, "live_guard": guard}]
        t[0] = 0.0
        leg_loop(_StubBoard(cfg["legs"]["2"]["state"], at), None, rec, {"git_sha": "control", "batch_nonce": "control"}, cfg, "2", clock(), 0, 0.0, end_s, guard, clock=clock)
        return rec

    def n_read(rec):
        return sum(r["kind"] == "readout" for r in rec)

    saved = C.readout, globals()["checkpoint"]
    C.readout, globals()["checkpoint"] = read, cp
    try:
        clean, on, off = loop(None, True), loop(open_at, True), loop(open_at, False)
    finally:
        C.readout, globals()["checkpoint"] = saved
    a_on, a_off = analyze_smoke(on, cfg), analyze_smoke(off, cfg)
    return {"smoke_live_guard_stub_clean_runs_to_end": {"want": "end, no stop", "got": clean[-1]["kind"], "ok": clean[-1]["kind"] == "end" and n_read(clean) > open_at},
            "smoke_live_guard_on_stops_at_open_sample": {"want": "FAIL, stopped at the open sample", "got": a_on["verdict"], "n_readouts": n_read(on), "last": on[-1]["kind"],
                                                         "ok": planted_ok(a_on, "FAIL", "guard at readout") and on[-1]["kind"] == "stop" and n_read(on) == open_at, "fails": a_on["fails"]},
            "smoke_live_guard_disabled_fails": {"want": "FAIL, ran past the open sample", "got": a_off["verdict"], "n_readouts": n_read(off), "last": off[-1]["kind"],
                                                "ok": planted_ok(a_off, "FAIL", "output open") and off[-1]["kind"] == "end" and n_read(off) > open_at, "fails": a_off["fails"]}}


# --------------------------------------------------------------------------- board
def run_mark(leg: str) -> int:
    """Measured, not attested: the USB port stays absent for the whole off time. Run with the USB cable pulled
    (the host-link chip is bus powered: the slide switch alone leaves the port up)."""
    from vlsi.r3.host import hw_stages
    if hw_stages.find_port_safe() is not None:
        print("REFUSED: the board is still enumerated; pull its USB cable (and any barrel supply) first")
        return 2
    t0, polls = time.time(), 0
    while hw_stages.find_port_safe() is None:
        polls += 1
        time.sleep(30)
    out = {"kind": "power_off", "tier": "MEASURED-HW", "leg": leg, "t0": t0, "t1": time.time(), "absent_s": time.time() - t0, "polls": polls, **C._stamp()}
    p = REPORTS / f"r3_drift_power_off_leg{leg}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"
    p.write_text(json.dumps(out, indent=1) + "\n", newline="\n")
    print(D._rel(p), f"absent {out['absent_s'] / 60:.1f} min")
    return 0


def reported_off_t0(pulled_utc: str | None, leg1: dict | None, now: float) -> tuple[float | None, str | None]:
    """Leg 2 after a host shutdown (user 2026-11-02): the off time starts at the LATER of the USB pull time the operator
    reports and the harness's own last contact (leg 1's end_wall, its last board readout). Both must be present, else STOP."""
    from datetime import datetime
    last = (leg1 or {}).get("end_wall")
    if not pulled_utc or last is None:
        return None, f"STOP: need both the reported USB pull time ({pulled_utc!r}) and leg 1's last contact ({last!r})"
    try:
        pulled = datetime.fromisoformat(pulled_utc.replace("Z", "+00:00"))
    except ValueError:
        return None, f"STOP: reported USB pull time {pulled_utc!r} is not ISO 8601"
    if pulled.tzinfo is None:
        return None, f"STOP: reported USB pull time {pulled_utc!r} has no time zone"
    if pulled.timestamp() > now:
        return None, f"STOP: reported USB pull time {pulled_utc} is in the future"
    return max(pulled.timestamp(), float(last)), None


def run_mark_reported(leg1_result: Path, pulled_utc: str) -> int:
    """Leg 2's power-off when the host was shut down overnight: run with the USB still pulled; polls until it is back.
    Off time = USB back minus the later of the reported pull and leg 1's last contact. Same record and gate as run_mark."""
    from vlsi.r3.host import hw_stages
    leg1 = json.loads(leg1_result.read_text(encoding="utf-8")) if leg1_result.exists() else None
    if leg1 is not None and leg1.get("leg") != "1":
        leg1 = None
    t0, why = reported_off_t0(pulled_utc, leg1, time.time())
    if why:
        print("REFUSED:", why)
        return 2
    if hw_stages.find_port_safe() is not None:
        print("REFUSED: the board is enumerated; this needs the USB still pulled from the shutdown")
        return 2
    started, polls = time.time(), 0
    while hw_stages.find_port_safe() is None:
        polls += 1
        time.sleep(30)
    t1 = time.time()
    out = {"kind": "power_off", "tier": "ATTESTED pull time + MEASURED last contact and return", "leg": "2", "t0": t0, "t1": t1, "absent_s": t1 - t0,
           "polls": polls, "evidence": "reported", "pulled_reported_utc": pulled_utc, "leg1_last_contact_wall": leg1["end_wall"],
           "leg1_result": D._rel(leg1_result), "measured_absent_from": started, **C._stamp()}
    p = REPORTS / f"r3_drift_power_off_leg2_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"
    p.write_text(json.dumps(out, indent=1) + "\n", newline="\n")
    print(D._rel(p), f"absent {out['absent_s'] / 60:.1f} min from {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t0))}")
    return 0


def power_off_ok(cfg: dict, leg: str) -> str | None:
    ms = sorted(REPORTS.glob(f"r3_drift_power_off_leg{leg}_*.json"))
    if not ms:
        return f"no power-off record for leg {leg}"
    m = json.loads(ms[-1].read_text())
    if m["absent_s"] < cfg["power_off_min_s"]:
        return f"power off only {m['absent_s']:.0f} s"
    if time.time() - m["t1"] > cfg["power_on_to_start_max_s"]:
        return f"board powered for {time.time() - m['t1']:.0f} s before the leg"
    return None


def leg2_refusal(r1: dict | None, config_sha: str) -> str | None:
    """Leg 2 only follows leg 1's PASS, under the same registration, with a start temperature to compare."""
    if r1 is None:
        return "leg 2 needs leg 1's result"
    if r1.get("leg") != "1" or r1.get("config_sha256") != config_sha:
        return "not leg 1's result under this config"
    if r1.get("verdict") != "PASS":
        return f"leg 1 verdict {r1.get('verdict')}: the run has stopped"
    if r1.get("start_temp_c") is None:
        return "leg 1 has no start temperature"
    return None


def smoke_refusal(results: list[dict], config_sha: str, off_t0: float | None, what: str = "smoke") -> str | None:
    """A leg needs what came before it (RC-R3-6: smoke, leg 1, leg 2) PASSED under this config, and a power-off
    that began after it ended. Every result under this config counts: file names sort by commit, and one FAIL stops the run."""
    mine = [r for r in results if r.get("config_sha256") == config_sha]
    if not mine:
        return f"the leg needs the {what}'s result under this config"
    failed = [r.get("verdict") for r in mine if r.get("verdict") != "PASS"]
    if failed:
        return f"{what} verdict {failed[0]}: the run has stopped"
    ends = [r.get("end_wall") for r in mine]
    if off_t0 is None or None in ends or off_t0 < max(ends):
        return f"the power-off must start after the {what} ends: it resets the warm-up"
    return None


def nonce_refusal(env_nonce: str | None, rows: list[dict]) -> str | None:
    """One nonce for the whole acquisition: raw data cannot be re-stamped, so a wrong one is refused before it exists."""
    if not env_nonce:
        return "ZT_BATCH_NONCE must be set: one nonce for the whole acquisition"
    other = sorted({r["batch_nonce"] for r in rows} - {env_nonce})
    return f"ZT_BATCH_NONCE {env_nonce} is not the acquisition's {other}" if other else None


def start_temp_bad(temp: float | None, leg1_temp: float | None, tol: float) -> bool:
    return temp is None or (leg1_temp is not None and abs(temp - leg1_temp) > tol)


def same_boot(cycles: int, t_s: float) -> bool:
    """The cycle counter runs from programming: a reprogram since t0 leaves it behind wall time."""
    return abs(cycles / (cm_check_c.CLK_MHZ * 1e6) - t_s) <= RESUME_TOL_S


def preflight(cfg: dict, name: str) -> str | None:
    """name: "1", "2" or "smoke"."""
    why = D.preflight(cfg)
    if why:
        return why
    if list(REPORTS.glob("r3_drift_smoke_*.jsonl" if name == "smoke" else f"r3_drift_leg{name}_*.jsonl")):
        return f"{name} already has a raw record: no retries on this bitstream"
    return None if name == "smoke" else power_off_ok(cfg, name)


def checkpoint(b, i: int, t_s: float) -> dict:
    from vlsi.r3.host import r3_hw
    return {"kind": "checkpoint", "i": i, "t_s": t_s, "alarm_cnt": b.rd(r3_hw.R_ALARM_CNT), "margin_cnt": b.rd(r3_hw.R_MARGIN_CNT),
            "released": b.rd(r3_hw.R_REL), "suppressed": b.rd(r3_hw.R_SUP), "cycles": b.cycles(), "ops": b.rd(r3_hw.R_OPS)}


def leg_loop(b, sm, rec, stamp: dict, cfg: dict, leg: str, t0: float, i: int, next_cp: float, end_s: float | None = None, guard: bool = True, clock=time.time) -> None:
    """Readouts until the fixed duration, no extension. Open output or a wrong state stops at once. No git call:
    every record takes the stamp resolved at the start. guard=False and clock exist only for live_guard_control."""
    L = cfg["legs"][leg]
    end = L["duration_h"] * HOUR if end_s is None else end_s
    while (now := clock() - t0) < end:
        x = C.readout(b, sm, cfg["readout"]["burst_s"])
        st = b.status()
        rec.append({"kind": "readout", "i": i, "t_s": clock() - t0, "state": st.state, "cm": st.cm, "calibrated": st.calibrated, "out_open": st.out_open,
                    "env": x["env"], "w": compact(x["window"])})
        i += 1
        if guard and (st.out_open or st.state != L["state"] or st.cm != L["cm"] or st.calibrated):
            rec.append({"kind": "stop", **stamp, "reason": f"guard at readout {i - 1}: {st.state} cm {st.cm} open {st.out_open} cal {st.calibrated}"})
            return
        if now >= next_cp:
            rec.append(checkpoint(b, i, now))
            print(f"checkpoint {now / HOUR:.3f} h: {i} readouts, temp {x['env']['temp_c']}", flush=True)
            next_cp += HOUR
    rec.append(checkpoint(b, i, clock() - t0))
    rec.append({"kind": "end", **stamp, "t_s": clock() - t0})


def leg_stamp() -> dict:
    """RC-R3-8: SHA + nonce resolved once, after the clean-tree check and before anything is written or programmed;
    the leg makes no git call after this. Raises on any doubt."""
    stamp = C._stamp()
    if D.head_sha() != stamp["git_sha"]:
        raise RuntimeError("HEAD moved while the stamp was taken")
    if not stamp["batch_nonce"] or stamp["batch_nonce"] != os.environ.get("ZT_BATCH_NONCE"):
        raise RuntimeError("the stamp's nonce is not ZT_BATCH_NONCE")
    return stamp


def end_head_check(stamp: dict, tries: int = 3, wait_s: float = 5.0) -> dict:
    """At the leg's end, HEAD must still be the stamped commit; a git call that keeps failing counts as moved (FAIL)."""
    err = None
    for k in range(tries):
        try:
            h = D.head_sha()
            return {"kind": "head_check", "git_sha_at_end": h, "ok": h == stamp["git_sha"]}
        except Exception as exc:                  # noqa: BLE001 -- recorded, and it fails the leg
            err = f"{type(exc).__name__}: {exc}"
            if k + 1 < tries:
                time.sleep(wait_s)
    return {"kind": "head_check", "git_sha_at_end": None, "ok": False, "error": err}


def _free_ram() -> int:
    if sys.platform == "win32":
        import ctypes

        class _M(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [(f, ctypes.c_ulonglong) for f in
                        ("total", "avail", "total_page", "avail_page", "total_virtual", "avail_virtual", "avail_ext")]
        m = _M()
        m.dwLength = ctypes.sizeof(_M)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            raise OSError("GlobalMemoryStatusEx failed")
        return int(m.avail)
    return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")


def _processes() -> list[dict]:
    if sys.platform == "win32":
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,CommandLine | ConvertTo-Json -Compress"],
                           capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise RuntimeError(f"process list failed: {r.stderr.strip()[:200]}")
        return [{"pid": p["ProcessId"], "ppid": p["ParentProcessId"], "name": p["Name"] or "", "cmd": p["CommandLine"] or ""} for p in json.loads(r.stdout)]
    r = subprocess.run(["ps", "-eo", "pid=,ppid=,comm=,args="], capture_output=True, text=True, check=True)
    return [{"pid": int(a[0]), "ppid": int(a[1]), "name": a[2], "cmd": a[3] if len(a) > 3 else ""} for a in (ln.split(None, 3) for ln in r.stdout.splitlines() if ln.strip())]


def _docker_containers() -> int:
    """Running containers; 0 if Docker is not running (idle either way)."""
    try:
        r = subprocess.run(["docker", "ps", "-q"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return 0
    return len(r.stdout.split()) if r.returncode == 0 else 0


def host_facts() -> dict:
    """What host_problems judges. A failure to look is itself a problem: fail closed."""
    out = {"free_ram_bytes": None, "heavy": [], "docker_containers": None, "errors": []}
    try:
        out["free_ram_bytes"] = _free_ram()
    except Exception as exc:                      # noqa: BLE001
        out["errors"].append(f"free RAM: {exc}")
    try:
        procs = _processes()
        mine, by = {os.getpid()}, {p["pid"]: p for p in procs}
        q = os.getpid()
        while q in by and by[q]["ppid"] not in mine:       # this run and the shells that started it
            q = by[q]["ppid"]
            mine.add(q)
        for p in procs:
            stem = p["name"].lower().removesuffix(".exe")
            repo_job = stem.startswith("python") and any(k in p["cmd"] for k in ("vlsi.", "pytest"))
            if p["pid"] not in mine and (stem in HEAVY_TOOLS or repo_job):
                out["heavy"].append({"pid": p["pid"], "name": p["name"]})      # names only: a command line can hold a secret
    except Exception as exc:                      # noqa: BLE001
        out["errors"].append(f"process list: {exc}")
    out["docker_containers"] = _docker_containers()
    return out


def host_problems(f: dict) -> list[str]:
    """RC-R3-8 pre-flight, before the smoke and each leg: free RAM >= 4 GB, no EDA tool or other repo job, Docker idle."""
    why = list(f["errors"])
    if f["free_ram_bytes"] is not None and f["free_ram_bytes"] < HOST_RAM_MIN:
        why.append(f"free RAM {f['free_ram_bytes'] / 2 ** 30:.2f} GB < {HOST_RAM_MIN / 2 ** 30:.0f} GB")
    if f["heavy"]:
        why.append(f"heavy jobs running: {sorted({h['name'] for h in f['heavy']})}")
    if f["docker_containers"]:
        why.append(f"Docker not idle: {f['docker_containers']} containers running")
    return why


def _cfg_sha() -> str:
    return hashlib.sha256(CFG_PATH.read_bytes()).hexdigest()


def run_leg(cfg: dict, leg: str, leg1_result: Path | None, smoke: bool = False) -> int:
    from vlsi.r3.host import hw_stages, r3_ref
    from vlsi.r3.host.cm_check_c import Recorder
    from vlsi.r3.host.regime_char import Sysmon
    why = preflight(cfg, "smoke" if smoke else leg)
    rows = V.manifest_rows()
    why = why or nonce_refusal(os.environ.get("ZT_BATCH_NONCE"), rows)
    t1_start, off_evidence = None, None
    if not smoke:
        res = sorted(RESULTS.glob("*_drift_smoke.json"))
        marks = sorted(REPORTS.glob(f"r3_drift_power_off_leg{leg}_*.json"))
        off_rec = json.loads(marks[-1].read_text()) if marks else {}
        off_t0 = off_rec.get("t0")
        off_evidence = {"file": D._rel(marks[-1]), "evidence": off_rec.get("evidence", "measured"), "tier": off_rec.get("tier")} if marks else None
        if off_evidence:
            print("power-off evidence:", json.dumps(off_evidence))
        why = why or smoke_refusal([json.loads(r.read_text()) for r in res], _cfg_sha(), off_t0)
        if leg == "2":
            r1 = json.loads(leg1_result.read_text()) if leg1_result else None
            why = why or leg2_refusal(r1, _cfg_sha()) or smoke_refusal([r1], _cfg_sha(), off_t0, "leg 1")
            t1_start = r1 and r1.get("start_temp_c")
        held = [V.MANIFEST, *res, *(V.REPO / r["file"] for r in rows), *([leg1_result] if leg1_result else [])]
        missing = None if why else V.uncommitted(held)
        why = why or (f"not committed, so not protected: {missing}" if missing else None)
    if why:
        print("REFUSED:", why)
        return 2
    host = host_facts()
    problems = host_problems(host)
    if problems:                                    # before any raw file exists: a busy host is not a used-up leg
        print("REFUSED: host pre-flight:", "; ".join(problems))
        return 2
    try:
        stamp = leg_stamp()
    except Exception as exc:                        # noqa: BLE001 -- nothing written, nothing programmed
        print(f"REFUSED: stamp: {type(exc).__name__}: {exc}")
        return 2
    L = cfg["legs"][leg]
    raw = REPORTS / f"r3_drift_{'smoke' if smoke else 'leg' + leg}_{D.SHA16}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl"
    rec = Recorder(raw)
    rec.append({"kind": "start", "leg": leg, "smoke": smoke, "live_guard": True, **stamp, "bitstream_sha256": cfg["bitstream_sha256"], "config_sha256": _cfg_sha(),
                "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "power_off": off_evidence})
    rec.append({"kind": "host_preflight", "free_ram_gb": round(host["free_ram_bytes"] / 2 ** 30, 2), "heavy": host["heavy"], "docker_containers": host["docker_containers"], "ok": True})
    R = hw_stages.Run(REPORTS / "r3_drift_raw")     # enrolment counts stay there: key material, never committed
    R.raw.mkdir(parents=True, exist_ok=True)
    sm = None
    try:
        hw_stages.enrolment(R)
        R.boot(R.prod, R.helper)
        t0 = time.time()
        b = R.board
        rec.append({"kind": "programmed", "t0": t0, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0))})
        b.diag(True)
        sm = Sysmon()
        env = C.env_read(sm)
        rec.append({"kind": "start_env", "temp_c": env["temp_c"], "vccint_v": env["vccint_v"], "t_s": time.time() - t0, "env": env})
        if not smoke and start_temp_bad(env["temp_c"], t1_start, cfg["start_temp_tol_c"]):
            rec.append({"kind": "stop", **stamp, "reason": f"start temp {env['temp_c']} vs leg 1 {t1_start}, tolerance {cfg['start_temp_tol_c']}"})
            return finish(raw)
        if L["cm"]:
            a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_QUARANTINED]))
            assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a
        st = b.wait_state(L["state"], 2.0)
        assert st.cm == L["cm"] and not st.calibrated and not st.out_open, st.raw
        leg_loop(b, sm, rec, stamp, cfg, leg, t0, 0, 0.0, cfg["smoke"]["duration_s"] if smoke else None)
        rec.append(end_head_check(stamp))
    except BaseException as exc:
        rec.append({"kind": "crash", **stamp, "error": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        if sm:
            sm.close()
        if R.board:
            try:
                R.board.set_workload(False)
                R.board.close()
            except Exception as exc:              # noqa: BLE001 -- a dead link must not lose the record
                print(f"board close failed: {type(exc).__name__}: {exc}")
    return finish(raw)


def resume(raw: Path, cfg: dict) -> int:
    """After a host crash, no reprogram. The board must still be the same boot (cycle counter past the last
    checkpoint, same state); the gap stays in the record and coverage judges it. Same commit only."""
    from vlsi.r3.host import r3_hw
    from vlsi.r3.host.cm_check_c import Recorder
    from vlsi.r3.host.regime_char import Sysmon
    rec = Recorder(raw)
    if any(r["file"] == V.rel(raw) for r in V.manifest_rows()):
        print("REFUSED: already analysed and in the manifest; appending would break its hash")
        return 2
    recs = rec.records()                            # a torn line raises: lost data, the leg is a FAIL
    start = recs[0]
    leg = start["leg"]
    stamp = {k: start[k] for k in ("git_sha", "batch_nonce")}
    if start.get("smoke"):
        print("REFUSED: a crashed smoke is a FAIL, not resumed")
        return 2
    if D.head_sha() != start["git_sha"] or any(r["kind"] == "end" for r in recs):
        print("REFUSED: another commit, or the leg already ended")
        return 2
    t0 = next(r["t0"] for r in recs if r["kind"] == "programmed")
    cps = [r for r in recs if r["kind"] == "checkpoint"]
    rd = [r for r in recs if r["kind"] == "readout"]
    b = r3_hw.R3Board.open()
    sm = None
    try:
        L = cfg["legs"][leg]
        st = b.status()
        now = time.time() - t0
        cyc = b.cycles()
        if st.state != L["state"] or not same_boot(cyc, now):
            rec.append({"kind": "abort", **stamp, "reason": f"not the same boot on resume: {st.state}, cycles {cyc} at {now:.0f} s"})
            return finish(raw)
        b.set_workload(False)
        sm = Sysmon()
        rec.append({"kind": "resumed", "t_s": time.time() - t0, "after_readout": rd[-1]["i"] if rd else None})
        leg_loop(b, sm, rec, stamp, cfg, leg, t0, rd[-1]["i"] + 1 if rd else 0, (cps[-1]["t_s"] + HOUR) if cps else 0.0)
        rec.append(end_head_check(stamp))
    finally:
        if sm:
            sm.close()
        b.set_workload(False)
        b.close()
    return finish(raw)


def finish(raw: Path) -> int:
    cfg = json.loads(CFG_PATH.read_text())
    recs = [json.loads(ln) for ln in raw.read_text(encoding="utf-8").splitlines() if ln.strip()]
    start = recs[0]
    smoke = start.get("smoke")
    res = analyze_smoke(recs, cfg) if smoke else analyze_records(recs, cfg, start["leg"])
    try:
        V.append_manifest(raw, res["verdict"])
    except ValueError as exc:                       # a raw that changed after its hash was recorded: nothing more is written
        print("MANIFEST FAIL:", exc)
        return 1
    head = D.head_sha()
    out = {"check": "r3_drift_leg", "tier": cfg["tier"], "config": D._rel(CFG_PATH), "raw": D._rel(raw), "git_sha": head, "run_git_sha": start["git_sha"], "config_sha256": start["config_sha256"],
           "batch_nonce": start["batch_nonce"], **res}
    t0 = next((r["t0"] for r in recs if r["kind"] == "programmed"), None)
    end = next((r["t_s"] for r in recs if r["kind"] == "end"), None)
    out["end_wall"] = t0 + end if t0 is not None and end is not None else None
    p = RESULTS / f"{head[:7]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_drift_{'smoke' if smoke else 'leg' + start['leg']}.json"
    p.write_text(json.dumps(out, indent=1, default=str) + "\n", newline="\n")
    print(D._rel(p), "verdict", res["verdict"], res.get("fails"))
    return 0 if res["verdict"] == "PASS" else 1


def close_verify(cfg: dict, manifest: Path | None = None, n_sim: int = O.N_OC) -> list[dict]:
    """RC-R3-5(b): raw data cannot be re-acquired, so phase close re-runs every analysis from it at the closing HEAD."""
    out = []
    for row in V.manifest_rows(manifest):
        raw = V.REPO / row["file"]
        entry = {"file": row["file"], "acquisition_git_sha": row["git_sha"], "verdict_acquired": row["verdict"]}
        if not raw.exists() or not raw.stat().st_size:
            out.append(entry | {"sha256": None, "verdict_closing": None})
            continue
        recs = [json.loads(ln) for ln in raw.read_text(encoding="utf-8").splitlines() if ln.strip()]
        res = analyze_smoke(recs, cfg) if recs[0].get("smoke") else analyze_records(recs, cfg, recs[0]["leg"], n_sim)
        out.append(entry | {"sha256": V.sha256_of(raw), "verdict_closing": res["verdict"], "result": res})
    return out


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd not in ("mutations", "spread_query", "close_verify", "power_off", "power_off_reported", "smoke", "leg", "resume", "analyze") or not CFG_PATH.exists():
        print(__doc__)
        print("config:", "present" if CFG_PATH.exists() else f"MISSING {CFG_PATH}")
        return 2
    cfg = json.loads(CFG_PATH.read_text())
    if cmd == "mutations":
        if not C._clean():
            return 2
        stamp = C._stamp()                          # first: a failed stamp costs nothing
        m = mutations(cfg)
        out = {"check": "r3_drift_mutations", "tier": "SW-SYNTHETIC noise resampled from check D MEASURED-HW residuals; no board", **stamp, "seed": SEED, "cases": m,
               "all_ok": all(v["ok"] for v in m.values())}
        p = C.write_result(out, "drift_mutations", RESULTS)
        print(D._rel(p), "all_ok", out["all_ok"])
        return 0 if out["all_ok"] else 1
    if cmd in ("spread_query", "close_verify"):
        if not C._clean():
            return 2
        tier = "SW-SYNTHETIC noise resampled from check D MEASURED-HW residuals; no board" if cmd == "spread_query" else "re-analysis of MEASURED-HW raw records, loaded dev host; no board"
        out = {"check": f"r3_drift_{cmd}", "tier": tier, **C._stamp()}
        if cmd == "spread_query":
            out |= {"cases": spread_query(cfg)}
            out["all_ok"] = all(v["ok"] for v in out["cases"].values())
        else:
            out |= {"manifest_sha256": V.sha256_of(V.MANIFEST), "raw": close_verify(cfg)}
        p = C.write_result(out, f"drift_{cmd}", RESULTS)
        print(D._rel(p))
        if cmd == "spread_query":
            print(json.dumps(out["cases"], indent=1))
            return 0 if out["all_ok"] else 1
        return V.main(["--close", str(p)])
    if cmd == "power_off":
        return run_mark(argv[1])
    if cmd == "power_off_reported":
        if len(argv) < 3:
            print("REFUSED: STOP: power_off_reported LEG1_RESULT PULLED_UTC (both required)")
            return 2
        return run_mark_reported(Path(argv[1]), argv[2])
    if cmd == "smoke":
        return run_leg(cfg, "2", None, smoke=True)
    if cmd == "leg":
        return run_leg(cfg, argv[1], Path(argv[2]) if len(argv) > 2 else None)
    if cmd == "resume":
        return resume(Path(argv[1]).resolve(), cfg)
    return finish(Path(argv[1]).resolve())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

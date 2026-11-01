"""R3 drift operating-characteristic rule (RC-R3-1) and the CM-off search. No board.

    python -m vlsi.r3.host.drift_oc search        # all options, CM-on + CM-off; the choice rule is CHOICE_ORDER

A gate is RUNNABLE iff P(PASS | true slope 0) >= 0.90 and P(PASS | |true slope| = 0.2) <= 0.05 by >= 10,000
simulations, worst case over the noise models (AR(1) and a moving-block bootstrap at each block length).
PASS = |OLS slope over the final window| <= 0.1 counts/h, or for the level rule |mean(final 60 min) -
mean(preceding 60 min)| <= 0.1 counts. A true slope is additive in either statistic, so one noise simulation
gives both probabilities. Tier: analysis of existing MEASURED-HW data (check D), loaded dev host, extrapolated;
every simulated series stitches noise seen over at most 27 s (CM-on) or 600 s (CM-off).
"""
from __future__ import annotations

import json
import sys
import time

import numpy as np
from scipy.signal import lfilter
from scipy.stats import norm

from vlsi.r3.host import drift_char as C

SEED = 4242
N_OC = 10_000
BATCH = 250
SETTLE, TRUE_BAD = 0.1, 0.2                         # counts/h (level rule: counts, over a 1 h separation)
P_PASS_MIN, P_FAIL_MAX = 0.90, 0.05                 # the in-leg re-check's bar, unchanged
P_JOINT_MIN = 0.95                                  # RC-R3-3 ruling: the full leg verdict's bar
PERIOD_S = 0.401                                    # check D's CM-on cadence + one sysmon read (drift_power)
WINDOWS_MIN = (60, 90, 120)
LEGS_H = (4.0, 5.0)
# Fixed before the search ran: the least departure from the acceptance criterion comes first.
CHOICE_ORDER = [("slope", w, d) for w in WINDOWS_MIN for d in LEGS_H] + [("level", 60, d) for d in LEGS_H]


def ar1_series(phi: float, sd: float, n: int, batch: int, rng) -> np.ndarray:
    """Stationary AR(1) with marginal SD sd."""
    e = rng.normal(0, sd * np.sqrt(1 - phi ** 2), (batch, n))
    return lfilter([1.0], [1.0, -phi], e, axis=1, zi=phi * rng.normal(0, sd, (batch, 1)))[0]


def mbb_series(segs: list[np.ndarray], block: int, n: int, batch: int, rng) -> np.ndarray | None:
    """n readouts stitched from within-segment blocks; None if no segment is that long."""
    use = [s for s in segs if len(s) >= block]
    if not use:
        return None
    pool = np.concatenate(use)
    edges = np.cumsum([0] + [len(s) for s in use])
    starts = np.concatenate([np.arange(a, b - block + 1) for a, b in zip(edges[:-1], edges[1:])])
    k = -(-n // block)
    idx = rng.choice(starts, (batch, k))[..., None] + np.arange(block)
    return pool[idx].reshape(batch, -1)[:, :n]


def slope_stat(y: np.ndarray, span_h: float) -> np.ndarray:
    """OLS slope per hour along the last axis, readouts equally spaced over span_h."""
    n = y.shape[-1]
    t = np.linspace(0, span_h, n)
    t = (t - t.mean()) / ((t - t.mean()) ** 2).sum()
    return y @ t


def level_stat(y: np.ndarray) -> np.ndarray:
    """mean(second half) - mean(first half): a true slope s adds s x half the span."""
    h = y.shape[-1] // 2
    return y[..., h:].mean(-1) - y[..., :h].mean(-1)


def oc_of_stats(x: np.ndarray) -> dict:
    p0 = float((np.abs(x) <= SETTLE).mean())
    bad = max(float((np.abs(x + TRUE_BAD) <= SETTLE).mean()), float((np.abs(x - TRUE_BAD) <= SETTLE).mean()))
    return {"p_pass_true_0": p0, "p_pass_true_0.2": bad, "stat_sd": float(x.std())}


def simulate_rule(gen, rule: str, window_min: int, period_s: float, n_sim: int = N_OC) -> dict | None:
    """gen(n, batch) -> (batch, n) noise; the statistic over the window (level: twice the 60-min window)."""
    span_h = (2 * window_min if rule == "level" else window_min) / 60
    n = int(span_h * 3600 / period_s)
    out = []
    for _ in range(-(-n_sim // BATCH)):
        y = gen(n, BATCH)
        if y is None:
            return None
        out.append(level_stat(y) if rule == "level" else slope_stat(y, span_h))
    return oc_of_stats(np.concatenate(out)[:n_sim])


def noise_models(segs: list[np.ndarray], blocks: tuple[int, ...], rng) -> dict:
    """Name -> gen(n, batch). segs: residuals at the readout spacing."""
    sd, phi = float(np.concatenate(segs).std()), max(C.lag1(segs), 0.0)
    gens = {"ar1": lambda n, b: ar1_series(phi, sd, n, b, rng)}
    for k in blocks:
        gens[f"mbb_{k}"] = (lambda k: lambda n, b: mbb_series(segs, k, n, b, rng))(k)
    return gens


def oc(segs: list[np.ndarray], blocks: tuple[int, ...], rule: str, window_min: int, period_s: float, rng, n_sim: int = N_OC) -> dict:
    """The OC of one rule under every noise model, and the worst case that decides RUNNABLE."""
    by, dropped = {}, []
    for name, gen in noise_models(segs, blocks, rng).items():
        r = simulate_rule(gen, rule, window_min, period_s, n_sim)
        if r is None:
            dropped.append(name)
        else:
            by[name] = r
    p0 = min(v["p_pass_true_0"] for v in by.values())
    p2 = max(v["p_pass_true_0.2"] for v in by.values())
    return {"rule": rule, "window_min": window_min, "n_sim_per_model": n_sim, "by_noise_model": by, "models_without_data": dropped, "worst_p_pass_true_0": p0,
            "worst_p_pass_true_0.2": p2, "worst_stat_sd": max(v["stat_sd"] for v in by.values()),
            "runnable": bool(p0 >= P_PASS_MIN and p2 <= P_FAIL_MAX and not dropped)}


def exp_window_slope(amp: float, tau_h: float, leg_h: float, window_min: int) -> float:
    """OLS slope over the final window of amp exp(-t / tau), t since programming."""
    t = np.linspace(leg_h - window_min / 60, leg_h, 2000)
    return float(np.polyfit(t, amp * np.exp(-t / tau_h), 1)[0])


def residual_transient(rec: dict, worst_sd: float, rule: str, window_min: int, leg_h: float) -> dict:
    """Reported only, never gates: P(PASS) if check D's fitted decay is still running in the final window.
    tau crosses reprograms in check D's data, so this is NOT a warm-up constant."""
    out = {}
    for name, tau_min in (("tau_fit", rec["exp_tau_min"]), ("tau_ci_low", rec["exp_tau_ci95_min"][0]), ("tau_ci_high", rec["exp_tau_ci95_min"][1])):
        tau = tau_min / 60
        if rule == "level":
            s = rec["exp_amplitude"] * (np.exp(-(leg_h - 0.5) / tau) - np.exp(-(leg_h - 1.5) / tau))
        else:
            s = exp_window_slope(rec["exp_amplitude"], tau, leg_h, window_min)
        out[name] = {"tau_min": tau_min, "window_statistic": float(s),
                     "p_pass_normal_approx": float(norm.cdf((SETTLE - s) / worst_sd) - norm.cdf((-SETTLE - s) / worst_sd))}
    return out


def residuals_at(segs: list[np.ndarray], capture_s: float, period_s: float) -> tuple[list[np.ndarray], int]:
    k = max(round(period_s / capture_s), 1)
    return [C.detrend(s)[::k] for s in segs], k


def search() -> int:
    if not C._clean():
        return 2
    d = C.load_check_d()
    drift = json.loads((C.REPO / "vlsi/reports/r3_check_d_t_drift_6698a72d47d453be.json").read_text())["b_drift"]
    rng = np.random.default_rng(SEED)
    on, k_on = residuals_at(d["on_segs"], d["on_period_s"], PERIOD_S)
    off, k_off = residuals_at(d["off_segs"], d["off_period_s"], PERIOD_S)
    out = {"check": "r3_drift_oc_search", "tier": "analysis of existing MEASURED-HW data (check D), loaded dev host; simulation, extrapolated to the window; no board",
           **C._stamp(), "rule": __doc__.split("\n\n")[1], "period_s": PERIOD_S, "seed": SEED, "decimation": {"cm_on": k_on, "cm_off": k_off},
           "limit": "Noise above 27 s (CM-on) and 600 s (CM-off) is NOT observed and each boot's quadratic is removed: every probability here is optimistic about slow noise. The in-leg re-check is what tests it.",
           "choice_rule": "CM-off: the first RUNNABLE entry of choice_order; the window and leg length add no OC difference beyond the window itself, so the shorter leg comes first",
           "choice_order": [list(c) for c in CHOICE_ORDER]}
    # CM-on: the unchanged 60-min rule
    out["cm_on_60"] = oc(on, C.BLOCKS["on"], "slope", 60, PERIOD_S, rng)
    # CM-off (i) and (ii)
    sims = {("slope", w): oc(off, C.BLOCKS["off"], "slope", w, PERIOD_S, rng) for w in WINDOWS_MIN}
    sims[("level", 60)] = oc(off, C.BLOCKS["off"], "level", 60, PERIOD_S, rng)
    rec = drift["cm_off_across_session_1min_sub_blocks"]
    opts = []
    for rule, w, leg in CHOICE_ORDER:
        s = sims[(rule, w)]
        opts.append({"option": "(ii) level" if rule == "level" else "(i) slope", "rule": rule, "window_min": w, "leg_h": leg, "runnable": s["runnable"],
                     "worst_p_pass_true_0": s["worst_p_pass_true_0"], "worst_p_pass_true_0.2": s["worst_p_pass_true_0.2"],
                     "worst_stat_sd": s["worst_stat_sd"], "residual_transient_reported": residual_transient(rec, s["worst_stat_sd"], rule, w, leg)})
    out["cm_off_options"] = opts
    out["cm_off_sims"] = {f"{r}_{w}": v for (r, w), v in sims.items()}
    # (iii) readout changes
    fast = oc(residuals_at(d["off_segs"], d["off_period_s"], d["off_period_s"])[0], C.BLOCKS["off"], "slope", 60, d["off_period_s"], rng)
    out["cm_off_readout_changes_iii"] = {
        "faster_cadence_0.107s": {"oc": fast, "why_it_might_help": "more readouts average the white part of the noise",
                                  "eligible": False, "why_not": "leg 1 and leg 2 must share one cadence, and the correlated part does not average down"},
        "longer_or_repeated_bursts": {"evaluated": False, "why_it_might_help": "averages within-readout noise only; the excess over white comes from noise correlated over 7-100 s, which does not change within a readout. Check D has only 20 ms CM-off bursts, so a burst-length effect cannot be estimated from it",
                                      "eligible": False, "why_not": "no data; only a board run could show it"},
        "regress_on_die_temperature": {"evaluated": False, "why_it_might_help": "if the slow noise is thermal, a temperature covariate removes it",
                                       "eligible": False, "why_not": "check D recorded no sysmon in the calibration session, and adjusting by temperature would change what the acceptance slope measures"}}
    # reported only: does CM-off's slow noise, if CM-on has it too and cannot show it in 27 s, break CM-on's 60-min gate?
    v = sims[("slope", 60)]
    excess2 = max(v["worst_stat_sd"] ** 2 - v["by_noise_model"]["mbb_1"]["stat_sd"] ** 2, 0.0)
    sd = float(np.sqrt(out["cm_on_60"]["worst_stat_sd"] ** 2 + excess2))
    out["cm_on_60_sensitivity_reported"] = {"note": "CM-on's own data cannot show noise above 27 s. If it carries CM-off's measured excess over white, normal approximation:",
                                            "stat_sd": sd, "p_pass_true_0": float(2 * norm.cdf(SETTLE / sd) - 1),
                                            "p_pass_true_0.2": float(norm.cdf((SETTLE - TRUE_BAD) / sd) - norm.cdf((-SETTLE - TRUE_BAD) / sd))}
    pick = next((o for o in opts if o["runnable"]), None)
    out["cm_off_choice"] = pick and {k: pick[k] for k in ("rule", "window_min", "leg_h")}
    p = C.RESULTS / f"{out['git_sha'][:7]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_drift_oc_search.json"
    p.write_text(json.dumps(out, indent=1) + "\n", newline="\n")
    print(C.D._rel(p))
    print(f"CM-on 60: p0 {out['cm_on_60']['worst_p_pass_true_0']:.4f} p.2 {out['cm_on_60']['worst_p_pass_true_0.2']:.4f} runnable {out['cm_on_60']['runnable']}; if slow noise as CM-off:", out["cm_on_60_sensitivity_reported"])
    for o in opts:
        print(o["rule"], o["window_min"], o["leg_h"], f"p0 {o['worst_p_pass_true_0']:.4f} p.2 {o['worst_p_pass_true_0.2']:.4f} sd {o['worst_stat_sd']:.4f} runnable {o['runnable']}",
              {k: round(v["p_pass_normal_approx"], 3) for k, v in o["residual_transient_reported"].items()})
    print("0.107 s:", fast["worst_p_pass_true_0"], fast["worst_p_pass_true_0.2"], "choice", out["cm_off_choice"])
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["search"]:
        return search()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

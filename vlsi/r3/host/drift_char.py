"""R3 drift / warm-up characterisation: sysmon at the readouts, and the power check that gates the board run.

    python -m vlsi.r3.host.drift_char sysmon_dry [N=10]   # board lock; JTAG sysmon reads only, nothing programmed
    python -m vlsi.r3.host.drift_char power               # no board: is a 60-min slope resolvable?

Tiers: sysmon_dry MEASURED-HW, loaded dev host; power analysis of existing MEASURED-HW data (check D's record),
extrapolated. Every output is stamped git_sha == HEAD + batch_nonce and needs a committed tree.
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import time

import numpy as np

from vlsi.r3.host import check_d_t_drift as A
from vlsi.r3.host import cm_check_d as D
from vlsi.r3.host import cm_model

REPO = D.REPO
RESULTS = D.RESULTS
SEED, N_SIM = 4242, 2000
SLOPE_HW_MAX, SETTLE, CI_LIM = 0.05, 0.1, 0.2      # counts/h: RETIRED by RC-R3-1, kept to reproduce the committed reports; the live rule is drift_oc
DELTA_SPREAD_MAX = 0.03                            # counts per unit E[m|T]
WINDOW_S = 3600.0
BLOCKS = {"on": (1, 4, 16), "off": (1, 16, 64, 256, 1024)}   # windows: the capture limits how long a block can be


def _stamp() -> dict:
    return {"git_sha": D.head_sha(), "batch_nonce": os.environ.get("ZT_BATCH_NONCE") or secrets.token_hex(8)}


def write_result(out: dict, kind: str, where=None):
    """out already carries its stamp, so a failed stamp raised before this: nothing is written (RC-R3-8)."""
    p = (where or RESULTS) / f"{out['git_sha'][:7]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_{kind}.json"
    p.write_text(json.dumps(out, indent=1, default=str) + "\n", newline="\n")
    return p


def _clean() -> bool:
    if D._git("status", "--porcelain", "--untracked-files=no"):
        print("REFUSED: tracked files modified; the stamp needs a committed tree")
        return False
    return True


def env_read(sm) -> dict:
    """One sysmon sample for a readout record; a failed read is a recorded gap, never an abort."""
    t0 = time.perf_counter()
    try:
        _, temp, vcc = sm.read()
        return {"temp_c": temp, "vccint_v": vcc, "read_s": time.perf_counter() - t0}
    except Exception as exc:                       # noqa: BLE001 -- a lost read is a gap
        return {"temp_c": None, "vccint_v": None, "read_s": time.perf_counter() - t0, "error": f"{type(exc).__name__}: {exc}"}


def readout(b, sm, burst_s: float) -> dict:
    """One readout of a leg: a ring burst, then sysmon with the workload off (Phase A: polling during ops disturbs B0)."""
    w = D.burst(b, burst_s)
    return {"window": w, "env": env_read(sm)}


def sysmon_dry(n: int) -> int:
    """n sysmon samples, no gate. The board is not programmed and the host link is not opened."""
    from vlsi.r3.host.cm_check_c import LOCK
    from vlsi.r3.host.regime_char import Sysmon
    if not _clean():
        return 2
    if not LOCK.exists() or json.loads(LOCK.read_text()).get("owner") != os.environ.get("ZT_BOARD_LOCK_OWNER"):
        print(f"REFUSED: {LOCK} must exist and be held by ZT_BOARD_LOCK_OWNER")
        return 2
    sm = Sysmon()
    try:
        s = [{"i": i, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **env_read(sm)} for i in range(n)]
    finally:
        sm.close()
    good = [x for x in s if x["temp_c"] is not None]
    out = {"check": "r3_drift_sysmon_dry", "tier": "MEASURED-HW, loaded dev host; dry read, no gate", **_stamp(), "samples": s, "n_good": len(good),
           "read_s_median": float(np.median([x["read_s"] for x in s])), "read_s_max": max(x["read_s"] for x in s)}
    p = RESULTS / f"{out['git_sha'][:7]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_drift_sysmon_dry.json"
    p.write_text(json.dumps(out, indent=1) + "\n", newline="\n")
    print(D._rel(p))
    for x in s:
        print(x["i"], x["utc"], x["temp_c"], x["vccint_v"], round(x["read_s"], 3), x.get("error", ""))
    return 0 if len(good) == n else 1


# --------------------------------------------------------------------------- power check (pure part)
def ols_slope_hw(sd: float, n: int, span_h: float) -> float:
    """95% half-width of an OLS slope (per hour) over n equally spaced white readouts."""
    t = np.linspace(0, span_h, n)
    return float(1.96 * sd / np.sqrt(((t - t.mean()) ** 2).sum()))


def detrend(x: np.ndarray, deg: int = 2) -> np.ndarray:
    """The boot's own transient is not noise: a per-boot polynomial comes out before noise is measured."""
    i = np.arange(len(x))
    return x - np.polyval(np.polyfit(i, x, deg), i)


def lag1(segs: list[np.ndarray]) -> float:
    a = np.concatenate([s[:-1] for s in segs])
    b = np.concatenate([s[1:] for s in segs])
    return float(a @ b / np.sqrt((a @ a) * (b @ b)))


def mbb_slope_hw(segs: list[np.ndarray], n: int, span_h: float, block: int, rng, n_sim: int = N_SIM) -> float:
    """Moving-block bootstrap: stitch n readouts from within-boot blocks, fit the OLS slope; 95% half-width."""
    t = np.linspace(0, span_h, n)
    t = (t - t.mean()) / ((t - t.mean()) ** 2).sum()
    usable = [s for s in segs if len(s) >= block]
    k = -(-n // block)
    out = np.empty(n_sim)
    for j in range(n_sim):
        ss = rng.integers(0, len(usable), k)
        y = np.concatenate([usable[q][st:st + block] for q, st in ((q, rng.integers(0, len(usable[q]) - block + 1)) for q in ss)])[:n]
        out[j] = t @ y
    lo, hi = np.percentile(out, [2.5, 97.5])
    return float((hi - lo) / 2)


def settle_probs(hw: float) -> dict:
    """P(SETTLES) at a true slope: |slope| <= 0.1 and the CI wholly inside +-0.2, slope ~ N(true, (hw/1.96)^2)."""
    r = np.random.default_rng(SEED)
    out = {}
    for true in (0.0, 0.1, 0.2, 0.3):
        s = np.abs(r.normal(true, hw / 1.96, 200_000))
        out[str(true)] = float(((s <= SETTLE) & (s + hw <= CI_LIM)).mean())
    return out


def spread_null(hw_hour: float, step: float = 0.0, runs: int = 20000) -> float:
    """P(max - min of three hourly delta estimates > the bound); `step` planted between the 2nd and 3rd hour."""
    r = np.random.default_rng(SEED)
    d = r.normal(0, hw_hour / 1.96, (runs, 3))
    d[:, 2] += step
    return float((np.ptp(d, axis=1) > DELTA_SPREAD_MAX).mean())


def mode_power(segs: list[np.ndarray], capture_s: float, period_s: float, modes: tuple[int, ...], rng, n_sim: int = N_SIM) -> dict:
    """segs are spaced capture_s apart; a leg reads every period_s, so the noise is taken at that spacing."""
    n = int(WINDOW_S / period_s)
    k = max(round(period_s / capture_s), 1)
    res = [detrend(s)[::k] for s in segs]
    sd = float(np.concatenate(res).std())
    phi = lag1(res)
    white = ols_slope_hw(sd, n, 1.0)
    ar1 = white * np.sqrt((1 + max(phi, 0.0)) / (1 - max(phi, 0.0)))
    mbb = {str(b): mbb_slope_hw(res, n, 1.0, b, rng, n_sim) for b in modes}
    hw = max([ar1, *mbb.values()])
    return {"readouts_per_hour": n, "period_s": period_s, "capture_s": capture_s, "decimation": k, "window_sd": sd, "lag1": phi, "n_windows_measured": int(sum(map(len, segs))),
            "longest_contiguous_s_measured": max(map(len, segs)) * capture_s, "hw_white": white, "hw_ar1": float(ar1),
            "hw_mbb_by_block_windows": mbb, "hw": float(hw), "settles_prob_by_true_slope": settle_probs(hw), "runnable": bool(hw <= SLOPE_HW_MAX)}


def load_check_d() -> dict:
    recs = [json.loads(ln) for ln in A.RAW.read_text().splitlines()]
    bs = [r for r in recs if r["kind"] == "con_boot"]
    em = {k: float(v) for k, v in cm_model.em_table()["e_m_given_t"].items()}
    on_segs, ops, on_windows = [], [], []
    for z in bs:
        r = D.ops_of(z["windows"], True, 2)
        on_segs.append(np.array([np.mean([o["b0"] for o in w]) for w in r["by_window"]]))
        ops.append([(o["b0"], em[str(o["t"])]) for o in r["ops"]])
        on_windows.extend(r["by_window"])
    cal = json.loads(A.CAL.read_text())
    off_segs = [np.array([np.mean(w["b0"][1:-2]) for w in b["windows"] if w["ok"]]) for b in cal["boots"]]
    return {"on_segs": on_segs, "off_segs": off_segs, "ops": ops, "on_windows": on_windows,
            "on_period_s": float(np.mean([z["wall_s"] / len(z["windows"]) for z in bs])),
            "off_period_s": float(np.mean([600.0 / len(b["windows"]) for b in cal["boots"]]))}


def delta_power(ops: list[list[tuple]], readouts_per_hour: int) -> dict:
    """Hourly delta from all kept ops of an hour (61 per readout): SE from check D's within-boot scatter."""
    b, e, rss, sxx, n = [], [], 0.0, 0.0, 0
    for per in ops:
        y, x = np.array(per, float).T
        xc, yc = x - x.mean(), y - y.mean()
        bk = xc @ yc / (xc @ xc)
        b.append(bk)
        rss += float(((yc - bk * xc) ** 2).sum())
        sxx += float(xc @ xc)
        n += len(y)
    sd2 = rss / (n - 2 * len(ops))
    n_hour = readouts_per_hour * 61
    hw = float(1.96 * np.sqrt(sd2 / (sxx / n * n_hour)))
    return {"ops_per_hour": n_hour, "resid_sd": float(np.sqrt(sd2)), "x_var": sxx / n, "hw_per_hour_estimate": hw,
            "hw_pooled_3h": hw / np.sqrt(3), "detectable_change_between_two_hours_80pct": (1.96 + 0.84) * np.sqrt(2) * hw / 1.96,
            "unit": "counts per unit E[m|T] (M2's delta). In counts per T multiply by 0.63 (M1 slope / M2 delta, check D)",
            "p_spread_over_bound_if_stable": spread_null(hw), "p_spread_over_bound_if_step_0.06": spread_null(hw, 0.06),
            "bound": DELTA_SPREAD_MAX, "bound_justified": bool(spread_null(hw) <= 0.01 and spread_null(hw, 0.06) >= 0.99),
            "boot_scatter_vs_sampling": "check D: Cochran p 0.36 over 24 boots, no excess between-boot delta scatter (r3_check_d_t_drift)"}


def power() -> int:
    if not _clean():
        return 2
    d = load_check_d()
    rng = np.random.default_rng(SEED)
    # sysmon at every readout lengthens the cadence by its measured read time, recorded by the dry read
    dry = sorted(RESULTS.glob("*_drift_sysmon_dry.json"))
    read_s = json.loads(dry[-1].read_text())["read_s_median"] if dry else None
    if read_s is None:
        print("REFUSED: no sysmon dry read yet")
        return 2
    cad = d["on_period_s"]
    out = {"check": "r3_drift_power", "tier": "analysis of existing MEASURED-HW data (check D), extrapolated to one hour; loaded dev host", **_stamp(),
           "source": D._rel(A.RAW), "gate": {"slope_hw_max_counts_per_h": SLOPE_HW_MAX, "span_min": 60, "status": "RETIRED by RC-R3-1: this file's runnable is not a live verdict; see drift_oc"},
           "cadence": {"check_d_cm_on_period_s": cad, "sysmon_read_s": read_s, "planned_period_s": cad + read_s,
                       "burst_s": 0.25, "basis": "both legs run check D's CM-on cadence (identical readout); the planned period adds one sysmon read per readout"},
           "limit": "CM-on is observed for 27 s per boot and CM-off for 600 s per boot, so noise at the ~1 h scale that an hour's slope is most sensitive to is NOT observed; a per-boot quadratic is removed. These half-widths are lower bounds on any such noise."}
    modes = {"cm_on": (d["on_segs"], d["on_period_s"], "on"), "cm_off": (d["off_segs"], d["off_period_s"], "off")}
    out["at_planned_cadence"] = {k: mode_power(s, c, cad + read_s, BLOCKS[b], rng) for k, (s, c, b) in modes.items()}
    out["at_check_d_cadence_no_sysmon_info"] = {k: mode_power(s, c, cad, BLOCKS[b], rng) for k, (s, c, b) in modes.items()}
    out["cm_off_at_its_capture_cadence_info"] = mode_power(d["off_segs"], d["off_period_s"], d["off_period_s"], BLOCKS["off"], rng)
    n = out["at_planned_cadence"]["cm_on"]["readouts_per_hour"]
    out["delta"] = delta_power(d["ops"], n)
    out["runnable"] = all(v["runnable"] for v in out["at_planned_cadence"].values())
    p = RESULTS / f"{out['git_sha'][:7]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_drift_power.json"
    p.write_text(json.dumps(out, indent=1) + "\n", newline="\n")
    print(D._rel(p))
    print(json.dumps({k: v for k, v in out.items() if k in ("runnable", "cadence", "at_planned_cadence", "at_check_d_cadence_no_sysmon_info", "delta")}, indent=1))
    return 0 if out["runnable"] else 1


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "sysmon_dry":
        return sysmon_dry(int(argv[1]) if len(argv) > 1 else 10)
    if cmd == "power":
        return power()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

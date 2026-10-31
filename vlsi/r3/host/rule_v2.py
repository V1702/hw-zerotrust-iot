"""R3 detector rule v2 (config/r3_detector_rule.json): calibrate, fit, evaluate, gate.

    python -m vlsi.r3.host.rule_v2 calibrate [BOOTS=6] [SECS=600]   # prod bit, UNCAL, benign
    python -m vlsi.r3.host.rule_v2 fit <calibration json>          # offline, rewrites the fit

A-R3-5: after the CM-off boots, in the same session, one more fresh boot captures >= 32,768 benign
CM-on ops through the QUARANTINED capture path (uncalibrated, output closed; cm_model.capture) and
fits the CM-on centre c_on = mean B0 (con_fit). The CI half-width must be <= 0.15 counts (more ops
are captured until it is, never a wider bound); every T bin's residual must be within +-0.5 counts,
else the calibration STOPS (no con_q, nothing registrable).

The held-out benign gate is vlsi/r3/host/r3_gate.py (config/r3_benign_gate.json).

The procedure is the one pre-registered in config/r3_detector_rule.json; this file is its code.
Tier: MEASURED-HW, loaded dev host. No attack data enters.
"""
from __future__ import annotations

import hashlib
import json
import math
import statistics
import struct
import sys
import time
from pathlib import Path

import numpy as np
from scipy.stats import beta

from vlsi.r3.host import cm_model, cm_shift, hw_stages, r3_hw, r3_ref
from vlsi.r3.host.freeze_runs import frozen_window

RULE = json.loads((hw_stages.REPO / "config" / "r3_detector_rule.json").read_text())
W, N, Q = (RULE["detector_structure"][k] for k in ("W", "n", "Q"))
N_DAY = RULE["requirement"]["ops_per_24h"]
BUDGET = 0.5                                   # per 24 h, each of ALARM and DEGRADED
REPORTS = hw_stages.REPO / "vlsi" / "reports"
PROD = hw_stages.BUILD / "r3_prod.bit"
# A-R3-5 (user 2026-10-28), pre-registered in config/r3_amendments.json and config/r3_cm_check_c.json
CON_MIN_OPS, CON_STEP, CON_MAX_OPS = 32768, 16384, 262144
CON_HALF_MAX, CON_RESID_MAX, CON_WARMUP, CON_BINS, CON_SEED = 0.15, 0.5, 64, 5, 21299


# --------------------------------------------------------------------------- rule (pure)
def replay(b0: list[int], median: int, thr: int) -> tuple[int | None, int | None]:
    """detector_r3.sv over one block from clean history: (op index of ALARM, of margin_q)."""
    hist, wpos, mwin, alarm, mq = [], 0, 0, None, None
    for i, v in enumerate(b0):
        r1 = abs(v - median) > thr
        hist = (hist + [r1])[-W:]
        pc = sum(hist)
        r2 = pc >= N
        if r1 and r2 and alarm is None:
            alarm = i
        if wpos + 1 >= W:
            wpos = 0
            if pc and not r2:
                mwin += 1
                if mwin >= Q and mq is None:
                    mq = i
            else:
                mwin = 0
        else:
            wpos += 1
    return alarm, mq


def sigma_hat(mad: int) -> float:
    return max(math.sqrt((1.4826 * mad) ** 2 + 1 / 12), 1.0)


def cp_upper(k: int, n: int) -> float:
    return 1.0 if k >= n else float(beta.ppf(0.975, k + 1, n - k))


def lam_a(p: float, d: float) -> float:
    return N_DAY * d * math.comb(W - 1, N - 1) * p ** N


def lam_m(p: float, d: float) -> float:
    return N_DAY / W * d * (1 - (1 - p) ** W) ** Q


def replay_blocks(blk: np.ndarray, median: int, thr: int) -> tuple[np.ndarray, np.ndarray]:
    """`replay` over every 64-op row at once: first ALARM / margin_q op index per row, -1 if none."""
    r1 = np.abs(blk - median) > thr
    cs = np.concatenate([np.zeros((len(blk), 1), int), np.cumsum(r1, axis=1)], axis=1)
    pc = cs[:, 1:] - cs[:, np.maximum(np.arange(blk.shape[1]) + 1 - W, 0)]
    both = r1 & (pc >= N)
    alarm = np.where(both.any(axis=1), both.argmax(axis=1), -1)
    ends = np.arange(W - 1, blk.shape[1], W)
    mw = (pc[:, ends] > 0) & (pc[:, ends] < N)
    run = np.ones((len(blk), len(ends) - Q + 1), bool)
    for j in range(Q):
        run &= mw[:, j:j + len(ends) - Q + 1]
    mq = np.where(run.any(axis=1), ends[Q - 1 + run.argmax(axis=1)], -1)
    return alarm, mq


def dependence(blk: np.ndarray, median: int, t: int) -> dict:
    """Observed vs independence-predicted rung-2 and margin events over clean-history blocks."""
    p = float((np.abs(blk - median) > t).mean())
    a, m = replay_blocks(blk, median, t)
    nb, L = blk.shape
    pred_a = nb * sum(math.comb(min(i, W - 1), N - 1) for i in range(L)) * p ** N
    pred_m = nb * (L // W - Q + 1) * (1 - (1 - p) ** W) ** Q
    return {"t": t, "p": p, "obs_a": int((a >= 0).sum()), "pred_a": pred_a,
            "obs_m": int((m >= 0).sum()), "pred_m": pred_m}


def round_stats(recs: list[dict]) -> dict:
    """Exact integer per-round sums of one clean window (CM off): n, sum/sumsq of x[r] and of B0."""
    return {"n": len(recs), "sx": [sum(e["x"][r] for e in recs) for r in range(14)],
            "sxx": [sum(e["x"][r] ** 2 for e in recs) for r in range(14)],
            "sb": sum(e["b0"] for e in recs), "sbb": sum(e["b0"] ** 2 for e in recs)}


def add_stats(a: dict | None, b: dict) -> dict:
    if a is None:
        return b
    return {"n": a["n"] + b["n"], "sx": [u + v for u, v in zip(a["sx"], b["sx"])],
            "sxx": [u + v for u, v in zip(a["sxx"], b["sxx"])], "sb": a["sb"] + b["sb"], "sbb": a["sbb"] + b["sbb"]}


def cm_scale(boots: list[dict]) -> dict:
    """A-R3-3b (config/r3_amendments.json): sigma_e^2 = mean over the 14 rounds of the per-round
    population variance / 2, sigma_real^2 = max(0, var(B0) - 2 sigma_e^2), each within a boot
    (centred on that boot's mean), then op-weighted over boots. Benign CM-off data only."""
    rows = []
    for bt in boots:
        st = bt["round_stats"]
        n = st["n"]
        var_r = [xx / n - (x / n) ** 2 for x, xx in zip(st["sx"], st["sxx"])]
        se2 = sum(var_r) / 14 / 2
        var_b0 = st["sbb"] / n - (st["sb"] / n) ** 2
        rows.append({"n": n, "sigma_e2": se2, "var_b0": var_b0, "sigma_real2": max(0.0, var_b0 - 2 * se2)})
    tot = sum(r["n"] for r in rows)
    se2 = sum(r["n"] * r["sigma_e2"] for r in rows) / tot
    sr2 = sum(r["n"] * r["sigma_real2"] for r in rows) / tot
    q = lambda v: min(0xFFFF, max(1, round(v * 256)))
    return {"per_boot": rows, "sigma_e2": se2, "sigma_real2": sr2, "se2_q": q(se2), "sr2_q": q(sr2)}


def fit(cal: dict) -> dict:
    boots = [[w for w in bt["windows"] if w["ok"]] for bt in cal["boots"]]
    blk = np.array([w["b0"] for bt in boots for w in bt], dtype=np.int64)
    allv = blk.ravel().tolist()
    med = int(statistics.median_low(allv))
    mad = int(statistics.median_low([abs(v - med) for v in allv]))
    sh = sigma_hat(mad)
    per_boot = [[v for w in bt for v in w["b0"]] for bt in boots]

    def p_worst(t: int) -> float:
        return max(cp_upper(sum(abs(v - med) > t for v in vs), len(vs)) for vs in per_boot)

    deps = [dependence(blk, med, t) for t in range(0, 4 * W)]
    da = [d["obs_a"] / d["pred_a"] for d in deps if d["pred_a"] >= 5]
    dm = [d["obs_m"] / d["pred_m"] for d in deps if d["pred_m"] >= 5]
    d_a, d_m = (max(da) if da else 10.0), (max(dm) if dm else 10.0)
    table, thr = [], None
    for t in range(math.ceil(4 * sh), 4 * W):
        p = p_worst(t)
        row = {"t": t, "p_worst_ub95": p, "lambda_a_per_24h": lam_a(p, d_a), "lambda_m_per_24h": lam_m(p, d_m)}
        table.append(row)
        if row["lambda_a_per_24h"] <= BUDGET and row["lambda_m_per_24h"] <= BUDGET:
            thr = t
            break
    assert thr is not None, "no threshold meets the budget below 4*W LSB"
    power = {}
    for kind, idx in (("alarm", 0), ("degraded", 1)):
        power[kind] = {"min_shift_lsb": None, "best_fraction_within_48_ops": 0.0}   # None: never reaches 95 %
        for delta in range(1, 8 * thr):
            first = [replay_blocks(blk + sgn * delta, med, thr)[idx] for sgn in (1, -1)]
            hit = min(float(((f >= 0) & (f < 48)).mean()) for f in first)
            power[kind]["best_fraction_within_48_ops"] = max(hit, power[kind]["best_fraction_within_48_ops"])
            if hit >= 0.95:
                power[kind] = {"min_shift_lsb": delta, "fraction_within_48_ops": hit}
                break
    calib = {"median": med, "mad": 1, "k1": thr, "w": W, "n": N, "q": Q}
    cm = cm_scale(cal["boots"]) if all("round_stats" in bt for bt in cal["boots"]) else None
    if cm:
        calib |= {"se2_q": cm["se2_q"], "sr2_q": cm["sr2_q"]}
    return {"median": med, "mad_measured": mad, "sigma_hat": sh, "sample_sd": statistics.pstdev(allv),
            "boot_medians": [statistics.median_low(vs) for vs in per_boot], "n_ops": len(allv),
            "n_blocks": len(blk), "D_A": d_a, "D_M": d_m, "dependence": deps, "threshold_table": table,
            "thr": thr, "k_sigma_units": thr / sh, "detection_power": power,
            "cm_scale": cm, "calib": calib}


def con_fit(ops: list[dict], seed: int = CON_SEED) -> dict:
    """c_on from benign CM-on ops (after the warm-up): mean B0, its widest block-bootstrap 95% CI,
    and the residual mean shift per T bin (cm_model quantile bins). PASS iff half-width <= 0.15
    and every |residual| <= 0.5 counts."""
    b0 = np.array([o["b0"] for o in ops], dtype=float)
    ts = [o["t"] for o in ops]
    ci = cm_shift.mean_ci(b0, np.random.default_rng(seed))
    bins = []
    for idx in cm_model.bins_by_t(ts, CON_BINS):
        if idx:
            t = [ts[i] for i in idx]
            bins.append({"t_range": [min(t), max(t)], "n": len(idx), "residual": float(b0[idx].mean() - ci["mean"])})
    worst = max(abs(b["residual"]) for b in bins)
    return {"n_ops": len(b0), "c_on": ci["mean"], "con_q": round(256 * ci["mean"]), "ci": ci,
            "residual_by_t_bin": bins, "worst_bin_residual": worst,
            "half_width_ok": ci["half_width"] <= CON_HALF_MAX, "residual_ok": worst <= CON_RESID_MAX,
            "bounds": {"half_width_max": CON_HALF_MAX, "residual_max": CON_RESID_MAX}}


# --------------------------------------------------------------------------- board
def con_capture(R, seed: int = CON_SEED) -> dict:
    """Fresh prod boot -> UNCAL -> VERDICT QUARANTINED (CM on, never calibrated, output closed);
    single-op benign CM-on capture until the c_on CI half-width bound is met (or the cap)."""
    R.boot(PROD, R.helper)
    b = R.board
    assert b.status().state == "UNCAL"
    b.diag(True)
    a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_QUARANTINED]))
    assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a
    b.wait_state("QUARANTINED", 2.0)
    st = b.status()
    assert st.cm and not st.calibrated and not st.out_open, st.raw
    b.set_workload(False)
    import random
    rng, last = random.Random(seed), [None]
    ops = cm_model.capture(b, CON_WARMUP + CON_MIN_OPS, rng, last)
    f = con_fit(ops[CON_WARMUP:])
    while not f["half_width_ok"] and len(ops) - CON_WARMUP < CON_MAX_OPS:
        ops += cm_model.capture(b, CON_STEP, rng, last)
        f = con_fit(ops[CON_WARMUP:])
    st2 = b.status()
    f["guard"] = {"state_after": st2.state, "cm": st2.cm, "calibrated": st2.calibrated, "out_open": st2.out_open,
                  "all_t_positive_frac": sum(o["t"] > 0 for o in ops[CON_WARMUP:]) / (len(ops) - CON_WARMUP),
                  "never_both_or_margin": not any(o["both"] or o["margin_q"] for o in ops)}
    f["pass"] = bool(f["half_width_ok"] and f["residual_ok"] and st2.state == "QUARANTINED"
                     and not st2.calibrated and not st2.out_open and f["guard"]["never_both_or_margin"])
    b.diag(False)
    f["ops"] = [{"b0": o["b0"], "t": o["t"], "seq": o["seq"]} for o in ops]
    return f


def window_ok(rec: list[dict]) -> bool:
    return len(rec) == 64 and all(
        e["mask"] == 0x3FFF and e["nx"] == 14 and 0xFFFF not in e["x"] and e["b0"] == sum(e["x"]) for e in rec)


def capture_off(R, boots: int, secs: float, out: dict) -> None:
    """The CM-off capture: fresh UNCAL boots, workload bursts with no host traffic, the freeze ring."""
    for i in range(boots):
        R.boot(PROD, R.helper)
        b = R.board
        assert b.status().state == "UNCAL"
        b.diag(True)                            # the freeze ring reads only after an authenticated DIAG
        wins, stats, t0 = [], None, time.perf_counter()
        while time.perf_counter() - t0 < secs:
            b.set_workload(True)
            time.sleep(0.02)
            b.set_workload(False)
            time.sleep(0.005)
            rec = frozen_window(b)["window"]
            ok = window_ok(rec)
            wins.append({"ok": ok, "seq0": rec[0]["seq"] if rec else None, "b0": [e["b0"] for e in rec]})
            if ok:
                stats = add_stats(stats, round_stats(rec))
        bad = sum(not w["ok"] for w in wins)
        out["boots"].append({"boot": i, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                             "windows": wins, "bad_windows": bad, "round_stats": stats})
        print(f"boot {i}: {len(wins)} windows, {bad} bad", flush=True)


def calibrate(boots: int, secs: float) -> int:
    sha = hashlib.sha256(PROD.read_bytes()).hexdigest()
    R = hw_stages.Run(REPORTS / "r3_rule_v2_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    hw_stages.enrolment(R)
    out = {"rule": "v2", "tier": "MEASURED-HW, loaded dev host", "board_serial": hw_stages.BOARD_SERIAL,
           "bitstream": "vlsi/r3/build/r3_prod.bit", "bitstream_sha256": sha, "attack_data_used": False,
           "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "boots": []}
    capture_off(R, boots, secs, out)
    out["con"] = con_capture(R)                 # A-R3-5, same session, after the CM-off boots
    print(f"c_on {out['con']['c_on']:.4f} (n {out['con']['n_ops']}, half-width {out['con']['ci']['half_width']:.4f}, "
          f"worst bin residual {out['con']['worst_bin_residual']:.4f}): {'PASS' if out['con']['pass'] else 'STOP'}", flush=True)
    R.board.close()
    out["fit"] = fit(out)
    if out["con"]["pass"]:
        out["fit"]["calib"]["con_q"] = out["con"]["con_q"]
    else:                                       # pre-registered STOP: no c_on, nothing registrable
        out["con_stop"] = "c_on bound not met (half-width or a T-bin residual): STOP and report, nothing tuned"
    path = REPORTS / f"r3_rule_v2_calibration_{sha[:16]}.json"
    out |= out["fit"]["calib"]                 # top-level median/mad/k1/w/n/q, as the registry loads
    path.write_text(json.dumps(out))
    f = out["fit"]
    print(f"wrote {path.relative_to(hw_stages.REPO)}: median {f['median']} MAD {f['mad_measured']} "
          f"sigma_hat {f['sigma_hat']:.3f} thr {f['thr']} (k {f['k_sigma_units']:.2f}) D_A {f['D_A']:.2f} "
          f"D_M {f['D_M']:.2f} power {f['detection_power']} boot medians {f['boot_medians']} "
          f"sigma_e2 {f['cm_scale']['sigma_e2']:.4f} sigma_real2 {f['cm_scale']['sigma_real2']:.4f} "
          f"(Q8.8 {f['calib']['se2_q']} / {f['calib']['sr2_q']})")
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "calibrate":
        return calibrate(int(argv[1]) if len(argv) > 1 else 6, float(argv[2]) if len(argv) > 2 else 600.0)
    if cmd == "fit":
        p = Path(argv[1])
        d = json.loads(p.read_text())
        d["fit"] = fit(d)
        p.write_text(json.dumps(d | d["fit"]["calib"]))
        print({k: d["fit"][k] for k in ("median", "thr", "D_A", "D_M", "detection_power")})
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

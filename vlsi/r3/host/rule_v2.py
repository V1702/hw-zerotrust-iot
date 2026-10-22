"""R3 detector rule v2 (config/r3_detector_rule.json): calibrate, fit, evaluate, gate.

    python -m vlsi.r3.host.rule_v2 calibrate [BOOTS=6] [SECS=600]   # DIAG bit, UNCAL, benign
    python -m vlsi.r3.host.rule_v2 fit <calibration json>          # offline, rewrites the fit
    python -m vlsi.r3.host.rule_v2 evaluate <HOURS>                # held-out session, TRUSTED
    python -m vlsi.r3.host.rule_v2 gate                            # sum the held-out sessions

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
from scipy.stats import beta, chi2

from vlsi.r3.host import hw_stages, r3_hw, r3_ref
from vlsi.r3.host.freeze_runs import CLK_HZ, frozen_window

RULE = json.loads((hw_stages.REPO / "config" / "r3_detector_rule.json").read_text())
W, N, Q = (RULE["detector_structure"][k] for k in ("W", "n", "Q"))
N_DAY = RULE["requirement"]["ops_per_24h"]
BUDGET = 0.5                                   # per 24 h, each of ALARM and DEGRADED
REPORTS = hw_stages.REPO / "vlsi" / "reports"
DIAG = hw_stages.BUILD / "r3_diag.bit"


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


def poisson_ci(k: int, exposure: float) -> tuple[float, float]:
    lo = 0.0 if k == 0 else chi2.ppf(0.025, 2 * k) / 2 / exposure
    return lo, chi2.ppf(0.975, 2 * k + 2) / 2 / exposure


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
    return {"median": med, "mad_measured": mad, "sigma_hat": sh, "sample_sd": statistics.pstdev(allv),
            "boot_medians": [statistics.median_low(vs) for vs in per_boot], "n_ops": len(allv),
            "n_blocks": len(blk), "D_A": d_a, "D_M": d_m, "dependence": deps, "threshold_table": table,
            "thr": thr, "k_sigma_units": thr / sh, "detection_power": power,
            "calib": {"median": med, "mad": 1, "k1": thr, "w": W, "n": N, "q": Q}}


# --------------------------------------------------------------------------- board
def window_ok(rec: list[dict]) -> bool:
    return len(rec) == 64 and all(
        e["mask"] == 0x3FFF and e["nx"] == 14 and 0xFFFF not in e["x"] and e["b0"] == sum(e["x"]) for e in rec)


def calibrate(boots: int, secs: float) -> int:
    sha = hashlib.sha256(DIAG.read_bytes()).hexdigest()
    R = hw_stages.Run(REPORTS / "r3_rule_v2_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    hw_stages.enrolment(R)
    out = {"rule": "v2", "tier": "MEASURED-HW, loaded dev host", "board_serial": hw_stages.BOARD_SERIAL,
           "bitstream": "vlsi/r3/build/r3_diag.bit", "bitstream_sha256": sha, "attack_data_used": False,
           "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "boots": []}
    for i in range(boots):
        R.boot(DIAG, R.helper)
        b = R.board
        assert b.status().state == "UNCAL"
        wins, t0 = [], time.perf_counter()
        while time.perf_counter() - t0 < secs:
            b.set_workload(True)
            time.sleep(0.02)
            b.set_workload(False)
            time.sleep(0.005)
            rec = frozen_window(b)["window"]
            wins.append({"ok": window_ok(rec), "seq0": rec[0]["seq"] if rec else None, "b0": [e["b0"] for e in rec]})
        bad = sum(not w["ok"] for w in wins)
        out["boots"].append({"boot": i, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                             "windows": wins, "bad_windows": bad})
        print(f"boot {i}: {len(wins)} windows, {bad} bad", flush=True)
    R.board.close()
    out["fit"] = fit(out)
    path = REPORTS / f"r3_rule_v2_calibration_{sha[:16]}.json"
    out |= out["fit"]["calib"]                 # top-level median/mad/k1/w/n/q, as the registry loads
    path.write_text(json.dumps(out))
    f = out["fit"]
    print(f"wrote {path.relative_to(hw_stages.REPO)}: median {f['median']} MAD {f['mad_measured']} "
          f"sigma_hat {f['sigma_hat']:.3f} thr {f['thr']} (k {f['k_sigma_units']:.2f}) D_A {f['D_A']:.2f} "
          f"D_M {f['D_M']:.2f} power {f['detection_power']} boot medians {f['boot_medians']}")
    return 0


def evaluate(hours: float) -> int:
    sha = hashlib.sha256(DIAG.read_bytes()).hexdigest()
    cal_path = Path(hw_stages.lookup_calibration(hw_stages.BOARD_SERIAL, sha, section="r3_detector"))
    c = json.loads(cal_path.read_text())
    assert c.get("rule") == "v2", f"{cal_path} is not a rule-v2 calibration"
    cal = r3_ref.Calib(**{k: int(c[k]) for k in ("median", "mad", "k1", "w", "n", "q")})
    utc = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    R = hw_stages.Run(REPORTS / "r3_rule_v2_eval_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    hw_stages.enrolment(R)
    out = {"rule": "v2", "tier": "MEASURED-HW, loaded dev host", "session_utc": utc,
           "session_local_date": time.strftime("%Y-%m-%d"), "bitstream_sha256": sha,
           "calibration": cal_path.relative_to(hw_stages.REPO).as_posix(), "calib": cal.__dict__,
           "hours": hours, "segments": []}
    part = R.raw / f"session_{utc}.json"
    t_end = time.time() + hours * 3600
    while time.time() < t_end:
        R.boot(DIAG, R.helper)
        b = R.board
        ack = b.ctl(r3_ref.CTL_CALIB, cal.arg())
        b.wait_state("TRUSTED", 2.0)
        seq0, cyc0, ops = b.rd(r3_hw.R_SEQ), b.cycles(), 0
        b.set_workload(True, stim=False)
        seg = {"boot_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "ack_ok": ack["ack_mac_ok"],
               "seq_at_trusted": seq0, "event": None}
        out["segments"].append(seg)
        last, t_save = seq0, 0.0
        while time.time() < t_end:
            st = b.status()
            s = b.rd(r3_hw.R_SEQ)
            ops += (s - last) & 0xFFFFFFFF      # R_SEQ is the low 32 bits; polled far faster than it wraps
            last = s
            if st.state != "TRUSTED":
                b.set_workload(False)
                fz = frozen_window(b)
                lastrec = fz["window"][-1] if fz["window"] else None
                if lastrec:                       # exposure ends at the frozen op, not at the poll
                    ops = ops - ((s - lastrec["seq"]) & 0xFFFFFFFF)
                seg["event"] = {"state": st.state, "by_margin_q": fz["by_margin_q"], "frozen": fz["frozen"],
                                "op_seq_low32": lastrec["seq"] if lastrec else None,
                                "t_since_trusted_s": (lastrec["cyc"] - cyc0) / CLK_HZ if lastrec else None,
                                "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "window": fz["window"]}
                print("DEPARTURE", seg["event"]["state"], "margin_q" if fz["by_margin_q"] else "",
                      "ops", ops, flush=True)
                break
            seg["ops_in_trusted"] = ops
            if time.time() - t_save > 60:
                part.write_text(json.dumps(out, indent=1))
                t_save = time.time()
            time.sleep(0.5)
        seg["ops_in_trusted"] = ops
        b.set_workload(False)
    R.board.close()
    out["ops_in_trusted"] = sum(s["ops_in_trusted"] for s in out["segments"])
    out["alarms"] = sum(1 for s in out["segments"] if s["event"] and s["event"]["state"] == "ALARM")
    out["degraded"] = sum(1 for s in out["segments"] if s["event"] and s["event"]["state"] == "DEGRADED")
    path = REPORTS / f"r3_rule_v2_eval_{utc}.json"
    path.write_text(json.dumps(out, indent=1))
    part.unlink(missing_ok=True)
    print(f"wrote {path.relative_to(hw_stages.REPO)}: ops {out['ops_in_trusted']:.4g} "
          f"alarms {out['alarms']} degraded {out['degraded']}")
    return 0


def gate() -> int:
    ss = [json.loads(p.read_text()) for p in sorted(REPORTS.glob("r3_rule_v2_eval_2*.json"))]
    ops = sum(s["ops_in_trusted"] for s in ss)
    days = {s["session_local_date"] for s in ss}
    res = {"sessions": len(ss), "local_dates": sorted(days), "ops": ops, "days_equiv": ops / N_DAY}
    for kind in ("alarms", "degraded"):
        k = sum(s[kind] for s in ss)
        lo, hi = poisson_ci(k, ops / N_DAY)
        res[kind] = {"count": k, "per_24h": k / (ops / N_DAY) if ops else None, "ci95_per_24h": [lo, hi],
                     "requirement": "MET" if ops and k / (ops / N_DAY) <= 1 else "MISSED"}
    enough = len(ss) >= 3 and len(days) >= 2 and ops >= N_DAY
    res["gate"] = ("PASS" if res["alarms"]["count"] == 0 else "FAIL") if enough else "INCOMPLETE"
    print(json.dumps(res, indent=1))
    return 0 if res["gate"] == "PASS" else 1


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
    if cmd == "evaluate":
        return evaluate(float(argv[1]))
    if cmd == "gate":
        return gate()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

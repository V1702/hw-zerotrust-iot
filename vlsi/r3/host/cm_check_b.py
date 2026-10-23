"""A-R3-3b CM check B (config/r3_cm_check_b.json, pre-registered before any board run on the new
bitstream): fail-closed line, benign alternating TRUSTED / DEGRADED blocks, CM-on positive control.
On FAIL nothing is tuned: the run is reported and stops.

    python -m vlsi.r3.host.cm_check_b

Tier: MEASURED-HW, loaded dev host.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time

from scipy.stats import poisson

from vlsi.r3.host import hw_stages, r3_hw, r3_ref
from vlsi.r3.host.hw_stages import cp_upper, pct

CFG_PATH = hw_stages.REPO / "config" / "r3_cm_check_b.json"
CFG = json.loads(CFG_PATH.read_text())
P = CFG["procedure"]
CLK_MHZ = 25.0


def fail_closed(R: hw_stages.Run) -> dict:
    """Fresh prod boot, never calibrated: UNCAL -> VERDICT QUARANTINED -> VERDICT TRUSTED."""
    R.boot(R.prod, R.helper)
    b = R.board
    st0 = b.status()
    a1 = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_QUARANTINED]))
    b.wait_state("QUARANTINED", 2.0)
    b.set_workload(True)
    rel0 = b.rd(r3_hw.R_REL)
    a2 = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_TRUSTED]))
    time.sleep(P["fail_closed_hold_s"])
    st = b.status()
    out = {"start_state": st0.state, "quar_ack": a1["status"], "trusted_ack": a2["status"],
           "trusted_ack_mac_ok": a2["ack_mac_ok"], "state": st.state, "out_open": st.out_open,
           "calibrated": st.calibrated, "released_delta": b.rd(r3_hw.R_REL) - rel0,
           "ops": b.rd(r3_hw.R_OPS)}
    b.set_workload(False)
    out["pass"] = (st0.state == "UNCAL" and a1["status"] == r3_ref.ACK_EXECUTED
                   and a2["status"] == r3_ref.ACK_REFUSED and a2["ack_mac_ok"] and st.state == "QUARANTINED"
                   and not st.out_open and not st.calibrated and out["released_delta"] == 0 and out["ops"] > 0)
    return out


def benign_block(b: r3_hw.R3Board, cm: bool) -> dict:
    want = "DEGRADED" if cm else "TRUSTED"
    a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED if cm else r3_ref.V_TRUSTED]))
    assert a["status"] == r3_ref.ACK_EXECUTED, a
    b.wait_state(want, 2.0)
    al0, mq0, ops0 = b.rd(r3_hw.R_ALARM_CNT), b.rd(r3_hw.R_MARGIN_CNT), b.rd(r3_hw.R_OPS)
    rel0, sup0 = b.rd(r3_hw.R_REL), b.rd(r3_hw.R_SUP)
    b.set_workload(True)
    states, cms, t0 = set(), set(), time.perf_counter()
    while time.perf_counter() - t0 < P["block_s"]:
        st = b.status()
        states.add(st.state)
        cms.add(st.cm)
        if st.state != want:
            break
    b.set_workload(False)
    time.sleep(0.01)
    return {"cm": cm, "ops": (b.rd(r3_hw.R_OPS) - ops0) & 0xFFFFFFFF, "states": sorted(states),
            "cm_bits": sorted(cms), "alarm_delta": b.rd(r3_hw.R_ALARM_CNT) - al0,
            "margin_delta": b.rd(r3_hw.R_MARGIN_CNT) - mq0, "released": b.rd(r3_hw.R_REL) - rel0,
            "suppressed": b.rd(r3_hw.R_SUP) - sup0, "dummies_last": b.rd(r3_hw.R_FUC) & 0x3F}


def positive_control(b: r3_hw.R3Board) -> dict:
    """In DEGRADED (CM on): stimulus -> ALARM; onset -> ALARM, onset -> first per-op suppression."""
    runs, al0 = [], b.rd(r3_hw.R_ALARM_CNT)
    for r in range(P["pc_runs"]):
        onset, gate, sup, miss = [], [], [], 0
        for _ in range(P["pc_n"]):
            assert b.status().state == "DEGRADED"
            b.set_workload(True, stim=True)
            b.wait_state("ALARM", P["pc_alarm_timeout_s"])
            b.set_workload(True, stim=False)
            b.diag(True)                                   # ALARM entry closed DIAG; sup_ts is diag-gated
            ts = b.timestamps(sup=True)
            onset.append((ts["alarm"] - ts["stim"]) / CLK_MHZ)
            gate.append((ts["gate"] - ts["alarm"]) / CLK_MHZ)
            if ts["sup"] and ts["sup"] >= ts["stim"]:
                sup.append((ts["sup"] - ts["stim"]) / CLK_MHZ)
            else:
                miss += 1
            a = b.ctl(r3_ref.CTL_CLEAR)
            assert a["status"] == r3_ref.ACK_EXECUTED, a
            b.wait_state("DEGRADED", 3.0)
            time.sleep(P["pc_settle_s"])
        runs.append({"run": r, "onset_to_alarm_us": pct(onset), "alarm_to_gate_closed_us": pct(gate),
                     "onset_to_first_per_op_suppression_us": pct(sup) if sup else None,
                     "per_op_gate_silent_before_alarm": miss, "raw_onset_us": onset, "raw_sup_us": sup})
    return {"runs": runs, "alarm_cnt_delta": b.rd(r3_hw.R_ALARM_CNT) - al0}


def margin_bound(cal: dict, n_win: int) -> dict:
    """The calibration's margin budget at its thr, per W-judgement window, scaled to n_win windows."""
    rule = json.loads((hw_stages.REPO / "config" / "r3_detector_rule.json").read_text())
    row = next(r for r in cal["fit"]["threshold_table"] if r["t"] == cal["fit"]["thr"])
    per_win = row["lambda_m_per_24h"] / (rule["requirement"]["ops_per_24h"] / rule["detector_structure"]["W"])
    mu = per_win * n_win
    return {"lambda_m_per_24h": row["lambda_m_per_24h"], "per_window": per_win, "n_windows": n_win,
            "expected": mu, "k_max_95": int(poisson.ppf(0.95, mu)) if mu > 0 else 0}


def main(argv: list[str]) -> int:
    R = hw_stages.Run(hw_stages.REPO / "vlsi" / "reports" / "r3_cm_check_b_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(R.prod.read_bytes()).hexdigest()
    assert sha == CFG["bitstream_sha256"], "not the registered bitstream"
    hw_stages.enrolment(R)
    fc = fail_closed(R)
    print(json.dumps({"fail_closed": fc}), flush=True)
    L = hw_stages.calibrate_load(R)                     # fresh prod boot + registered calibration -> TRUSTED
    b = R.board
    cal = json.loads(open(R.cal_path).read())
    blocks = []
    for i in range(2 * P["blocks_per_mode"]):
        blocks.append(benign_block(b, cm=bool(i % 2)))
        x = blocks[-1]
        if x["states"] != ["DEGRADED" if x["cm"] else "TRUSTED"] or x["alarm_delta"]:
            break
    ops = {m: sum(x["ops"] for x in blocks if x["cm"] == (m == "on")) for m in ("off", "on")}
    w = cal["w"]
    n_win = ops["on"] // (r3_ref.N_BLK * w)
    k_on = sum(x["margin_delta"] > 0 for x in blocks if x["cm"])
    mb = margin_bound(cal, n_win) | {"observed_blocks_with_margin": k_on,
                                     "observed_per_window_cp95_upper": cp_upper(k_on, max(n_win, 1))}
    benign = {"ops": ops, "blocks": blocks, "margin": mb,
              "alarm_delta": sum(x["alarm_delta"] for x in blocks),
              "margin_off_delta": sum(x["margin_delta"] for x in blocks if not x["cm"]),
              "vacuity": {"cm_on_bits": sorted({c for x in blocks if x["cm"] for c in x["cm_bits"]}),
                          "cm_off_bits": sorted({c for x in blocks if not x["cm"] for c in x["cm_bits"]}),
                          "cm_on_released": sum(x["released"] for x in blocks if x["cm"])}}
    benign["pass"] = (len(blocks) == 2 * P["blocks_per_mode"] and benign["alarm_delta"] == 0
                      and all(x["states"] == ["DEGRADED" if x["cm"] else "TRUSTED"] for x in blocks)
                      and min(ops.values()) >= P["ops_per_mode_min"] and benign["margin_off_delta"] == 0
                      and k_on <= mb["k_max_95"] and benign["vacuity"]["cm_on_bits"] == [True]
                      and benign["vacuity"]["cm_off_bits"] == [False] and benign["vacuity"]["cm_on_released"] > 0)
    print(json.dumps({k: v for k, v in benign.items() if k != "blocks"}), flush=True)
    pc = None
    if benign["pass"]:
        a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED]))
        assert a["status"] == r3_ref.ACK_EXECUTED, a
        b.wait_state("DEGRADED", 2.0)
        pc = positive_control(b)
        pc["pass"] = (pc["alarm_cnt_delta"] == P["pc_runs"] * P["pc_n"]
                      and all(r["onset_to_alarm_us"]["n"] >= P["pc_n"] for r in pc["runs"]))
    ok = bool(fc["pass"] and benign["pass"] and pc and pc["pass"])
    out = {"check": "A-R3-3b CM check B", "config_sha256": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest(),
           "script_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest(),
           "bitstream_sha256": sha, "calibration": R.cal_path, "calibration_line": L, "tier": CFG["tier"],
           "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "fail_closed": fc, "benign": benign, "positive_control": pc, "verdict": "PASS" if ok else "FAIL"}
    path = hw_stages.REPO / "vlsi" / "reports" / f"r3_cm_check_b_{sha[:16]}.json"
    path.write_text(json.dumps(out))
    b.close()
    summ = {k: out[k] for k in ("verdict",)} | {"fail_closed": fc["pass"], "benign": benign["pass"],
                                               "positive_control": None if pc is None else
                                               {"pass": pc["pass"], "runs": [{k: r[k] for k in r if not k.startswith("raw")}
                                                                             for r in pc["runs"]]}}
    print(json.dumps(summ))
    print(f"wrote {path.relative_to(hw_stages.REPO)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

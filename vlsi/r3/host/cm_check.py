"""A-R3-3 CM-on acceptance (config/r3_cm_check.json, pre-registered): one boot of the production
bitstream, CM off (TRUSTED) and CM on (DEGRADED) blocks alternating, B0 from the freeze ring with
the calibration's window rule. PASS iff |median_on - median_off| <= 3 AND MAD_on <= 2 * MAD_off,
>= 10,000 ops per mode, vacuity checks hold. On FAIL nothing is tuned: the shift and spread are
reported and the run stops.

    python -m vlsi.r3.host.cm_check

Tier: MEASURED-HW, loaded dev host.
"""
from __future__ import annotations

import hashlib
import json
import statistics
import sys
import time

from vlsi.r3.host import hw_stages, r3_hw, r3_ref
from vlsi.r3.host.freeze_runs import frozen_window
from vlsi.r3.host.rule_v2 import window_ok

CFG_PATH = hw_stages.REPO / "config" / "r3_cm_check.json"
CFG = json.loads(CFG_PATH.read_text())
BLOCKS, WINS = 20, 8                       # per mode; >= 8 windows a block (pre-registered)


def stats(v: list[int]) -> dict:
    med = statistics.median_low(v)
    return {"n": len(v), "median": med, "mad": statistics.median_low([abs(x - med) for x in v]),
            "min": min(v), "max": max(v)}


def block(b: r3_hw.R3Board, cm: bool) -> dict:
    want = "DEGRADED" if cm else "TRUSTED"
    a = b.ctl(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED if cm else r3_ref.V_TRUSTED]))
    assert a["status"] == r3_ref.ACK_EXECUTED, a
    b.wait_state(want, 2.0)
    b0, bad, dummies, cm_bits, left = [], 0, 0, set(), None
    for _ in range(WINS):
        b.set_workload(True)
        time.sleep(0.02)
        b.set_workload(False)
        time.sleep(0.005)
        st = b.status()
        cm_bits.add(st.cm)
        if st.state != want:
            left = st.state
            break
        dummies += b.rd(r3_hw.R_FUC) & 0x3F
        rec = frozen_window(b)["window"]
        if window_ok(rec):
            b0 += [e["b0"] for e in rec]
        else:
            bad += 1
    return {"cm": cm, "b0": b0, "bad_windows": bad, "dummies": dummies, "cm_bits": sorted(cm_bits),
            "left_state": left}


def main(argv: list[str]) -> int:
    R = hw_stages.Run(hw_stages.REPO / "vlsi" / "reports" / "r3_cm_check_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    hw_stages.enrolment(R)
    hw_stages.calibrate_load(R)                # prod boot + registered calibration -> TRUSTED
    b = R.board
    b.diag(True)
    sha = hashlib.sha256(R.prod.read_bytes()).hexdigest()
    alarm0 = b.rd(r3_hw.R_ALARM_CNT)
    blocks = []
    for i in range(2 * BLOCKS):
        blocks.append(block(b, cm=bool(i % 2)))
        if blocks[-1]["left_state"]:
            break
    b.set_workload(False)
    off = [v for x in blocks if not x["cm"] for v in x["b0"]]
    on = [v for x in blocks if x["cm"] for v in x["b0"]]
    acc = CFG["acceptance"]
    s_off, s_on = (stats(off) if off else None), (stats(on) if on else None)
    vac = {"cm_on_dummies": sum(x["dummies"] for x in blocks if x["cm"]),
           "cm_on_bits": sorted({c for x in blocks if x["cm"] for c in x["cm_bits"]}),
           "cm_off_bits": sorted({c for x in blocks if not x["cm"] for c in x["cm_bits"]}),
           "left_state": [x["left_state"] for x in blocks if x["left_state"]],
           "alarm_cnt_delta": b.rd(r3_hw.R_ALARM_CNT) - alarm0}
    vac_ok = (vac["cm_on_dummies"] > 0 and vac["cm_on_bits"] == [True] and vac["cm_off_bits"] == [False]
              and not vac["left_state"] and vac["alarm_cnt_delta"] == 0)
    shift = abs(s_on["median"] - s_off["median"]) if s_on and s_off else None
    ok = bool(s_on and s_off and vac_ok and len(on) >= CFG["procedure"]["ops_per_mode_min"]
              and len(off) >= CFG["procedure"]["ops_per_mode_min"]
              and shift <= acc["median_shift_max_counts"] and s_on["mad"] <= acc["mad_ratio_max"] * s_off["mad"])
    out = {"check": "A-R3-3 CM-on acceptance", "config_sha256": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest(),
           "bitstream_sha256": sha, "calibration": R.cal_path, "tier": CFG["tier"],
           "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "cm_off": s_off, "cm_on": s_on, "median_shift": shift,
           "mad_ratio": (s_on["mad"] / s_off["mad"]) if s_on and s_off and s_off["mad"] else None,
           "vacuity": vac, "vacuity_ok": vac_ok, "verdict": "PASS" if ok else "FAIL",
           "blocks": [{k: v for k, v in x.items() if k != "b0"} | {"n": len(x["b0"]),
                      "median": statistics.median_low(x["b0"]) if x["b0"] else None} for x in blocks],
           "b0_off": off, "b0_on": on}
    path = hw_stages.REPO / "vlsi" / "reports" / f"r3_cm_check_{sha[:16]}.json"
    path.write_text(json.dumps(out))
    b.close()
    print(json.dumps({k: out[k] for k in ("verdict", "cm_off", "cm_on", "median_shift", "mad_ratio",
                                          "vacuity", "vacuity_ok")}))
    print(f"wrote {path.relative_to(hw_stages.REPO)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

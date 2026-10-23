"""Read-only diagnosis of the A-R3-3 CM-check ALARM (user decision 2026-10-23, option 1).

The board is left exactly as cm_check left it: NO program, NO reset, NO verdict/clear/calib.
The only writes are the authenticated frames a read needs: CTL DIAG open (freeze ring),
CTL COUNTER_FLOOR (an SCHR record needs a floored counter) and CTL NONCE (the record itself).
The keys are re-derived host side from that run's enrolment dump (raw RO totals of the enrol
bitstream), checked against its public helper and commitment. The SCHR v3 record goes through
the normal verifier (MAC verified before decrypting). Nothing here tunes anything.

    python -m vlsi.r3.host.cm_diag

Tier: MEASURED-HW, loaded dev host.
"""
from __future__ import annotations

import hashlib
import json
import statistics
import struct
import sys
import time

from vlsi.r3.host import gen_r3_consts, hw_stages, r3_hw, r3_ref, sim_verify

RAW = hw_stages.REPO / "vlsi" / "reports" / "r3_cm_check_raw"
CM_SEQ_USED = 4          # cm_check sent CALIB, DIAG, VERDICT TRUSTED, VERDICT DEGRADED
STATE = {3: "UNCAL", 4: "TRUSTED", 5: "DEGRADED", 6: "ALARM", 7: "QUARANTINED"}


def keys_from_enrolment() -> tuple[bytes, dict]:
    e = json.loads((RAW / "hw_enrolment.json").read_text())
    boots = e["boots"]
    mean = [statistics.fmean(b["counts"][i] for b in boots) for i in range(16)]
    helper = r3_ref.choose_helper(mean)
    assert r3_ref.helper_bytes(helper).hex() == e["helper_public"], "helper does not reproduce"
    resp = r3_ref.puf_response([round(m) for m in mean], helper)
    kh = __import__("core.zerotrust.key_hierarchy", fromlist=["x"])
    com = kh.commitment(r3_ref.fingerprint(resp, hw_stages.DEVICE_ID), hw_stages.DEVICE_ID).hex()
    assert com == e["commitment"], "commitment does not reproduce"
    return resp, r3_ref.derive(resp, hw_stages.DEVICE_ID)


def main(argv: list[str]) -> int:
    resp, keys = keys_from_enrolment()
    prod = hw_stages.BUILD / "r3_prod.bit"
    sha = hashlib.sha256(prod.read_bytes()).hexdigest()
    cal_path = hw_stages.lookup_calibration(hw_stages.BOARD_SERIAL, sha, section="r3_detector")
    c = json.loads(open(cal_path).read())
    cal = r3_ref.Calib(**{k: int(c[k]) for k in ("median", "mad", "k1", "w", "n", "q")})

    b = r3_hw.R3Board.open()                     # opens the COM port only: no program, no reset
    assert b.rd(r3_hw.R_ID) == r3_hw.ID_VAL
    st = b.status()
    pub = {"state": st.state, "status_raw": f"{st.raw:08x}", "cm_bit": st.cm,
           "build": f"{b.rd(r3_hw.R_BUILD):08x}", "key_is_zero": b.rd(r3_hw.R_KEY_IS_ZERO),
           "fuc_0x20": f"{b.rd(r3_hw.R_FUC):08x}", "ops": b.rd(r3_hw.R_OPS),
           "thr_0x5c": b.rd(r3_hw.R_THR), "alarm_cnt": b.rd(r3_hw.R_ALARM_CNT),
           "margin_cnt": b.rd(r3_hw.R_MARGIN_CNT), "diag_reg": b.rd(r3_hw.R_DIAG),
           "seq64": b.seq64(), "cycles": b.cycles(), "timestamps": b.timestamps()}
    cfg = b.rd_bytes(r3_hw.R_CFG, 32)
    exp = r3_ref.config_digest(gen_r3_consts.rtl_hash(), cal)
    pub["config_digest_chip"], pub["config_digest_matches_registered_cal"] = cfg.hex(), cfg == exp
    assert st.state == "ALARM", f"board not in ALARM ({st.state}): the record may be gone; stop"

    b.k_ctl, b.ctl_seq = keys["r3_ctl"], CM_SEQ_USED
    acks = {}
    a = b.ctl(r3_ref.CTL_DIAG, b"\x01")
    acks["diag_open"] = {k: v for k, v in a.items() if k != "ack"}
    assert a["status"] == r3_ref.ACK_EXECUTED and a["ack_mac_ok"], a

    fst, fcnt = b.rd(r3_hw.R_FZ_STATUS), b.rd(r3_hw.R_FZ_COUNT)
    words = b.hl.read_block(r3_hw.R_FZ, 1024)
    n = min(fcnt, 64)
    ring = []
    for i in range(n):                           # oldest first
        e = (fst - n + i) & 63
        raw = struct.pack(">16I", *words[16 * e:16 * e + 16])
        ring.append({"slot": e, "raw": raw.hex()} | r3_ref.freeze_record(raw))
    per_op = {"last_dev_0x58": b.rd(r3_hw.R_LAST_DEV),
              "cap_x": [w & 0xFFFF for w in b.hl.read_block(r3_hw.R_CAP_X, 14)],
              "cap_seq": b.rd(r3_hw.R_CAP_SEQ)}

    V = sim_verify.Verifier(hw_stages.DEVICE_ID, resp)      # in-memory store, normal SchrVerifier
    V.register(cfg)
    a = b.ctl(r3_ref.CTL_COUNTER_FLOOR, struct.pack(">Q", 0))
    acks["counter_floor"] = {k: v for k, v in a.items() if k != "ack"}
    assert a["status"] == r3_ref.ACK_EXECUTED, a
    a, frame = b.schr(V.issue())
    acks["nonce"] = {k: v for k, v in a.items() if k != "ack"}
    res = V.verify(frame)
    rec = res.record
    schr = {"accepted": res.accepted, "reason": res.reason, "frame": frame.hex()}
    if rec is not None and res.accepted:
        bins = [struct.unpack(">i", rec.stats_raw[4 * i:4 * i + 4])[0]
                for i in range(len(rec.stats_raw) // 4)]
        schr |= {"counter": rec.counter, "window_seq": rec.window_seq,
                 "detection_state": rec.detection_state, "severity": rec.severity,
                 "controller_state": rec.controller_state, "tamper_status": rec.tamper_status,
                 "failed_unlock_count": rec.failed_unlock_count,
                 "feature_digest": rec.feature_digest.hex(), "last4_bins_int32": bins}
    b.close()

    out = {"diagnosis": "A-R3-3 CM-check ALARM, read-only", "tier": "MEASURED-HW, loaded dev host",
           "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "bitstream_sha256": sha,
           "calibration": str(cal_path), "calib": cal.__dict__, "script_sha256":
           hashlib.sha256(open(__file__, "rb").read()).hexdigest(),
           "public_regs": pub, "acks": acks,
           "freeze": {"status": f"{fst:08x}", "frozen": bool(fst >> 31), "by_margin_q": bool(fst >> 30 & 1),
                      "records_written": fcnt, "ring": ring},
           "per_op_regs": per_op, "schr": schr}
    blob = json.dumps(out, default=str)
    out["report_sha256_without_this_field"] = hashlib.sha256(blob.encode()).hexdigest()
    path = hw_stages.REPO / "vlsi" / "reports" / f"r3_cm_diag_{sha[:16]}.json"
    path.write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps({"state": pub["state"], "frozen": out["freeze"]["frozen"],
                      "by_q": out["freeze"]["by_margin_q"], "records": fcnt,
                      "schr_accepted": res.accepted, "reason": res.reason}))
    print(f"wrote {path.relative_to(hw_stages.REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

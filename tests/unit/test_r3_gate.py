"""R3 benign gate record: the validator rejects every tampering the gate spec names."""
import json
import os

import pytest

from vlsi.r3.host import r3_gate as g

if os.environ.get("ZT_CI") == "1" and not g.CFG_PATH.exists():     # CI only (#57 tracks committing it); elsewhere a missing config fails loudly. Laptop-only: amended on the laptop, never committed (current_state.md); owner to commit it
    pytest.skip(f"{g.CFG_PATH.name} is not in git (owner has it uncommitted on the laptop)", allow_module_level=True)

CFG = json.loads(g.CFG_PATH.read_text())
ID = {"gate_config_sha256": "a", "bitstream_sha256": "b", "calibration_sha256": "c", "cfg_digest": "d",
      "board_serial": "s"}


def rd(seq, alarm=0, margin=0, state="TRUSTED"):
    return {"seq": seq, "alarm_cnt": alarm, "margin_cnt": margin, "cyc": seq * 123, "state": state, "verified": True}


def make(tmp_path, ops_per_seg=10**9, segs=3):
    log = g.Log(tmp_path / "gate.jsonl")
    log.write({"type": "header", **ID, "batch_nonce": "n1"})
    seq, k = 100, 0
    for boot in ("b1", "b2"):
        seq = 100
        log.write({"type": "boot", "boot_id": boot, "trusted": rd(seq)})
        for _ in range(segs):
            log.write({"type": "seg", "seg": k, "boot_id": boot, "start": rd(seq)})
            log.write({"type": "ckpt", "seg": k, "boot_id": boot, "read": rd(seq + ops_per_seg // 2)})
            seq += ops_per_seg
            log.write({"type": "seg_end", "seg": k, "boot_id": boot, "read": rd(seq)})
            k += 1
    return log


def lines(log):
    return log.path.read_bytes().splitlines()


def test_a_clean_record_validates_and_sums(tmp_path):
    errs, recs = g.validate(lines(make(tmp_path)))
    assert errs == []
    s = g.summary(recs, CFG)
    assert s["ops"] == 6 * 10**9 and s["boots"] == 2 and s["alarms"] == 0 and s["gate"] == "INCOMPLETE"
    assert abs(s["alarm_ub95_per_op"] - 2.9957 / s["ops"]) < 1e-14


def test_dropped_or_edited_line_breaks_the_chain(tmp_path):
    ls = lines(make(tmp_path))
    assert g.validate(ls[:5] + ls[6:])[0]
    ed = json.loads(ls[6])
    ed["read"]["seq"] += 1
    assert g.validate(ls[:6] + [json.dumps(ed, sort_keys=True).encode()] + ls[7:])[0]


def test_op_counter_gap_without_a_boot_is_rejected(tmp_path):
    log = make(tmp_path, segs=1)
    log.write({"type": "seg", "seg": 2, "boot_id": "b2", "start": rd(100 + 10**9 + 5)})
    assert any("op-counter gap" in e for e in g.validate(lines(log))[0])


def test_digest_change_mid_run_is_rejected(tmp_path):
    log = make(tmp_path, segs=1)
    log.write({"type": "resume", **ID, "cfg_digest": "other", "batch_nonce": "n2"})
    assert any("changed mid-run" in e for e in g.validate(lines(log))[0])


def test_same_boot_resume_continues_and_an_alarm_in_the_gap_counts(tmp_path):
    log = make(tmp_path, segs=1)
    end = 100 + 10**9
    log.write({"type": "resume", **ID, "batch_nonce": "n2"})
    log.write({"type": "resume_same_boot", "boot_id": "b2", "read": rd(end + 500, alarm=1)})
    log.write({"type": "seg", "seg": 2, "boot_id": "b2", "start": rd(end + 500, alarm=1)})
    log.write({"type": "seg_end", "seg": 2, "boot_id": "b2", "read": rd(end + 1500, alarm=1)})
    errs, recs = g.validate(lines(log))
    assert errs == []
    s = g.summary(recs, CFG)
    assert s["ops"] == 2 * 10**9 + 1000 and s["alarms"] == 1 and s["gate"] == "FAIL"


def test_counter_going_backwards_and_unverified_reads_are_rejected(tmp_path):
    log = make(tmp_path, segs=1)
    log.write({"type": "seg", "seg": 2, "boot_id": "b2", "start": rd(100 + 10**9)})
    bad = rd(100 + 10**9 + 7)
    bad["verified"] = False
    log.write({"type": "ckpt", "seg": 2, "boot_id": "b2", "read": bad})
    log.write({"type": "seg_end", "seg": 2, "boot_id": "b2", "read": rd(50)})
    errs = g.validate(lines(log))[0]
    assert any("unverified" in e for e in errs) and any("backwards" in e for e in errs)


def test_exposure_stops_at_the_op_that_left_trusted(tmp_path):
    log = make(tmp_path, segs=1)
    log.write({"type": "boot", "boot_id": "b3", "trusted": rd(100)})
    log.write({"type": "seg", "seg": 2, "boot_id": "b3", "start": rd(100)})
    log.write({"type": "event", "seg": 2, "boot_id": "b3", "read": rd(900, margin=1, state="DEGRADED"),
               "trusted_end_seq": 600})
    errs, recs = g.validate(lines(log))
    assert errs == []
    s = g.summary(recs, CFG)
    assert s["ops"] == 2 * 10**9 + 500 and s["degraded"] == 1 and s["alarms"] == 0


def test_resume_continues_the_open_segment_and_the_downtime_ops_count(tmp_path):
    log = make(tmp_path, segs=1)
    log.write({"type": "seg", "seg": 2, "boot_id": "b2", "start": rd(100 + 10**9)})
    log.write({"type": "ckpt", "seg": 2, "boot_id": "b2", "read": rd(100 + 10**9 + 400)})
    log.write({"type": "resume", **ID, "batch_nonce": "n2"})          # killed mid-segment, restarted
    log.write({"type": "resume_same_boot", "boot_id": "b2", "read": rd(100 + 10**9 + 900)})
    log.write({"type": "seg_end", "seg": 2, "boot_id": "b2", "read": rd(100 + 10**9 + 1000)})
    errs, recs = g.validate(lines(log))
    assert errs == []
    assert g.summary(recs, CFG)["ops"] == 2 * 10**9 + 1000              # the 500 ops while down count


def test_margin_events_are_judged_by_the_check_c_poisson_rule(tmp_path):
    log = g.Log(tmp_path / "gate.jsonl")
    log.write({"type": "header", **ID, "batch_nonce": "n1", "margin_rate_per_window": 1e-9})
    log.write({"type": "boot", "boot_id": "b1", "trusted": rd(0)})
    log.write({"type": "seg", "seg": 0, "boot_id": "b1", "start": rd(0)})
    log.write({"type": "event", "seg": 0, "boot_id": "b1", "read": rd(16 * 10**6, margin=1, state="DEGRADED")})
    errs, recs = g.validate(lines(log))
    s = g.summary(recs, CFG)
    assert errs == [] and s["margin_k_max"] == 0 and s["gate"] == "FAIL"   # mu = 1e-3 -> k_max 0
    log.write({"type": "header", **ID})
    assert g.summary([json.loads(l) for l in lines(log)][:3], CFG)["gate"] == "INCOMPLETE"

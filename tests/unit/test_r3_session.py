"""r3_session harness, no board: every STOP path fires (and does not with its guard off), stamping is fail-closed,
and resume works after a crash and after a killed process. Replay of RECORDED leg 1 data: tier SW-MEASURED, never
evidence for any gate."""
import json
import subprocess
import sys
import time

import pytest

from vlsi.r3.host import r3_session as R
from vlsi.r3.host import validate_stamps as V

SCALE = 0.004                     # whole session ~3.3 virtual min, ~450 readouts
STAMP = {"git_sha": "0" * 40, "batch_nonce": "replay"}
REG = "1" * 40


def run(tmp_path, faults=None, **kw):
    io = R.ReplayIO(faults=faults, **kw)
    rc, raw = R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG)
    return rc, raw, [json.loads(x) for x in raw.read_text().splitlines()]


def test_plan_blocks_hours_and_pairs():
    b = R.plan()
    assert len(b) == 15 and all(x["dur_s"] <= 3600 for x in b)
    h = R.plan_hours(b)
    assert round(h["total_h"], 2) == 13.85 and round(h["total_h_cooldown_at_cap"], 2) == 14.35
    halves = [p for x in b if x["seg"] == "waster" for p in x["phases"]]
    assert len(halves) == 2 * 72 and sum(p[3] for p in halves) == 72
    assert R.plan() == b                                          # the pair order is seeded, never redrawn


def test_full_replay_ends_with_every_block_checkpointed_and_manifested(tmp_path):
    rc, raw, recs = run(tmp_path)
    assert rc == 0 and recs[-1]["kind"] == "end"
    heads = [r for r in recs if r["kind"] == "segment"]
    assert [h["block"] for h in heads] == list(range(15))
    assert all(h["registration_sha"] == REG and h["bitstream_sha256"] == R.BITSTREAM_SHA and h["serial"] == R.SERIAL for h in heads)
    assert len([r for r in recs if r["kind"] == "checkpoint"]) == 15
    hl = [json.loads(x) for x in raw.with_name(raw.name + ".sha256.jsonl").read_text().splitlines()]
    assert all(R.sha_prefix(raw, h["bytes"]) == h["sha256"] for h in hl) and hl[-1]["bytes"] == raw.stat().st_size
    on = [r for r in recs if r["kind"] == "readout" and r.get("phase") == "pair"]
    assert on and all(r["stim"] == (r["half"] == "on") for r in on)


GUARDED = ["alarm_state", "alarm_cnt", "margin", "calibrated", "open", "hot", "sysmon", "reprogram"]


@pytest.mark.parametrize("fault", GUARDED)
def test_each_guard_stop_fires_and_not_with_the_guard_off(tmp_path, monkeypatch, fault):
    rc, _, recs = run(tmp_path / "a", {fault: 30})
    assert rc == 3 and recs[-1]["kind"] == "stop", recs[-1]
    why = recs[-1]["reason"]
    monkeypatch.setattr(R, "guard", lambda *a: None)              # mutation: STOP rules off
    rc, _, recs = run(tmp_path / "b", {fault: 30})
    assert not any(r["kind"] == "stop" and r["reason"] == why for r in recs)
    assert recs[-1]["kind"] == "end" or fault == "sysmon"         # sysmon off for good: no cooldown baseline later


@pytest.mark.parametrize("fault", ["serial", "bitstream"])
def test_identity_stop_fires_at_the_next_block_and_not_with_the_guard_off(tmp_path, monkeypatch, fault):
    rc, _, recs = run(tmp_path / "a", {fault: 30})
    assert rc == 3 and "!=" in recs[-1]["reason"]
    monkeypatch.setattr(R.Session, "identity", lambda self: None)
    assert run(tmp_path / "b", {fault: 30})[0] == 0


def test_identity_refused_before_anything_is_written(tmp_path):
    io = R.ReplayIO(faults={"serial": 0})
    assert R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG) == (2, None) and not list(tmp_path.iterdir())


def test_link_loss_stops_and_crashes_unrecorded_with_the_guard_off(tmp_path, monkeypatch):
    rc, _, recs = run(tmp_path / "a", {"link": 30})
    assert rc == 3 and "link loss" in recs[-1]["reason"]
    monkeypatch.setattr(R.Session, "_call", lambda self, fn, *a: fn(*a))   # mutation: no link guard
    with pytest.raises(OSError):
        run(tmp_path / "b", {"link": 30})


def test_stamp_and_registration_fail_closed(tmp_path, monkeypatch):
    def boom():
        raise RuntimeError("no ZT_BATCH_NONCE")
    monkeypatch.setattr(R.DL, "leg_stamp", boom)
    io = R.ReplayIO()
    assert R.start_session(io, tmp_path, SCALE, io.clock, None, REG) == (2, None)
    monkeypatch.setattr(R, "REG_DOCS", ("docs/does_not_exist.md",))
    assert R.start_session(io, tmp_path, SCALE, io.clock, STAMP, None) == (2, None) and not list(tmp_path.iterdir())


def _crashed(tmp_path, at=200):
    """A session killed mid-block: the readout call raises a BaseException, as a host crash leaves the raw."""
    io = R.ReplayIO()
    orig = io.readout

    def readout(stim):
        if io.n == at:
            raise KeyboardInterrupt
        return orig(stim)
    io.readout = readout
    with pytest.raises(KeyboardInterrupt):
        R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG)
    raw = next(x for x in tmp_path.glob("*.jsonl") if not x.name.endswith(".sha256.jsonl"))   # glob order is not sorted on Linux
    return raw, io.now


def test_resume_after_a_crash_restarts_the_block_without_programming(tmp_path):
    raw, now = _crashed(tmp_path)
    recs = [json.loads(x) for x in raw.read_text().splitlines()]
    nb = max(r["block"] for r in recs if r["kind"] == "checkpoint") + 1
    io = R.ReplayIO(now=now + 5)
    io.program = lambda: pytest.fail("resume must not program")
    assert R.resume_session(raw, io, io.clock) == 0
    recs = [json.loads(x) for x in raw.read_text().splitlines()]
    ab = [r for r in recs if r["kind"] == "abandoned_partial"]
    assert ab == [{"kind": "abandoned_partial", "block": nb, "attempt": 0, "after_i": ab[0]["after_i"]}]
    assert [r["attempt"] for r in recs if r["kind"] == "segment" and r["block"] == nb] == [0, 1]
    assert recs[-1]["kind"] == "end"


def test_resume_stops_on_reprogram_tamper_head_and_a_second_resume(tmp_path, monkeypatch):
    raw, now = _crashed(tmp_path / "a")
    io = R.ReplayIO(now=now + 5, faults={"reprogram": 0})
    assert R.resume_session(raw, io, io.clock) == 3 and "same boot" in raw.read_text().splitlines()[-1]

    raw, now = _crashed(tmp_path / "b")
    hl = [json.loads(x) for x in raw.with_name(raw.name + ".sha256.jsonl").read_text().splitlines()]
    b = bytearray(raw.read_bytes())
    b[hl[-1]["bytes"] // 2] ^= 1
    raw.write_bytes(bytes(b))
    io = R.ReplayIO(now=now + 5)
    assert R.resume_session(raw, io, io.clock) == 3 and "differs" in raw.read_text().splitlines()[-1]

    raw, now = _crashed(tmp_path / "c")
    io = R.ReplayIO(now=now + 5, head_sha="f" * 40)
    assert R.resume_session(raw, io, io.clock) == 3

    raw, now = _crashed(tmp_path / "d")
    with open(raw, "a") as f:                                     # this block was already resumed once, then crashed
        nb = max(json.loads(x)["block"] for x in raw.read_text().splitlines() if '"checkpoint"' in x) + 1
        f.write(json.dumps({"kind": "resumed", "block": nb, "attempt": 1, "t_s": now}) + "\n")
    io = R.ReplayIO(now=now + 5)
    assert R.resume_session(raw, io, io.clock) == 3 and "once already" in raw.read_text().splitlines()[-1]


def test_resume_guards_off_resume_regardless(tmp_path, monkeypatch):
    raw, now = _crashed(tmp_path / "a")
    monkeypatch.setattr(R.DL, "same_boot", lambda c, t: True)     # mutation: same-boot guard off
    io = R.ReplayIO(now=now + 5, faults={"reprogram": 0})
    assert R.resume_session(raw, io, io.clock) == 0                   # resumes and runs to the end on a reprogrammed board
    raw, now = _crashed(tmp_path / "b")
    with open(raw, "a") as f:
        nb = max(json.loads(x)["block"] for x in raw.read_text().splitlines() if '"checkpoint"' in x) + 1
        f.write(json.dumps({"kind": "resumed", "block": nb, "attempt": 1, "t_s": now}) + "\n")
    real = R.resume_point
    monkeypatch.setattr(R, "resume_point", lambda recs: real([r for r in recs if r["kind"] != "resumed"]))   # mutation
    io = R.ReplayIO(now=now + 5)
    assert R.resume_session(raw, io, io.clock) == 0


def test_killed_process_resume(tmp_path):
    """A real OS process is killed mid-session, then a new process resumes it (SW-MEASURED replay)."""
    p = subprocess.Popen([sys.executable, "-m", "vlsi.r3.host.r3_session", "replay-run", str(tmp_path), str(SCALE), "0.004"],
                         cwd=V.REPO, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 120
    while time.time() < deadline:
        hl = list(tmp_path.glob("*.sha256.jsonl"))
        if hl and len(hl[0].read_text().splitlines()) >= 4:
            break
        time.sleep(0.05)
    p.kill()
    p.wait()
    raw = next(x for x in tmp_path.glob("*.jsonl") if not x.name.endswith(".sha256.jsonl"))
    assert '"end"' not in raw.read_text()
    r = subprocess.run([sys.executable, "-m", "vlsi.r3.host.r3_session", "replay-resume", str(raw)], cwd=V.REPO,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    recs = [json.loads(x) for x in raw.read_text().splitlines()]
    assert recs[-1]["kind"] == "end" and any(x["kind"] == "resumed" for x in recs)


def test_replay_refuses_evidence_dirs():
    assert R.main(["replay-run", str(V.REPO / "results" / "r3"), "0.01"]) == 2
    assert R.main(["replay-run", str(V.REPO / "vlsi" / "reports"), "0.01"]) == 2


def test_alarm_only_at_checkpoint_time_is_a_stop(tmp_path):
    io = R.ReplayIO()
    io.set_stim_off = lambda: io.faults.setdefault("alarm_cnt", 0)        # rises after the block's last readout
    rc, raw = R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG)
    recs = [json.loads(x) for x in raw.read_text().splitlines()]
    assert rc == 3 and "ALARM" in recs[-1]["reason"] and not any(r["kind"] == "checkpoint" for r in recs)


def test_head_moved_at_the_end_is_a_stop_not_an_end(tmp_path):
    io = R.ReplayIO()
    io.head = lambda: "f" * 40
    rc, raw = R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG)
    recs = [json.loads(x) for x in raw.read_text().splitlines()]
    assert rc == 3 and not any(r["kind"] == "end" for r in recs) and "HEAD" in recs[-1]["reason"]


def test_cycle_counter_offset_at_programming_is_not_a_reprogram(tmp_path):
    io = R.ReplayIO()
    real = io.cycles
    io.cycles = lambda: real() + int(30 * 25e6)                           # counter ran 30 s before t0 (config + boot)
    assert R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG)[0] == 0

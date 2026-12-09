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


@pytest.fixture(autouse=True)
def _lock(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "LOCK", tmp_path.parent / f"{tmp_path.name}.lock")      # never the real board lock


def raw_of(d):
    """The raw file in a directory, never its .sha256.jsonl manifest (glob order is the filesystem's)."""
    return next(x for x in d.glob("*.jsonl") if not x.name.endswith(".sha256.jsonl"))


def run(tmp_path, faults=None, session="A", **kw):
    io = R.ReplayIO(faults=faults, **kw)
    rc, raw = R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG, session=session)
    return rc, raw, [json.loads(x) for x in raw.read_text().splitlines()]


def test_plan_two_sessions_hours_blocks_and_pairs():
    a, b = R.plan(session="A"), R.plan(session="B")
    assert len(a) == 11 and len(b) == 4 and all(x["dur_s"] <= 3600 for x in a + b)
    ha, hb = R.plan_hours(a), R.plan_hours(b)
    assert round(ha["total_h"], 2) == 10.95 and round(ha["powered_h"], 2) == 9.95       # 2.0 + 4.6 + 3.1 + 0.25 close
    assert round(hb["total_h"], 2) == 4.15 and round(hb["powered_h"], 2) == 3.15        # the ladder pre-reg section 4 standalone row
    assert not any(x["seg"] in ("cooldown", "waster") for x in a) and {x["seg"] for x in b} == {"holdoff", "waster"}
    halves = [p for x in b if x["seg"] == "waster" for p in x["phases"]]
    assert len(halves) == 2 * 72 and sum(p[3] for p in halves) == 72
    assert R.plan(session="B") == b and R.plan_sha(a) != R.plan_sha(b)                   # the pair order is seeded, never redrawn
    with pytest.raises(ValueError):
        R.plan(session="C")


def test_full_replay_ends_with_every_block_checkpointed_and_manifested(tmp_path):
    rc, raw, recs = run(tmp_path)
    assert rc == 0 and recs[-1]["kind"] == "end"
    heads = [r for r in recs if r["kind"] == "segment"]
    assert [h["block"] for h in heads] == list(range(11))
    assert all(h["registration_sha"] == REG and h["bitstream_sha256"] == R.BITSTREAM_SHA and h["serial"] == R.SERIAL for h in heads)
    assert len([r for r in recs if r["kind"] == "checkpoint"]) == 11
    hl = [json.loads(x) for x in raw.with_name(raw.name + ".sha256.jsonl").read_text().splitlines()]
    assert all(R.sha_prefix(raw, h["bytes"]) == h["sha256"] for h in hl) and hl[-1]["bytes"] == raw.stat().st_size
    assert recs[0]["session"] == "A" and recs[0]["plan_sha256"] == R.plan_sha(R.plan(SCALE, "A"))


def _run_b(tmp_path, monkeypatch, scale):
    monkeypatch.setattr(R, "session_a_problems", lambda *a, **k: [])
    io = R.ReplayIO()
    rc, raw = R.start_session(io, tmp_path, scale, io.clock, STAMP, REG, session="B")
    return rc, [json.loads(x) for x in raw.read_text().splitlines()], io.period


def test_session_b_replay_stim_follows_the_pair_half(tmp_path, monkeypatch):
    rc, recs, _ = _run_b(tmp_path, monkeypatch, 0.02)        # a 1.2 s half holds a 0.41 s replay readout (SCALE's 0.24 s does not)
    assert rc == 0 and [r["block"] for r in recs if r["kind"] == "segment"] == list(range(4))
    on = [r for r in recs if r["kind"] == "readout" and r.get("phase") == "pair"]
    assert on and all(r["stim"] == (r["half"] == "on") for r in on)


def _half_straddles(recs, scale, period):
    """Readouts whose [start, end] leaves their pair half. Replay advances the clock only in readout(): start = t_s - period."""
    blocks, seg = R.plan(scale, "B"), {}
    out, per_half = [], {}
    for r in recs:
        if r["kind"] == "segment":
            seg[r["block"]] = r["t_s"]
        if r["kind"] == "readout" and r.get("phase") == "pair":
            lo, hi = next((p[0], p[1]) for p in blocks[r["block"]]["phases"]
                          if p[2].get("pair") == r["pair"] and p[2]["half"] == r["half"])
            a, b = r["t_s"] - period - seg[r["block"]], r["t_s"] - seg[r["block"]]
            per_half[(r["pair"], r["half"])] = per_half.get((r["pair"], r["half"]), 0) + 1
            if a < lo - 1e-9 or b > hi + 1e-9:
                out.append((r["i"], r["pair"], r["half"], round(a, 3), round(b, 3), lo, hi))
    return out, per_half


def test_no_session_b_readout_straddles_a_half_boundary(tmp_path, monkeypatch):
    """Finding 11: a readout starts only if it ends inside its pair half; the harness waits for the boundary instead.
    Accepts-good: every one of the 144 halves still gets readouts."""
    rc, recs, period = _run_b(tmp_path, monkeypatch, 0.1)        # 6 s halves, ~14 readouts each
    bad, per_half = _half_straddles(recs, 0.1, period)
    assert rc == 0 and bad == []
    assert len(per_half) == 2 * 72 and min(per_half.values()) >= 10


def test_with_the_half_rule_off_readouts_straddle(tmp_path, monkeypatch):
    """Mutation control for finding 11: the one rule off, straddling readouts come back."""
    monkeypatch.setattr(R, "_fits_half", lambda ph, rel, est: True)
    rc, recs, period = _run_b(tmp_path, monkeypatch, 0.1)
    assert rc == 0 and _half_straddles(recs, 0.1, period)[0]


def test_the_half_rule_leaves_session_a_unchanged(tmp_path, monkeypatch):
    """Session A has no pair halves: its readout times and tags are the same with the rule on and off."""
    def key(recs):
        return [(r["t_s"], r["block"], r.get("phase"), r["stim"]) for r in recs if r["kind"] == "readout"]
    on = key(run(tmp_path / "on")[2])
    monkeypatch.setattr(R, "_fits_half", lambda ph, rel, est: True)
    assert on and key(run(tmp_path / "off")[2]) == on


# Review of PR #77, finding 1: _fits_half judges by an ESTIMATE (the longest earlier readout). A readout slower than every
# earlier one passes it and can still end past its half; the raw record must say so, and analysis must be able to drop it.
BLOCK_B = [{"id": 0, "seg": "waster", "dur_s": 12.0, "phases": [
    (0.0, 6.0, {"phase": "pair", "pair": 0, "half": "off"}, False, None),
    (6.0, 12.0, {"phase": "pair", "pair": 0, "half": "on"}, True, None)]}]
HALF = {"off": (0.0, 6.0), "on": (6.0, 12.0)}


class _TimedIO(R.ReplayIO):
    """ReplayIO whose n-th readout takes durs[n] virtual seconds (2.0 otherwise), so one can be slower than all before it."""

    def __init__(self, durs):
        super().__init__()
        self.durs = durs

    def readout(self, stim):
        i = self.n
        out = super().readout(stim)
        self.now += self.durs.get(i, 2.0) - self.period
        return out


def _timed_run(tmp_path, durs):
    io = _TimedIO(durs)
    s = R.Session(tmp_path / "raw.jsonl", io, STAMP, REG, BLOCK_B, io.clock)
    rc = s.run(0.0, {"alarm_cnt": 0, "margin_cnt": 0, "cyc_off_s": 0.0})
    return rc, R.read_records(tmp_path / "raw.jsonl")


def _crossing(rd, durs):
    """Readout indices whose [start, end] leaves their half (replay: the clock moves only inside readout())."""
    return [r["i"] for r in rd if not (HALF[r["half"]][0] - 1e-6 <= r["t_s"] - durs.get(r["i"], 2.0) and r["t_s"] <= HALF[r["half"]][1] + 1e-6)]


def test_a_readout_slower_than_every_earlier_one_is_flagged_and_dropped_from_the_valid_set(tmp_path):
    durs = {2: 3.5}                                   # reads 0 and 1 take 2.0 s; read 2 starts at 4.0 s (4 + 2 <= 6, admitted), ends 7.5 s
    rc, recs = _timed_run(tmp_path, durs)
    rd = [r for r in recs if r["kind"] == "readout"]
    assert rc == 0 and _crossing(rd, durs) == [2]
    assert [r["i"] for r in rd if r.get("overran_half")] == [2]            # the raw keeps it, tagged
    valid = [r for r in R.valid_readouts(recs) if r["kind"] == "readout"]
    assert 2 not in [r["i"] for r in valid] and _crossing(valid, durs) == []
    assert len(valid) == len(rd) - 1                                      # only that one is dropped; the others stay


def test_with_steady_readouts_nothing_is_flagged_and_valid_readouts_drops_nothing(tmp_path):
    rc, recs = _timed_run(tmp_path, {})
    rd = [r for r in recs if r["kind"] == "readout"]
    assert rc == 0 and rd and _crossing(rd, {}) == [] and not any(r.get("overran_half") for r in rd)
    assert [r for r in R.valid_readouts(recs) if r["kind"] == "readout"] == rd


def test_with_the_overrun_rule_off_a_crossing_readout_stays_in_the_valid_set(tmp_path, monkeypatch):
    """Mutation control: only _overran off (the estimate guard stays on), and the crossing readout is valid again."""
    monkeypatch.setattr(R, "_overran", lambda ph, rel_end: False)
    durs = {2: 3.5}
    rc, recs = _timed_run(tmp_path, durs)
    assert rc == 0 and _crossing([r for r in R.valid_readouts(recs) if r["kind"] == "readout"], durs) == [2]


def test_valid_readouts_also_applies_final_attempt(tmp_path):
    """The two filters compose: an abandoned attempt's readouts are dropped by the same call."""
    recs = [{"kind": "segment", "block": 0, "attempt": 1}, {"kind": "readout", "block": 0, "attempt": 0, "i": 0},
            {"kind": "readout", "block": 0, "attempt": 1, "i": 1}, {"kind": "readout", "block": 0, "attempt": 1, "i": 2, "overran_half": True},
            {"kind": "checkpoint", "block": 0, "attempt": 1, "i": 3}]
    assert [r["i"] for r in R.valid_readouts(recs) if r["kind"] == "readout"] == [1]


GUARD_FAULTS ={"reprogram": ["reprogram"], "alarm": ["alarm_state", "alarm_cnt"], "margin": ["margin"],
                "state": ["calibrated", "open"], "hot": ["hot"], "sysmon": ["sysmon"]}
OVERLAP = {"alarm_state": "state"}                                     # fault -> the second rule that also catches it
CASES = [(rule, f) for rule, fs in GUARD_FAULTS.items() for f in fs]


def _without(monkeypatch, name):
    monkeypatch.setattr(R, "RULES", tuple(r for r in R.RULES if r[0] != name))


def test_the_rule_table_is_the_guard():
    assert [r[0] for r in R.RULES] == list(GUARD_FAULTS) and R.guard.__doc__


@pytest.mark.parametrize("rule,fault", CASES)
def test_each_guard_rule_stops_and_not_with_that_rule_off(tmp_path, monkeypatch, rule, fault):
    """Finding 12: one mutation per RULE. The fault stops the run; with only its rule off it does not (the run goes on
    and ends, sysmon excepted: sysmon off for good leaves no recal temperature)."""
    rc, _, recs = run(tmp_path / "a", {fault: 30})
    assert rc == 3 and recs[-1]["kind"] == "stop", recs[-1]
    why = recs[-1]["reason"]
    _without(monkeypatch, rule)
    rc, _, recs = run(tmp_path / "b", {fault: 30})
    assert not any(r["kind"] == "stop" and r["reason"] == why for r in recs)
    if fault in OVERLAP:                                              # an ALARM state is also not QUARANTINED: the state rule catches it
        assert rc == 3 and recs[-1]["reason"].startswith("guard: state ALARM")
        _without(monkeypatch, OVERLAP[fault])
        rc, _, recs = run(tmp_path / "c", {fault: 30})
    assert recs[-1]["kind"] == "end"


@pytest.mark.parametrize("rule", list(GUARD_FAULTS))
def test_switching_one_rule_off_leaves_every_other_rule_on(tmp_path, monkeypatch, rule):
    """The pair of the per-rule mutation: each other rule's fault still stops, and a fault-free run still ends (accepts good)."""
    _without(monkeypatch, rule)
    assert run(tmp_path / "ok")[0] == 0
    for other, fs in GUARD_FAULTS.items():
        if other != rule:
            assert run(tmp_path / f"x_{other}", {fs[0]: 30})[0] == 3, other


@pytest.mark.parametrize("fault,rule", [("serial", "serial"), ("bitstream", "bitstream")])
def test_identity_stop_fires_at_the_next_block_and_not_with_that_check_off(tmp_path, monkeypatch, fault, rule):
    rc, _, recs = run(tmp_path / "a", {fault: 30})
    assert rc == 3 and "!=" in recs[-1]["reason"]
    monkeypatch.setattr(R, "ID_CHECKS", tuple(c for c in R.ID_CHECKS if c[0] != rule))
    assert run(tmp_path / "b", {fault: 30})[0] == 0
    other = "bitstream" if fault == "serial" else "serial"
    assert run(tmp_path / "c", {other: 30})[0] == 3                  # the other identity check is still on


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
    return raw_of(tmp_path), io.now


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


# ----------------------------------------------------------------------------- finding 7: last attempt of each block
def test_final_attempt_drops_the_abandoned_partial_of_a_resumed_block(tmp_path):
    raw, now = _crashed(tmp_path)
    io = R.ReplayIO(now=now + 5)
    assert R.resume_session(raw, io, io.clock) == 0
    recs = R.read_records(raw)
    nb = next(r["block"] for r in recs if r["kind"] == "abandoned_partial")
    keep = R.final_attempt(recs)
    rd = [r for r in keep if r["kind"] == "readout"]
    assert {r["attempt"] for r in rd if r["block"] == nb} == {1}
    assert all(r["attempt"] == (0 if r["block"] < nb else 1) for r in rd)          # later blocks run as attempt 1 too
    firsts = [r["i"] for r in rd]
    assert firsts == sorted(set(firsts))                              # no readout index twice, in order
    assert any(r["kind"] == "readout" and r["attempt"] == 0 and r["block"] == nb for r in recs)    # the raw keeps the partial
    assert len([r for r in recs if r["kind"] == "readout" and r["block"] == nb]) > len([r for r in rd if r["block"] == nb])


def test_final_attempt_mutation_counts_the_replayed_block_twice(tmp_path, monkeypatch):
    raw, now = _crashed(tmp_path)
    io = R.ReplayIO(now=now + 5)
    R.resume_session(raw, io, io.clock)
    recs = R.read_records(raw)
    mutated = [r for r in recs if r["kind"] == "readout"]            # mutation: no attempt filter
    assert len(mutated) > len([r for r in R.final_attempt(recs) if r["kind"] == "readout"])


# ----------------------------------------------------------------------------- finding 8: torn tail, crash before programmed
def test_resume_survives_a_torn_trailing_line(tmp_path, monkeypatch):
    raw, now = _crashed(tmp_path / "a")
    with open(raw, "ab") as f:
        f.write(b'{"kind": "readout", "i": 99999, "t_s": 12.')       # killed mid-write: no newline, not JSON
    io = R.ReplayIO(now=now + 5)
    assert R.resume_session(raw, io, io.clock) == 0
    recs = R.read_records(raw)
    assert recs[-1]["kind"] == "end" and sum(r["kind"] == "torn_line" for r in recs) == 1
    assert not any(r.get("i") == 99999 for r in R.final_attempt(recs))
    raw, now = _crashed(tmp_path / "b")
    with open(raw, "ab") as f:
        f.write(b'{"kind": "readout", "i": 99999, "t_s": 12.')
    monkeypatch.setattr(R, "read_records", lambda path, nbytes=None: __import__("vlsi.r3.host.cm_check_c", fromlist=["x"]).Recorder(path).records())
    with pytest.raises(json.JSONDecodeError):                        # mutation: strict reader, as before: data lost, no resume, no STOP
        R.resume_session(raw, R.ReplayIO(now=now + 5), lambda: now + 5)


def test_a_torn_line_inside_the_manifested_bytes_is_still_refused(tmp_path):
    raw, now = _crashed(tmp_path)
    hl = [json.loads(x) for x in raw.with_name(raw.name + ".sha256.jsonl").read_text().splitlines()]
    data = raw.read_bytes()
    raw.write_bytes(data[:hl[-1]["bytes"] - 5] + b"\n" + data[hl[-1]["bytes"] - 5:])    # inside the hashed prefix: the hash differs
    io = R.ReplayIO(now=now + 5)
    assert R.resume_session(raw, io, io.clock) == 3


def test_program_failure_is_an_abort_before_t0_not_a_stop(tmp_path, monkeypatch):
    """Owner ruling 2026-12-09: a programming failure before t0 is not a final STOP. It is an `abort` record (no data
    exists yet); the raw is void and a fresh `run` is allowed after the pre-flight again."""
    io = R.ReplayIO()
    io.program = lambda: (_ for _ in ()).throw(OSError("jtag gone"))
    rc, raw = R.start_session(io, tmp_path / "a", SCALE, io.clock, STAMP, REG)
    recs = R.read_records(raw)
    assert rc == 4 and recs[-1]["kind"] == "abort" and recs[-1]["before_t0"] is True and "jtag gone" in recs[-1]["reason"]
    assert not any(r["kind"] in ("programmed", "stop") for r in recs)
    assert json.loads(raw.with_name(raw.name + ".sha256.jsonl").read_text().splitlines()[-1])["what"] == "abort"
    io2 = R.ReplayIO()                                                                  # a fresh run afterwards is not refused
    rc2, raw2 = R.start_session(io2, tmp_path / "c", SCALE, io2.clock, STAMP, REG)
    assert rc2 == 0 and R.read_records(raw2)[-1]["kind"] == "end"
    with pytest.raises(R.Stop, match="aborted"):                                       # the void raw is never resumed
        R.resume_point(recs)
    monkeypatch.setattr(R.Session, "programme", lambda self, io: io.program())      # mutation: no handling, as before
    with pytest.raises(OSError):
        R.start_session(io, tmp_path / "b", SCALE, io.clock, STAMP, REG)
    assert not any(r["kind"] == "abort" for r in R.read_records(raw_of(tmp_path / "b")))


def test_interrupt_during_programming_is_recorded_then_reraised(tmp_path):
    io = R.ReplayIO()
    io.program = lambda: (_ for _ in ()).throw(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG)
    assert R.read_records(raw_of(tmp_path))[-1]["kind"] == "abort"


def test_resume_with_no_programmed_record_is_a_stop_not_a_traceback(tmp_path):
    io = R.ReplayIO()
    io.program = lambda: (_ for _ in ()).throw(BaseException("killed"))      # a kill leaves start + its manifest line only
    with pytest.raises(BaseException):
        R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG)
    raw = raw_of(tmp_path)
    recs = R.read_records(raw)
    raw.write_bytes("".join(json.dumps(r) + "\n" for r in recs if r["kind"] == "start").encode())    # as if killed before the stop was written
    hl = raw.with_name(raw.name + ".sha256.jsonl")
    hl.write_text(json.dumps({"block": None, "what": "start", "bytes": raw.stat().st_size, "sha256": R.sha_prefix(raw, raw.stat().st_size)}) + "\n")
    io2 = R.ReplayIO(now=5.0)
    assert R.resume_session(raw, io2, io2.clock) == 3
    assert "programmed" in R.read_records(raw)[-1]["reason"]


# ----------------------------------------------------------------------------- finding 9: one harness per board
def test_second_instance_is_refused_and_a_killed_holder_does_not_block_resume(tmp_path):
    with R.single_instance():
        assert pytest.raises(R.Busy, R.single_instance().__enter__)
        io = R.ReplayIO()
        assert R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG) == (2, None) and not list(tmp_path.iterdir())
    code = ("import sys; from vlsi.r3.host import r3_session as R; from pathlib import Path\n"
            "R.LOCK = Path(sys.argv[1]); cm = R.single_instance(); cm.__enter__(); print('held', flush=True); sys.stdin.read()")
    p = subprocess.Popen([sys.executable, "-c", code, str(R.LOCK)], cwd=V.REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"
    with pytest.raises(R.Busy):                                      # another PROCESS holds it
        R.single_instance().__enter__()
    p.kill()
    p.wait()
    with R.single_instance():                                        # the OS released it with the process: resume is allowed
        pass


def test_instance_lock_off_lets_two_sessions_share_the_board(tmp_path, monkeypatch):
    import contextlib
    monkeypatch.setattr(R, "single_instance", contextlib.nullcontext)       # mutation: no lock
    with R.single_instance():
        io = R.ReplayIO()
        assert R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG)[0] == 0


# ----------------------------------------------------------------------------- K1: Session B starts only after a complete Session A
def _session_a(tmp_path):
    return run(tmp_path, session="A")[1]


def _b(tmp_path, after, reg=REG, today="2099-01-01"):
    io = R.ReplayIO()
    return R.start_session(io, tmp_path, SCALE, io.clock, STAMP, reg, session="B", after=after, today=today)


def test_session_b_needs_session_a(tmp_path):
    io = R.ReplayIO()
    assert R.start_session(io, tmp_path / "x", SCALE, io.clock, STAMP, REG, session="B") == (2, None)


def test_session_b_runs_after_a_complete_session_a_on_another_day(tmp_path):
    a = _session_a(tmp_path / "a")
    rc, raw = _b(tmp_path / "b", a)
    recs = R.read_records(raw)
    assert rc == 0 and recs[0]["session"] == "B" and recs[0]["session_a_raw_sha256"] == R.sha_prefix(a, a.stat().st_size)


def _truncate_to_last_checkpoint(a):
    hl = a.with_name(a.name + ".sha256.jsonl")
    rows = [json.loads(x) for x in hl.read_text().splitlines()]
    cut = next(r for r in reversed(rows) if r["what"] == "checkpoint")
    a.write_bytes(a.read_bytes()[:cut["bytes"]])
    hl.write_text("".join(json.dumps(r) + "\n" for r in rows[:rows.index(cut) + 1]))


def _stopped_a(tmp_path):
    return run(tmp_path, {"hot": 30}, session="A")[1]


def _flip_a_byte(a):
    b = bytearray(a.read_bytes())
    b[len(b) // 2] ^= 1
    a.write_bytes(bytes(b))


B_RULES = {                       # rule name -> (how Session A is spoiled, B's other arguments)
    "ended": (_truncate_to_last_checkpoint, {}),
    "stopped": (None, {}),
    "manifest": (_flip_a_byte, {}),
    "registration": (None, {"reg": "2" * 40}),
    "plan": (None, {}),
    "separate_day": (None, {}),   # today = Session A's own recorded day, set in the test (not at import: midnight flake)
}


@pytest.mark.parametrize("rule", list(B_RULES))
def test_each_session_b_start_rule_refuses_and_not_with_that_rule_off(tmp_path, monkeypatch, rule):
    """Per rule: the spoiled Session A (or day, or registration) is refused with nothing written; with only that rule off
    it starts; and the accepts-good case above starts with every rule on."""
    spoil, kw = B_RULES[rule]
    a = _stopped_a(tmp_path / "a") if rule == "stopped" else _session_a(tmp_path / "a")
    if spoil:
        spoil(a)
    if rule == "separate_day":
        kw = {"today": R.read_records(a)[0]["date_local"]}
    if rule == "plan":
        monkeypatch.setattr(R, "RECAL_R_MIN", (2, 5, 10, 5, 10, 2, 10, 2, 6))        # the registered plan changed since A ran
    assert _b(tmp_path / "b", a, **kw) == (2, None)
    assert not (tmp_path / "b").exists() or not any((tmp_path / "b").iterdir())          # nothing written
    name = "ended" if rule == "stopped" else rule                    # a STOP is a not-ended session: one rule covers both
    monkeypatch.setattr(R, "A_RULES", tuple(r for r in R.A_RULES if r[0] != name))
    assert _b(tmp_path / "c", a, **kw)[0] == 0, rule


def test_session_b_refuses_a_session_b_raw_as_its_precondition(tmp_path, monkeypatch):
    a = _session_a(tmp_path / "a")
    with monkeypatch.context() as m:
        m.setattr(R, "A_RULES", ())                                  # to get a Session B raw at all
        b = _b(tmp_path / "b", a)[1]
    assert _b(tmp_path / "c", b) == (2, None)                        # its plan SHA is B's, not A's


def test_two_crashes_in_different_blocks_get_distinct_attempts(tmp_path):
    """Reviewer finding: the second resume (a later block) must not reuse attempt 1, or final_attempt keeps both partials."""
    raw, now = _crashed(tmp_path, at=100)
    io = R.ReplayIO(now=now + 5)
    io.n = 100
    orig = io.readout

    def readout(stim):
        if io.n == 330:
            raise KeyboardInterrupt
        return orig(stim)
    io.readout = readout
    with pytest.raises(KeyboardInterrupt):
        R.resume_session(raw, io, io.clock)
    io2 = R.ReplayIO(now=io.now + 5)
    assert R.resume_session(raw, io2, io2.clock) == 0
    recs = R.read_records(raw)
    ab = [r for r in recs if r["kind"] == "abandoned_partial"]
    assert len(ab) == 2 and ab[0]["attempt"] == 0 and ab[1]["attempt"] == 1 and ab[0]["block"] < ab[1]["block"]
    rd = [r for r in R.final_attempt(recs) if r["kind"] == "readout"]
    assert [r["i"] for r in rd] == sorted({r["i"] for r in rd})
    assert {r["attempt"] for r in rd if r["block"] == ab[1]["block"]} == {2}


def test_link_loss_right_after_programming_is_a_recorded_stop(tmp_path):
    io = R.ReplayIO()
    io.counters = lambda: (_ for _ in ()).throw(OSError("link"))
    rc, raw = R.start_session(io, tmp_path, SCALE, io.clock, STAMP, REG)
    assert rc == 3 and R.read_records(raw)[-1]["kind"] == "stop"


@pytest.mark.parametrize("ports, want", [
    ([("COM3", "210292B578F2B")], True),                          # the host link is channel B of the registered board
    ([("COM3", "999999B578F2B")], False),                         # another board
    ([], None),                                                   # no board attached: raises, so _call retries it (RC-R3-17)
])
def test_hw_serial_is_the_registered_channel_a_serial(monkeypatch, ports, want):
    """RC-R3-15: HwIO.serial() on the real host path (only the port list is faked). On 2026-12-09 the board's channel-B
    port read 210292B578F2B, the old code returned 210292B578F2, and start A refused against SERIAL 210292B578F2A."""
    import types

    from serial.tools import list_ports

    from vlsi.r3.host import r3_hw  # noqa: F401 -- puts hl_driver on sys.path
    import hl_driver
    fake = [types.SimpleNamespace(device=d, serial_number=sn) for d, sn in ports]
    monkeypatch.setattr(list_ports, "comports", lambda: fake)
    monkeypatch.setattr(hl_driver, "find_port", lambda: fake[0].device if fake else None)
    if want is None:
        with pytest.raises(RuntimeError, match="not enumerated"):
            R.HwIO.__new__(R.HwIO).serial()
        return
    assert (R.HwIO.__new__(R.HwIO).serial() == R.SERIAL) is want

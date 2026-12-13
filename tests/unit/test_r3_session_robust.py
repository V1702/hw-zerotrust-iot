"""C-36 / RC-R3-17: only a real board event may STOP an R3 session (docs/r3_session_failure_modes.md).

The real HwIO -> R3Board -> D.burst -> frozen_window path runs over a live-register fake board on a virtual clock
(tests/unit/r3_fake_board.py). Each recovery has a test that fails with it switched off. SW tier, never evidence."""
import json
import time
import types

import pytest

from tests.unit import r3_fake_board as F
from vlsi.r3.host import cm_check_c, r3_hw
from vlsi.r3.host import cm_check_d as D
from vlsi.r3.host import r3_session as R

STAMP = {"git_sha": "0" * 40, "batch_nonce": "fake"}
REG = "1" * 40
SCALE = 0.004                    # ~158 virtual s, ~550 readouts


@pytest.fixture(autouse=True)
def _lock(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "LOCK", tmp_path.parent / f"{tmp_path.name}.lock")


@pytest.fixture
def board(monkeypatch):
    bd = F.Board(cyc_off_s=170.0)          # the low word carries 1.8 s into the session
    F.install(monkeypatch, bd)
    return bd


def recs_of(raw):
    return R.read_records(raw)


def go(tmp_path, bd, io=None, scale=SCALE, clock=None):
    io = io or F.hwio(bd)
    rc, raw = R.start_session(io, tmp_path, scale, clock or io.clock, STAMP, REG)
    return rc, recs_of(raw)


def ended(rc, recs):
    return rc == 0 and recs[-1]["kind"] == "end" and not any(r["kind"] == "stop" for r in recs)


# --------------------------------------------------------------------------- the live-register path
def test_session_over_live_registers_runs_to_the_end_across_counter_carries(tmp_path, board):
    board.tear = True
    rc, recs = go(tmp_path, board)
    assert ended(rc, recs), recs[-1]
    assert board.tears >= 1 and sum(r["kind"] == "readout" for r in recs) > 300
    assert len([r for r in recs if r["kind"] == "checkpoint"]) == 11


def test_the_3ce63f3_parent_torn_read_stops_the_same_run(tmp_path, board, monkeypatch):
    board.tear = True
    monkeypatch.setattr(r3_hw.R3Board, "cycles", lambda self: self.rd(r3_hw.R_CYC_LO) | self.rd(r3_hw.R_CYC_HI) << 32)   # 4be10cf: lo, then hi
    rc, recs = go(tmp_path, board)
    assert rc == 3 and "reprogram or power loss" in recs[-1]["reason"]


def test_rd_hilo_is_bounded_when_the_high_word_never_settles():
    class HL:
        n = 0

        def read_reg(self, a):
            HL.n += 1
            return HL.n
    with pytest.raises(RuntimeError, match="high word"):
        r3_hw.R3Board(HL()).cycles()
    assert HL.n < 100


def test_burst_raises_instead_of_hanging_when_the_workload_never_stops(board):
    b = r3_hw.R3Board.open()
    board.stuck_wl = True
    with pytest.raises(RuntimeError, match="workload"):
        D.burst(b, 0.25)


# --------------------------------------------------------------------------- link: backoff, reopen, retry records
def test_a_short_usb_stall_is_ridden_out_by_the_backoff(tmp_path, board):
    board.events.append((board.t + 60, lambda bd: setattr(bd, "down_until", bd.t + 0.5)))
    rc, recs = go(tmp_path, board)
    assert ended(rc, recs), recs[-1]
    assert [r["try"] for r in recs if r["kind"] == "retry"] == [1]


def test_without_the_backoff_the_same_stall_is_a_stop(tmp_path, board, monkeypatch):
    monkeypatch.setattr(R, "RETRY_WAIT_S", (0.0, 0.0))
    board.events.append((board.t + 60, lambda bd: setattr(bd, "down_until", bd.t + 0.5)))
    rc, recs = go(tmp_path, board)
    assert rc == 3 and "link loss" in recs[-1]["reason"]


def test_a_dead_handle_is_healed_by_reopening_the_link(tmp_path, board):
    board.events.append((board.t + 60, lambda bd: setattr(bd, "dead", True)))
    rc, recs = go(tmp_path, board)
    assert ended(rc, recs), recs[-1]
    assert board.links == 2 and any(r["kind"] == "retry" for r in recs)


def test_without_the_reopen_a_dead_handle_is_a_stop(tmp_path, board, monkeypatch):
    monkeypatch.setattr(R.HwIO, "recover", lambda self: None)
    board.events.append((board.t + 60, lambda bd: setattr(bd, "dead", True)))
    rc, recs = go(tmp_path, board)
    assert rc == 3 and "link loss" in recs[-1]["reason"]


def test_a_real_power_loss_still_stops_after_three_tries(tmp_path, board, monkeypatch):
    io = F.hwio(board)
    monkeypatch.setattr(r3_hw.R3Board, "open", classmethod(lambda cls: (_ for _ in ()).throw(RuntimeError("no COM port"))))
    board.events.append((board.t + 60, lambda bd: setattr(bd, "dead", True)))
    rc, recs = go(tmp_path, board, io)
    assert rc == 3 and "link loss" in recs[-1]["reason"]
    assert [r["try"] for r in recs if r["kind"] == "retry"][-3:] == [1, 2, 3]


def test_a_frozen_ring_is_one_stop_naming_the_ring_with_no_retries(tmp_path, board):
    board.events.append((board.t + 60, lambda bd: setattr(bd, "frozen", True)))
    rc, recs = go(tmp_path, board)
    assert rc == 3 and "freeze ring" in recs[-1]["reason"] and not any(r["kind"] == "retry" for r in recs)


# --------------------------------------------------------------------------- identity, HEAD
@pytest.mark.parametrize("ports", [[], [("COM3", "")]])
def test_an_enumeration_miss_raises_so_it_is_retried(monkeypatch, ports):
    import types

    from serial.tools import list_ports

    import hl_driver
    fake = [types.SimpleNamespace(device=d, serial_number=sn) for d, sn in ports]
    monkeypatch.setattr(list_ports, "comports", lambda: fake)
    monkeypatch.setattr(hl_driver, "find_port", lambda: fake[0].device if fake else None)
    with pytest.raises(RuntimeError, match="not enumerated"):
        R.HwIO.__new__(R.HwIO).serial()


def test_an_enumeration_miss_mid_run_is_not_a_stop(tmp_path, board):
    io = F.hwio(board)
    n = [0]

    def serial():
        n[0] += 1
        if n[0] == 3:
            raise RuntimeError("board not enumerated")
        return R.SERIAL
    io.serial = serial
    rc, recs = go(tmp_path, board, io)
    assert ended(rc, recs), recs[-1]


def test_a_wrong_board_still_stops(tmp_path, board):
    io = F.hwio(board)
    n = [0]

    def serial():
        n[0] += 1
        return R.SERIAL if n[0] < 3 else "OTHERBOARD"
    io.serial = serial
    rc, recs = go(tmp_path, board, io)
    assert rc == 3 and "board serial" in recs[-1]["reason"]


@pytest.mark.parametrize("fails, tries, want", [(1, 3, 0), (3, 3, 3), (1, 1, 3)])
def test_the_end_head_check_retries_a_failed_git_call(tmp_path, board, monkeypatch, fails, tries, want):
    monkeypatch.setattr(R, "HEAD_TRIES", tries)
    io = F.hwio(board)
    n = [0]

    def head():
        n[0] += 1
        if n[0] <= fails:
            raise RuntimeError("git rev-parse failed, rc 128: out of memory")
        return STAMP["git_sha"]
    io.head = head
    rc, recs = go(tmp_path, board, io)
    assert rc == want
    assert (recs[-1]["kind"] == "end") is (want == 0)


# --------------------------------------------------------------------------- sysmon
def test_a_dead_vivado_sysmon_is_restarted_and_the_run_goes_on(tmp_path, board):
    board.events.append((board.t + 60, lambda bd: setattr(bd, "vivado_dead", True)))
    rc, recs = go(tmp_path, board)
    assert ended(rc, recs), recs[-1]
    gaps = [r["env"] for r in recs if r["kind"] == "readout" and r["env"]["temp_c"] is None]
    assert len(gaps) == 1 and gaps[0]["sysmon_restart"] == "ok"


def test_without_the_restart_a_dead_vivado_is_a_sysmon_stop(tmp_path, board, monkeypatch):
    monkeypatch.setattr(R.HwIO, "_restart_sysmon", lambda self: "off")
    board.events.append((board.t + 60, lambda bd: setattr(bd, "vivado_dead", True)))
    rc, recs = go(tmp_path, board)
    assert rc == 3 and "sysmon" in recs[-1]["reason"]


def test_three_real_sysmon_failures_in_a_row_still_stop(tmp_path, board):
    board.events.append((board.t + 60, lambda bd: setattr(bd, "sysmon_fail", 10 ** 6)))
    rc, recs = go(tmp_path, board)
    assert rc == 3 and "sysmon" in recs[-1]["reason"]


# --------------------------------------------------------------------------- resume across a wall-clock step
class Crash(BaseException):
    pass


def _steady_on(board, monkeypatch, step):
    """time.monotonic = the board's virtual time (QPC since host boot); time.time = it + epoch + step[0] (NTP)."""
    monkeypatch.setattr(R.time, "monotonic", lambda: board.t)
    monkeypatch.setattr(R.time, "time", lambda: board.t + 1.7e9 + step[0])
    monkeypatch.setattr(R, "_W0", R.time.time())
    monkeypatch.setattr(R, "_M0", R.time.monotonic())


def _crash_then_resume(tmp_path, board, monkeypatch, step_s):
    step = [0.0]
    _steady_on(board, monkeypatch, step)
    board.events.append((board.t + 100, lambda bd: bd.fail_next.append(Crash())))
    with pytest.raises(Crash):
        R.start_session(F.hwio(board, clock=R.steady_clock), tmp_path, SCALE, R.steady_clock, STAMP, REG)
    raw = next(x for x in tmp_path.glob("*.jsonl") if not x.name.endswith(".sha256.jsonl"))
    board.t += 45.0                                    # the host was down 45 s; the board kept counting
    step[0] = step_s                                   # and NTP stepped the wall clock meanwhile
    monkeypatch.setattr(R, "_W0", R.time.time())       # the resume is a new process: steady_clock re-anchors
    monkeypatch.setattr(R, "_M0", R.time.monotonic())
    return R.resume_session(raw, F.hwio(board, clock=R.steady_clock)), recs_of(raw)


def test_a_wall_step_between_crash_and_resume_is_not_a_stop(tmp_path, board, monkeypatch):
    rc, recs = _crash_then_resume(tmp_path, board, monkeypatch, 30.0)
    assert ended(rc, recs), recs[-1]
    span = sum(b["dur_s"] for b in R.plan(SCALE, "A"))
    assert span < recs[-1]["t_s"] < span + 300                            # time since programming, not an epoch
    assert any(r["kind"] == "resumed" and r.get("clock") == "monotonic" for r in recs)


def test_without_the_monotonic_resume_the_same_step_stops(tmp_path, board, monkeypatch):
    monkeypatch.setattr(R, "resume_clock", lambda prog, clock: clock)
    rc, recs = _crash_then_resume(tmp_path, board, monkeypatch, 30.0)
    assert rc == 3 and "same boot" in recs[-1]["reason"]


@pytest.mark.parametrize("mono, wall, want", [
    (5000.0, 4000.0, "monotonic"),         # same boot, a +30 s step: mono 4000 s, wall 4030 s since t0
    (500.0, 4000.0, "wall"),               # rebooted: QPC restarted below mono_t0
    (1300.0, 4000.0, "wall"),              # rebooted long enough ago that QPC passed mono_t0: disagree by > 300 s
])
def test_resume_clock_uses_the_monotonic_clock_only_within_one_host_boot(monkeypatch, mono, wall, want):
    monkeypatch.setattr(R.time, "monotonic", lambda: mono)
    monkeypatch.setattr(R.time, "time", lambda: 1e9 + wall + (30.0 if want == "monotonic" else 0.0))
    clk = R.resume_clock({"t0": 1e9, "mono_t0": 1000.0}, R.steady_clock)
    assert (clk is not R.steady_clock) is (want == "monotonic")
    if want == "monotonic":
        assert clk() - 1e9 == pytest.approx(4000.0)
    assert R.resume_clock({"t0": 1e9}, R.steady_clock) is R.steady_clock          # a raw from before RC-R3-17


# --------------------------------------------------------------------------- host
@pytest.mark.parametrize("rule, patch, want", [
    ("ac", ("_ac_online", lambda: False), "AC"),
    ("reboot", ("_reboot_pending", lambda: True), "reboot"),
    ("disk", ("_free_bytes", lambda p: 10 ** 9), "free"),
])
def test_session_preflight_refuses_and_not_with_that_rule_off(monkeypatch, rule, patch, want):
    monkeypatch.setattr(R, "_ac_online", lambda: True)
    monkeypatch.setattr(R, "_reboot_pending", lambda: False)
    monkeypatch.setattr(R, "_free_bytes", lambda p: 10 ** 12)
    assert R.session_host_problems() == []
    monkeypatch.setattr(R, patch[0], patch[1])
    why = R.session_host_problems()
    assert len(why) == 1 and want in why[0]
    monkeypatch.setattr(R, "SESSION_HOST_RULES", tuple(x for x in R.SESSION_HOST_RULES if x[0] != rule))
    assert R.session_host_problems() == []


def test_a_probe_that_fails_is_a_refusal(monkeypatch):
    monkeypatch.setattr(R, "_ac_online", lambda: (_ for _ in ()).throw(OSError("no power API")))
    monkeypatch.setattr(R, "_reboot_pending", lambda: False)
    monkeypatch.setattr(R, "_free_bytes", lambda p: 10 ** 12)
    assert any("cannot check" in w for w in R.session_host_problems())


@pytest.mark.parametrize("cmd", [["run", "A"], ["resume", "x.jsonl"]])
def test_run_and_resume_keep_the_host_awake_and_check_the_session_preflight(monkeypatch, cmd):
    calls = []
    monkeypatch.setattr(R.DL, "host_problems", lambda f: [])
    monkeypatch.setattr(R.DL, "host_facts", lambda: {})
    monkeypatch.setattr(R, "session_host_problems", lambda resume=False: calls.append("pre") or [])
    monkeypatch.setattr(R, "keep_awake", lambda: calls.append("awake") or True)
    monkeypatch.setattr(R, "run_checkout_problems", lambda: [])

    class IO:
        def attach(self):
            calls.append("attach")

        def close(self):
            pass
    monkeypatch.setattr(R, "HwIO", IO)
    monkeypatch.setattr(R, "start_session", lambda *a, **k: (0, None))
    monkeypatch.setattr(R, "resume_session", lambda *a, **k: 0)
    assert R.main(cmd) == 0
    assert calls[:2] == ["pre", "awake"]
    monkeypatch.setattr(R, "session_host_problems", lambda resume=False: ["on battery"])
    assert R.main(cmd) == 2


def test_recorder_append_survives_a_briefly_held_file(tmp_path, monkeypatch):
    real, n = open, [0]

    def flaky(*a, **k):
        n[0] += 1
        if n[0] <= 2:
            raise PermissionError(13, "The process cannot access the file")
        return real(*a, **k)
    monkeypatch.setattr(cm_check_c, "open", flaky, raising=False)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    p = tmp_path / "r.jsonl"
    cm_check_c.Recorder(p).append({"kind": "x"})
    assert json.loads(p.read_text()) == {"kind": "x"} and n[0] == 3


# --------------------------------------------------------------------------- Session B pair halves after a recovery
def _session_b_halves(tmp_path, board, monkeypatch, scale=0.05):
    """Session B on the fake board, a Vivado death in the waster segment; a restart costs 70 s x scale (longer than a
    60 s x scale half). Returns the readout count of each pair half after the restart, by (pair, half)."""
    monkeypatch.setattr(R, "session_a_problems", lambda *a: [])
    board.sysmon_start_s = 70.0 * scale
    io = F.hwio(board)
    t_waster = board.t + 1800 * scale + 60.0 * scale * 20
    board.events.append((t_waster, lambda bd: setattr(bd, "vivado_dead", True)))
    a = tmp_path / "a" / "a.jsonl"                                   # the Session A rules are patched out; its bytes are hashed
    a.parent.mkdir()
    a.write_text("{}\n")
    rc, raw = R.start_session(io, tmp_path, scale, io.clock, STAMP, REG, session="B", after=a, today="2099-01-01")
    recs = recs_of(raw)
    assert rc == 0 and recs[-1]["kind"] == "end", recs[-1]
    rd = R.final_attempt(recs)                                        # the restart's own readout overran its half
    at = next(i for i, r in enumerate(rd) if r["kind"] == "readout" and "sysmon_restart" in r["env"])
    later = {}
    for r in rd[at + 1:]:
        if r["kind"] == "readout" and r.get("phase") == "pair" and not r.get("overran_half"):
            later[(r["pair"], r["half"])] = later.get((r["pair"], r["half"]), 0) + 1
    return later


def test_a_slow_recovery_does_not_starve_the_later_session_b_halves(tmp_path, board, monkeypatch):
    later = _session_b_halves(tmp_path, board, monkeypatch)
    pairs = {p for p, _ in later}
    assert len(pairs) > 40 and all(later.get((p, h), 0) >= 3 for p in sorted(pairs)[1:] for h in ("on", "off"))


def test_with_recoveries_counted_in_the_estimate_the_later_halves_starve(tmp_path, board, monkeypatch):
    monkeypatch.setattr(R, "_clean_readout", lambda x, retried: True)        # mutation: every readout sets est
    later = _session_b_halves(tmp_path, board, monkeypatch)
    assert sum(later.values()) < 5


@pytest.mark.parametrize("resume, refused", [(False, True), (True, False)])
def test_a_pending_reboot_refuses_a_run_but_never_a_resume(monkeypatch, resume, refused):
    monkeypatch.setattr(R, "_ac_online", lambda: True)
    monkeypatch.setattr(R, "_reboot_pending", lambda: True)
    monkeypatch.setattr(R, "_free_bytes", lambda p: 10 ** 12)
    assert bool(R.session_host_problems(resume=resume)) is refused
    monkeypatch.setattr(R, "_ac_online", lambda: False)                  # AC and disk still apply on resume
    assert any("battery" in w for w in R.session_host_problems(resume=resume))


def test_main_passes_resume_to_the_session_preflight(monkeypatch):
    seen = []
    monkeypatch.setattr(R.DL, "host_problems", lambda f: [])
    monkeypatch.setattr(R.DL, "host_facts", lambda: {})
    monkeypatch.setattr(R, "session_host_problems", lambda resume=False: seen.append(resume) or ["x"])
    monkeypatch.setattr(R, "run_checkout_problems", lambda: [])
    R.main(["run", "A"]), R.main(["resume", "x.jsonl"])
    assert seen == [False, True]


# --------------------------------------------------------------------------- the run is on the registered code only
@pytest.mark.parametrize("head, reg, dirty, ok", [("a" * 40, "a" * 40, "", True), ("b" * 40, "a" * 40, "", False),
                                                  ("a" * 40, "a" * 40, " M vlsi/r3/host/r3_session.py", False)])
def test_the_run_checkout_must_be_the_registration_commit_and_clean(monkeypatch, head, reg, dirty, ok):
    monkeypatch.setattr(R, "registration_sha", lambda: reg)
    monkeypatch.setattr(R.V, "_git", lambda *a: head if a[:1] == ("rev-parse",) else dirty)
    assert (R.run_checkout_problems() == []) is ok


def test_a_registration_error_is_a_checkout_problem_not_a_traceback(monkeypatch):
    monkeypatch.setattr(R, "registration_sha", lambda: (_ for _ in ()).throw(RuntimeError("registered docs changed")))
    assert any("registered docs changed" in w for w in R.run_checkout_problems())


def test_run_and_start_refuse_off_the_registration_commit(monkeypatch):
    started = []
    monkeypatch.setattr(R, "run_checkout_problems", lambda: ["HEAD x is not the registration commit y"])
    monkeypatch.setattr(R.DL, "host_problems", lambda f: [])
    monkeypatch.setattr(R.DL, "host_facts", lambda: {})
    monkeypatch.setattr(R, "session_host_problems", lambda resume=False: [])
    monkeypatch.setattr(R, "keep_awake", lambda: True)
    monkeypatch.setattr(R, "start_session", lambda *a, **k: started.append(1) or (0, None))
    monkeypatch.setattr(R.subprocess, "Popen", lambda *a, **k: started.append(2))
    monkeypatch.setattr(R, "HwIO", lambda: types.SimpleNamespace(close=lambda: None))
    assert R.main(["run", "A"]) == 2 and R.main(["start", "A"]) == 2 and started == []
    monkeypatch.setattr(R, "run_checkout_problems", lambda: [])                    # control: the same run proceeds
    assert R.main(["run", "A"]) == 0 and started == [1]


PF = ("checkout", "nonce", "host", "session host", "bitstreams", "board serial", "session tests")


def _preflight_ok(monkeypatch):
    for name in PF:
        monkeypatch.setitem(R.PREFLIGHT_CHECKS, name, lambda: None)


def test_preflight_runs_every_check_and_says_go(monkeypatch, capsys):
    _preflight_ok(monkeypatch)
    assert tuple(R.PREFLIGHT_CHECKS) == PF
    assert R.main(["preflight"]) == 0 and "PREFLIGHT GO" in capsys.readouterr().out


@pytest.mark.parametrize("bad", PF)
def test_any_failed_preflight_check_is_no_go(monkeypatch, capsys, bad):
    _preflight_ok(monkeypatch)
    monkeypatch.setitem(R.PREFLIGHT_CHECKS, bad, lambda: "broken")
    assert R.main(["preflight"]) == 2
    out = capsys.readouterr().out
    assert "NO GO" in out and f"FAIL {bad}: broken" in out


def test_a_preflight_check_that_raises_is_a_fail(monkeypatch, capsys):
    _preflight_ok(monkeypatch)
    monkeypatch.setitem(R.PREFLIGHT_CHECKS, "board serial", lambda: (_ for _ in ()).throw(OSError("no port")))
    assert R.main(["preflight"]) == 2 and "FAIL board serial: OSError: no port" in capsys.readouterr().out


def test_preflight_bitstream_check_hashes_both_files(monkeypatch, tmp_path):
    prod, enrol = tmp_path / "p.bit", tmp_path / "e.bit"
    prod.write_bytes(b"x")
    monkeypatch.setattr(R, "BITSTREAM", prod)
    monkeypatch.setattr(R, "ENROL_BIT", enrol)
    assert "sha256" in R._pf_bitstreams()                                          # wrong hash
    monkeypatch.setattr(R, "BITSTREAM_SHA", R.hashlib.sha256(b"x").hexdigest())
    assert "e.bit missing" in R._pf_bitstreams()                                   # enrol missing
    enrol.write_bytes(b"y")
    assert R._pf_bitstreams() is None

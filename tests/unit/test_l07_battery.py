"""C-41: the L-07 run needs AC at the start only if the battery is under 50 %, and pauses (never stops) under 25 % unplugged."""
import json

import pytest

from vlsi.r3.host import l07_session as L
from vlsi.r3.host import r3_session as S
from tests.unit.test_l07_session import Rig, STAMP, fake_export_is_the_build  # noqa: F401 (autouse)


class Power:
    """A fake GetSystemPowerStatus: a list of (ac, pct) read one per call (the last repeats)."""

    def __init__(self, *seq):
        self.seq, self.n = list(seq), 0

    def __call__(self):
        self.n += 1
        return self.seq[min(self.n - 1, len(self.seq) - 1)]


def bounded(slept):
    """A fake sleep that fails a pause that never ends (a mutated guard must fail the test, not hang it)."""
    def sleep(s):
        slept.append(s)
        assert len(slept) < 20, "pause never ended"
    return sleep


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(S, "_reboot_pending", lambda: False)
    monkeypatch.setattr(S, "_free_bytes", lambda p: 10 ** 12)


def problems(monkeypatch, status, resume=False):
    monkeypatch.setattr(S, "power_status", status)
    return L.session_host_problems(resume=resume)


# ---- start: AC, or battery >= 50 %
@pytest.mark.parametrize("ac, pct, ok", [(True, 10, True), (True, 100, True), (False, 50, True), (False, 80, True),
                                         (False, 49, False), (False, 5, False), (False, None, False)])
def test_start_accepts_ac_or_half_a_battery(monkeypatch, ac, pct, ok):
    assert (problems(monkeypatch, lambda: (ac, pct)) == []) is ok


def test_start_refusal_is_the_rule_not_something_else(monkeypatch):
    why = problems(monkeypatch, lambda: (False, 30))
    assert len(why) == 1 and "battery 30 %" in why[0]
    monkeypatch.setattr(L, "L07_HOST_RULES", tuple(r for r in L.L07_HOST_RULES if r[0] != "power"))   # guard off
    assert problems(monkeypatch, lambda: (False, 30)) == []


def test_a_power_probe_that_fails_refuses_the_start(monkeypatch):
    def boom():
        raise OSError("no power API")
    assert any("cannot check" in w for w in problems(monkeypatch, boom))


def test_resume_does_not_refuse_on_power_the_watcher_pauses_instead(monkeypatch):
    assert problems(monkeypatch, lambda: (False, 10), resume=True) == []
    assert problems(monkeypatch, lambda: (False, 10), resume=False) != []


def test_the_shared_session_rule_still_wants_ac(monkeypatch):
    monkeypatch.setattr(S, "power_status", lambda: (False, 90))
    assert any("AC adapter" in w for w in S.session_host_problems())      # r3_session sessions are unchanged


def test_other_session_rules_still_apply_to_l07(monkeypatch):
    monkeypatch.setattr(S, "_reboot_pending", lambda: True)
    assert any("reboot" in w for w in problems(monkeypatch, lambda: (True, 100)))


# ---- the watcher
def gate(tmp_path, monkeypatch, power, **kw):
    monkeypatch.setattr(S, "power_status", power)
    slept = []
    monkeypatch.setattr(L, "pause_sleep", bounded(slept))
    raw = tmp_path / "raw.jsonl"
    L.power_gate(raw, "blk", **kw)
    log = [json.loads(x) for x in (tmp_path / "raw.jsonl.power.ndjson").read_text().splitlines()]
    return slept, log


@pytest.mark.parametrize("ac, pct", [(True, 3), (False, 25), (False, 90)])
def test_no_pause_on_ac_or_at_25_percent_or_more(tmp_path, monkeypatch, ac, pct):
    slept, log = gate(tmp_path, monkeypatch, lambda: (ac, pct))
    assert slept == [] and len(log) == 1 and log[0]["block"] == "blk" and log[0]["paused"] is False


def test_pause_below_25_percent_unplugged_until_ac_returns(tmp_path, monkeypatch):
    slept, log = gate(tmp_path, monkeypatch, Power((False, 24), (False, 20), (True, 20)))
    assert len(slept) == 2
    assert [x["paused"] for x in log] == [True, True, False] and [x["ac"] for x in log] == [False, False, True]


def test_pause_ends_when_the_battery_recovers_without_ac(tmp_path, monkeypatch):
    slept, _ = gate(tmp_path, monkeypatch, Power((False, 10), (False, 30)))
    assert len(slept) == 1


def test_watcher_guard_off_does_not_pause(tmp_path, monkeypatch):
    slept, _ = gate(tmp_path, monkeypatch, Power((False, 5)), pause=False)
    assert slept == []


def test_a_failed_power_read_is_logged_and_never_stops_or_blocks(tmp_path, monkeypatch):
    def boom():
        raise OSError("x")
    slept, log = gate(tmp_path, monkeypatch, boom)
    assert slept == [] and "OSError" in log[0]["error"]


# ---- wired into the run: logged at every block, pause before the next block, raw untouched
def test_run_logs_each_checkpoint_and_pauses_before_the_next_block(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "power_status", Power((True, 90), (True, 90), (False, 20), (True, 20)))
    slept = []
    monkeypatch.setattr(L, "pause_sleep", bounded(slept))
    raw = tmp_path / "raw.jsonl"
    rc = L.start_segment(Rig(), raw, "B1", STAMP)
    assert rc == 0 and len(slept) == 1
    log = [json.loads(x) for x in (tmp_path / "raw.jsonl.power.ndjson").read_text().splitlines()]
    n_blocks = len(L.plan("B1"))
    assert len([x for x in log if not x["paused"]]) >= n_blocks and sum(x["paused"] for x in log) == 1
    assert not any("battery" in line or "power" in line for line in raw.read_text().splitlines())   # board records unchanged


def test_a_pause_never_writes_a_stop_or_reprograms(tmp_path, monkeypatch):
    rig = Rig()
    monkeypatch.setattr(S, "power_status", Power((False, 10), (False, 10), (False, 10), (True, 10)))
    monkeypatch.setattr(L, "pause_sleep", lambda s: None)
    raw = tmp_path / "raw.jsonl"
    L.start_segment(rig, raw, "B1", STAMP)
    assert '"kind": "stop"' not in raw.read_text() and rig.boots.count("prod") == L.N_BOOTS

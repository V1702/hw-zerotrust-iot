"""C-36 test plan §3: the registered Session A plan on the live-register fake board, every fault at once.

Faults: a low-word carry every 171.8 s with the clock pushed across it between the word reads, NTP steps of +-30 s,
one-off bus errors, a 0.5 s USB stall, a dead COM handle, two-in-a-row sysmon failures, a dead Vivado, a crash in
every block with a resume (and an NTP step in each gap), one failed git call at the end. Pass: end, 11 checkpoints,
no stop. ZT_R3_SOAK=1 runs the full 10.95 h (virtual); otherwise scale 0.01 inside the suite. SW tier."""
import os

import pytest

from tests.unit import r3_fake_board as F
from vlsi.r3.host import r3_hw
from vlsi.r3.host import r3_session as R

STAMP = {"git_sha": "0" * 40, "batch_nonce": "soak"}
SCALE = 1.0 if os.environ.get("ZT_R3_SOAK") else 0.01


class Crash(BaseException):
    pass


@pytest.fixture(autouse=True)
def _lock(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "LOCK", tmp_path.parent / f"{tmp_path.name}.lock")


def soak(tmp_path, monkeypatch, wall_clock=False):
    bd = F.Board(cyc_off_s=0.64, tear=True)
    F.install(monkeypatch, bd)
    start = bd.t
    step = [0.0]
    monkeypatch.setattr(R.time, "monotonic", lambda: bd.t)
    monkeypatch.setattr(R.time, "time", lambda: bd.t + 1.7e9 + step[0])

    def anchor():                                          # a new process: steady_clock re-anchors to the wall clock
        monkeypatch.setattr(R, "_W0", R.time.time())
        monkeypatch.setattr(R, "_M0", R.time.monotonic())
    anchor()
    span = 39420 * SCALE
    for k in range(1, 40):                                 # faults on the virtual timeline
        at = start + k * span / 40
        if k % 7 == 0:
            bd.events.append((at, lambda b: step.__setitem__(0, step[0] + (30.0 if (b.t // 100) % 2 else -30.0))))
        if k % 3 == 0:
            bd.events.append((at, lambda b: b.fail_next.append(OSError("CRC fault x5: HLError"))))
        if k % 5 == 0:
            bd.events.append((at, lambda b: setattr(b, "sysmon_fail", 2)))
    bd.events += [(start + span * 0.31, lambda b: setattr(b, "dead", True)),
                  (start + span * 0.52, lambda b: setattr(b, "vivado_dead", True)),
                  (start + span * 0.67, lambda b: setattr(b, "down_until", b.t + 0.5))]

    cur, crashed = {"block": None, "n": 0}, set()

    class Watch(R.Recorder):
        def append(self, rec):
            if rec.get("kind") == "segment":
                cur.update(block=rec["block"], n=0)
            super().append(rec)
    monkeypatch.setattr(R, "Recorder", Watch)
    heads = [0]

    def io():
        x = F.hwio(bd, clock=R.time.time if wall_clock else R.steady_clock)
        inner = x.readout

        def readout(stim):
            cur["n"] += 1
            if cur["n"] == 20 and cur["block"] not in crashed:
                crashed.add(cur["block"])
                raise Crash
            return inner(stim)

        def head():
            heads[0] += 1
            if heads[0] == 1:
                raise RuntimeError("git rev-parse failed, rc 128: out of memory")
            return STAMP["git_sha"]
        x.readout, x.head = readout, head
        return x

    rc = None
    try:
        rc, _ = R.start_session(io(), tmp_path, SCALE, R.time.time if wall_clock else R.steady_clock, STAMP, "1" * 40)
    except Crash:
        pass
    raw = next(x for x in tmp_path.glob("*.jsonl") if not x.name.endswith(".sha256.jsonl"))
    while rc is None:
        bd.t += 30.0                                       # host down 30 s, board counting
        step[0] += 20.0                                    # NTP stepped meanwhile
        anchor()
        try:
            rc = R.resume_session(raw, io(), R.time.time if wall_clock else R.steady_clock)
        except Crash:
            pass
    return rc, R.read_records(raw), raw, bd, crashed


def test_session_a_soak_with_every_fault_ends_clean(tmp_path, monkeypatch):
    rc, recs, raw, bd, crashed = soak(tmp_path, monkeypatch)
    assert rc == 0 and recs[-1]["kind"] == "end" and not any(r["kind"] == "stop" for r in recs), recs[-1]
    span = sum(b["dur_s"] for b in R.plan(SCALE, "A"))    # the blocks (9.70 h at scale 1); + crash gaps and replayed partials
    assert span < recs[-1]["t_s"] < 1.25 * span + 11 * 60, recs[-1]["t_s"]
    assert len(crashed) == 11 and sum(r["kind"] == "resumed" for r in recs) == 11
    assert all(r["clock"] == "monotonic" for r in recs if r["kind"] == "resumed")
    assert [r["block"] for r in recs if r["kind"] == "checkpoint"] == list(range(11))
    fa = R.valid_readouts(recs)
    seg = [(r["block"], r["attempt"]) for r in fa if r["kind"] == "segment"]
    assert sorted(b for b, _ in seg) == list(range(11))              # only the attempt that reached its checkpoint
    att = {}
    for r in fa:
        if r["kind"] == "readout":
            att.setdefault(r["block"], set()).add(r["attempt"])
    assert all(len(v) == 1 for v in att.values()) and len(att) == 11
    assert bd.tears >= max(1, int(100 * SCALE)) and bd.links >= 12 and any(r["kind"] == "retry" for r in recs)
    assert any(r["env"].get("sysmon_restart") == "ok" for r in recs if r["kind"] == "readout")
    hl = [__import__("json").loads(x) for x in raw.with_name(raw.name + ".sha256.jsonl").read_text().splitlines()]
    assert all(R.sha_prefix(raw, h["bytes"]) == h["sha256"] for h in hl) and hl[-1]["bytes"] == raw.stat().st_size


def test_soak_mutation_the_old_torn_read_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(r3_hw.R3Board, "cycles", lambda self: self.rd(r3_hw.R_CYC_LO) | self.rd(r3_hw.R_CYC_HI) << 32)
    rc, recs, *_ = soak(tmp_path, monkeypatch)
    assert rc == 3 and "reprogram or power loss" in recs[-1]["reason"]


def test_soak_mutation_the_wall_clock_stops(tmp_path, monkeypatch):
    rc, recs, *_ = soak(tmp_path, monkeypatch, wall_clock=True)
    assert rc == 3 and "reprogram or power loss" in recs[-1]["reason"] or "same boot" in recs[-1]["reason"]


def test_soak_mutation_no_backoff_and_no_reopen_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "RETRY_WAIT_S", (0.0, 0.0))
    monkeypatch.setattr(R.HwIO, "recover", lambda self: None)
    rc, recs, *_ = soak(tmp_path, monkeypatch)
    assert rc == 3 and "link loss" in recs[-1]["reason"]

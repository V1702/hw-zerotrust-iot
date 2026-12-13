"""C-36 / RC-R3-16: the session clock never steps with the wall clock.

same_boot compares the board's cycle counter with host seconds since programming (tolerance RESUME_TOL_S = 10 s).
With time.time, a Windows time-sync step of more than ~10 s mid-session would read as a reprogram (a false STOP,
final for the registration). steady_clock() is the wall time once per process plus time.monotonic(): epoch-valued
(t0 and utc stay readable, a resume in a new process re-anchors to the wall clock) but never steps inside a run."""
import inspect

from vlsi.r3.host import drift_legs as DL
from vlsi.r3.host import r3_session as R


def test_steady_clock_ignores_a_wall_clock_step(monkeypatch):
    mono = [1000.0]
    monkeypatch.setattr(R.time, "monotonic", lambda: mono[0])
    a = R.steady_clock()
    monkeypatch.setattr(R.time, "time", lambda: 9e9)            # time sync steps the wall clock by years
    mono[0] += 60.0
    b = R.steady_clock()
    assert abs((b - a) - 60.0) < 1e-6


def test_steady_clock_is_epoch_valued():
    import time
    assert abs(R.steady_clock() - time.time()) < 5.0


def test_a_wall_step_mid_session_does_not_trip_same_boot(monkeypatch):
    """The Session A STOP check with the board counter advancing in real time and the wall clock stepping +30 s."""
    mono = [5000.0]
    monkeypatch.setattr(R.time, "monotonic", lambda: mono[0])
    t0 = R.steady_clock()
    monkeypatch.setattr(R.time, "time", lambda: 1e12)
    mono[0] += 4982.0
    cycles = int(4982.0 * DL.cm_check_c.CLK_MHZ * 1e6)
    assert R.guard(_St(), {"cyc_off_s": 0.0, "alarm_cnt": 0, "margin_cnt": 0},
                   {"alarm_cnt": 0, "margin_cnt": 0}, cycles, R.steady_clock() - t0, [40.0]) is None


def test_every_board_path_uses_the_steady_clock():
    for f in (R.Session.__init__, R.resume_session, R.start_session):
        assert inspect.signature(f).parameters["clock"].default is R.steady_clock, f
    assert "time.time()" not in inspect.getsource(R.HwIO.program)
    assert "steady_clock()" in inspect.getsource(R.HwIO.program)


class _St:
    state, cm, calibrated, out_open, raw = R.STATE, True, False, False, 0

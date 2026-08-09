"""E2 — the live run CARRIES one token and refreshes it ahead of expiry.

The defect these tests pin: ``live_traffic_run.main()`` used to mint a bearer
once and freeze it into a header dict. The dashboard probe runs at the very end
of the run; the last live run was 2116 s long against a 900 s token TTL, so
every dashboard payload came back 401 and the operator view was never actually
observed. See ``tests/unit/test_live_gaps_closure.py`` for the arithmetic — that
``TOKEN_TTL_SECONDS == 900`` pin is deliberately NOT changed by this work.

The clock, the mint and the refresh are all INJECTED, so nothing here sleeps and
nothing here needs a server. A wall-clock test would be self-defeating in the
same sweep that quarantines the wall-clock tests behind a marker.
"""

import pytest

from models.robustness.live_traffic_run import TokenCarrier

TTL = 900.0
MARGIN = 120.0


class FakeClock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


def make(clock, refresh_ok: bool = True, ttl: float = TTL, margin: float = MARGIN):
    """A carrier whose mint/refresh are counted fakes.

    The fake refresh REFUSES an already-expired token, exactly as the real
    ``/api/v1/auth/refresh`` route does (``refresh_token`` returns ``None`` and
    the route raises 401). A fake that renewed a dead token would hide the very
    bug this file exists to pin.
    """
    seq = {"n": 0, "exp": 0.0}

    def mint():
        seq["n"] += 1
        seq["exp"] = clock() + ttl
        return f"mint-{seq['n']}", ttl

    def refresh(token):
        if not refresh_ok or clock() >= seq["exp"]:
            raise RuntimeError("401 token invalid or expired")
        seq["n"] += 1
        seq["exp"] = clock() + ttl
        return f"refresh-{seq['n']}", ttl

    return TokenCarrier(mint=mint, refresh=refresh, clock=clock, margin=margin)


def token_of(carrier) -> str:
    return carrier.headers()["Authorization"].split(" ", 1)[1]


def test_the_initial_token_is_minted_once():
    c = make(FakeClock())
    assert (c.mints, c.refreshes, c.remints) == (1, 0, 0)
    assert token_of(c) == "mint-1"


def test_the_token_is_not_churned_before_the_margin():
    clock = FakeClock()
    c = make(clock)
    first = token_of(c)
    clock.advance(TTL - MARGIN - 1.0)          # still comfortably valid
    assert token_of(c) == first
    assert (c.mints, c.refreshes, c.remints) == (1, 0, 0)


def test_it_refreshes_AHEAD_of_expiry_not_after_it():
    """The whole point: /auth/refresh needs a STILL-VALID token."""
    clock = FakeClock()
    c = make(clock)
    clock.advance(TTL - MARGIN)                # first instant inside the margin
    assert token_of(c).startswith("refresh-")
    assert (c.mints, c.refreshes, c.remints) == (1, 1, 0)
    assert c.stats()["carried"] is True


def test_a_run_far_longer_than_the_TTL_still_ends_on_a_carried_token():
    """The real failure: 2116 s of run against a 900 s TTL.

    Ticked on the run's own cadence (~85 s per served capture in the last live
    run), the carry holds all the way to the dashboard probe with no re-mint.
    """
    clock = FakeClock()
    c = make(clock)
    for _ in range(25):                        # 25 captures, as the live run had
        clock.advance(2116.0 / 25)
        c.keepalive()
    assert c.remints == 0, "the carried token died — this is the 401 bug"
    assert c.refreshes >= 2, "a 2116 s run must refresh at least twice at 900 s"
    assert c.stats()["carried"] is True
    assert token_of(c).startswith("refresh-")


def test_a_streak_of_INADMISSIBLE_captures_does_not_kill_the_token():
    """The tick must be on the POLL cadence, not the served-capture cadence.

    ILA yield is ~31 %. If the tick only fired for captures that pass the
    census bar, a run of rejects -- or an operator stall between good ones --
    would let the token expire and the final probe would take the re-mint
    fallback, printing an auth ANOMALY on a run whose carry logic was fine.
    """
    clock = FakeClock()
    c = make(clock)
    for i in range(40):                        # 40 polls over ~2100 s
        clock.advance(53.0)
        if i % 3 == 0:                         # ~31 % admissible; the rest are
            pass                               # rejects that serve nothing
        c.keepalive()                          # ticked EVERY poll regardless
    assert c.remints == 0
    assert c.stats()["carried"] is True


def test_keepalive_is_what_makes_the_carry_real():
    """Without the per-capture tick, the token is dead by the final probe."""
    clock = FakeClock()
    c = make(clock)
    clock.advance(2116.0)                      # never ticked during the run
    token_of(c)
    assert c.remints == 1, "expected the liveness fallback to have fired"


def test_a_dead_carried_token_falls_back_but_says_so_LOUDLY():
    clock = FakeClock()
    c = make(clock, refresh_ok=False)
    clock.advance(TTL)
    assert token_of(c) == "mint-2"
    assert (c.refreshes, c.remints) == (0, 1)
    st = c.stats()
    assert st["carried"] is False
    assert "ANOMALY" in st["note"]


def test_the_carrier_takes_its_TTL_from_the_auth_response():
    """It must not restate 900; auth_engine owns that number.

    With a 300 s TTL the margin is reached at 180 s. A carrier that had
    hardcoded 900 would still think it had 720 s left and would not refresh.
    """
    clock = FakeClock()
    c = make(clock, ttl=300.0)
    clock.advance(181.0)
    assert token_of(c).startswith("refresh-")
    assert c.refreshes == 1


def test_the_900_second_pin_is_untouched_by_this_work():
    from core.zerotrust.auth_engine import TOKEN_TTL_SECONDS
    assert TOKEN_TTL_SECONDS == 900


def test_the_dashboard_probe_takes_the_carrier_not_a_frozen_dict():
    """A regression guard against re-freezing headers at mint time."""
    import inspect

    from models.robustness.live_traffic_run import dashboard_snapshot

    src = inspect.getsource(dashboard_snapshot)
    assert "carrier.headers()" in src
    assert "headers=hdrs" not in src


@pytest.mark.parametrize("attr", ["mints", "refreshes", "remints", "carried"])
def test_the_run_report_can_state_what_the_auth_actually_did(attr):
    st = make(FakeClock()).stats()
    assert attr in st

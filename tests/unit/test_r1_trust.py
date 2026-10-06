"""R1 — trust-state machine, consensus, risk, policy gate, auth lifetime.

Host-runnable (no Docker). The full closed loop with real nftables / SoftHSM /
broker is verify_r1.py; these pin the pure logic it relies on.
"""
from __future__ import annotations

import itertools
import time

import pytest

from core.zerotrust.consensus import ConsensusTracker
from core.zerotrust.trust_state import (GUARDED, LEGAL, IllegalTransition,
                                        TrustState as T, TrustStateMachine,
                                        load_r1_config, risk_score)

CFG = load_r1_config()


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _machine(state: T, clock=None) -> TrustStateMachine:
    """A machine with device 'd' driven into ``state`` by legal moves only."""
    m = TrustStateMachine(CFG, clock=clock or Clock())
    m.enroll("d", 1)
    path = {T.TRUSTED: [], T.DEGRADED: [T.DEGRADED],
            T.QUARANTINED_PENDING: [T.QUARANTINED_PENDING],
            T.QUARANTINED: [T.QUARANTINED_PENDING, T.QUARANTINED],
            T.REVOKED: [T.REVOKED]}[state]
    for s in path:
        m.transition("d", s, "setup")
    assert m.state("d") is state
    return m


# ------------------------------------------------------------ transitions
@pytest.mark.parametrize("frm,to", [(f, t) for f in T for t in T if f is not t])
def test_every_transition_legal_or_raises(frm, to):
    m = _machine(frm)
    if to in LEGAL[frm] and (frm, to) not in GUARDED:
        assert m.transition("d", to, "test") is True
        assert m.state("d") is to
    else:
        with pytest.raises(IllegalTransition):
            m.transition("d", to, "test")
        assert m.state("d") is frm


def test_revoked_to_trusted_raises_explicitly():
    m = _machine(T.REVOKED)
    with pytest.raises(IllegalTransition):
        m.transition("d", T.TRUSTED, "nope")


@pytest.mark.parametrize("state", list(T))
def test_same_state_is_idempotent(state):
    m = _machine(state)
    n = len(m.audit)
    assert m.transition("d", state, "again") is False
    assert len(m.audit) == n


def test_quarantine_count_increments_once_per_entry():
    m = _machine(T.QUARANTINED)
    for _ in range(10):
        m.transition("d", T.QUARANTINED, "repeat")
    assert m.get("d").quarantine_count == 1


# ------------------------------------------------------------ hold time
def test_degraded_hold_restores_only_after_quiet_hold():
    clk = Clock()
    m = _machine(T.DEGRADED, clk)
    clk.t += CFG.degraded_hold_s - 1
    assert m.maybe_restore_degraded("d") is False
    clk.t += 2
    assert m.maybe_restore_degraded("d") is True
    assert m.state("d") is T.TRUSTED


def test_alert_during_hold_resets_it():
    clk = Clock()
    m = _machine(T.DEGRADED, clk)
    clk.t += CFG.degraded_hold_s - 1
    m.transition("d", T.DEGRADED, "alert again")      # same-state = alert
    clk.t += 2                                         # past the ORIGINAL hold
    assert m.maybe_restore_degraded("d") is False
    clk.t += CFG.degraded_hold_s
    assert m.maybe_restore_degraded("d") is True


def test_no_automatic_restore_from_quarantine():
    clk = Clock()
    m = _machine(T.QUARANTINED, clk)
    clk.t += 10 * CFG.degraded_hold_s
    assert m.maybe_restore_degraded("d") is False
    assert m.state("d") is T.QUARANTINED


def test_operator_restore_guards():
    m = _machine(T.QUARANTINED)
    with pytest.raises(IllegalTransition):
        m.operator_restore("d", "", True)
    with pytest.raises(IllegalTransition):
        m.operator_restore("d", "alice", False)
    m.operator_restore("d", "alice", True)
    assert m.state("d") is T.TRUSTED
    assert "operator restore by alice" in m.audit[-1]["reason"]


def test_reenroll_needs_revoked_and_a_new_cert():
    m = _machine(T.QUARANTINED)
    with pytest.raises(IllegalTransition):
        m.reenroll("d", 2, "op")
    m.transition("d", T.REVOKED, "x")
    with pytest.raises(IllegalTransition):
        m.reenroll("d", 1, "op")                       # same cert
    assert m.reenroll("d", 2, "op").state is T.TRUSTED


# ------------------------------------------------------------ risk
def test_risk_score_monotonic_in_side_channel_term():
    for base in (0.0, 0.1, 0.35, 0.7, 1.0):
        vals = [risk_score(base, sc / 100, CFG.side_channel_weight) for sc in range(101)]
        assert all(b >= a for a, b in zip(vals, vals[1:]))
    assert risk_score(0.1, 1.0, 0.5) > risk_score(0.1, 0.0, 0.5)


def test_policy_risk_score_carries_the_side_channel_term():
    from core.zerotrust.policy_engine import PolicyEngine
    m = TrustStateMachine(CFG)
    m.enroll("sensor_1", 1)
    pe = PolicyEngine(trust_states=m)
    pe.register_device("sensor_1", "temperature_sensor")
    scores = []
    for sc in (0.0, 0.25, 0.5, 0.75, 1.0):
        m.set_side_channel_term("sensor_1", sc, base=0.0)
        scores.append(pe.calculate_risk_score("sensor_1", "publish:sensors/x/temperature",
                                              {"trust_level": "hardware"}))
    assert all(b >= a for a, b in zip(scores, scores[1:]))
    assert scores[-1] > scores[0]


# ------------------------------------------------------------ consensus
def _feed(tr, dev, pattern, cls="DPA", adjudicated=True):
    v = None
    for a in pattern:
        v = tr.observe(dev, adjudicated=adjudicated, is_attack=bool(a),
                       class_name=cls if a else "NO_ATTACK")
    return v


def test_two_of_ten_is_no_alert_three_is_single_rung_degraded():
    tr = ConsensusTracker(CFG)
    assert _feed(tr, "a", [1, 1]).level is None
    v = _feed(tr, "a", [1])
    assert v.level is T.DEGRADED and v.conditions == ["single-rung alert"]


def test_both_rungs_quarantine_and_fault_confirm_revokes():
    tr = ConsensusTracker(CFG)
    v = _feed(tr, "a", [1] * CFG.long_threshold)
    assert v.level is T.QUARANTINED and v.short_alert and v.long_alert
    tr2 = ConsensusTracker(CFG)
    v2 = _feed(tr2, "b", [1] * CFG.long_threshold, cls="FAULT")
    assert v2.level is T.REVOKED


def test_consensus_is_per_device():
    tr = ConsensusTracker(CFG)
    _feed(tr, "attacked", [1] * 20)
    v = _feed(tr, "bystander", [0])
    assert v.level is None and v.short_count == 0 and v.long_count == 0


def test_withheld_windows_are_absent_not_benign():
    tr = ConsensusTracker(CFG)
    _feed(tr, "a", [1, 1])
    _feed(tr, "a", [1] * 5, adjudicated=False)        # warm-up withheld
    assert _feed(tr, "a", [0]).short_count == 2


def test_quarantine_band_and_drift_degrade():
    tr = ConsensusTracker(CFG)
    for _ in range(CFG.qband_threshold):
        v = tr.observe("q", adjudicated=True, is_attack=False,
                       class_name="NO_ATTACK", decision="quarantine")
    assert v.level is T.DEGRADED and "quarantine-band rate above limit" in v.conditions
    for _ in range(CFG.drift_threshold):
        v = tr.observe("r", adjudicated=True, is_attack=False,
                       class_name="NO_ATTACK", drift=True)
    assert v.level is T.DEGRADED and "calibration drift" in v.conditions


# ------------------------------------------------------------ policy gate
def test_policy_gate_by_state():
    from core.zerotrust.policy_engine import PolicyEngine
    m = TrustStateMachine(CFG)
    m.enroll("sensor_1", 1)
    pe = PolicyEngine(trust_states=m)
    pe.register_device("sensor_1", "temperature_sensor")
    ctx = {"trust_level": "hardware"}
    sens, plain = "subscribe:config/sensors/sensor_1", "publish:sensors/sensor_1/temperature"
    assert pe.evaluate("sensor_1", sens, ctx).allow and pe.evaluate("sensor_1", plain, ctx).allow
    m.transition("sensor_1", T.DEGRADED, "t")
    assert not pe.evaluate("sensor_1", sens, ctx).allow
    assert pe.evaluate("sensor_1", plain, ctx).allow
    m.transition("sensor_1", T.QUARANTINED_PENDING, "t")
    m.transition("sensor_1", T.QUARANTINED, "t")
    assert not pe.evaluate("sensor_1", sens, ctx).allow
    assert not pe.evaluate("sensor_1", plain, ctx).allow


# ------------------------------------------------------------ auth
def test_auth_lifetime_cap_and_revoke_device():
    from core.zerotrust.auth_engine import AuthEngine
    m = TrustStateMachine(CFG)
    m.enroll("dev", 1)
    auth = AuthEngine(trust_states=m)
    t1 = auth._generate_jwt("dev", {"trust_level": "hardware"})
    t2 = auth._generate_jwt("dev", {"trust_level": "hardware"})
    assert auth.validate_token(t1) and auth.validate_token(t2)
    m.transition("dev", T.DEGRADED, "t")
    assert auth.validate_token(t1)                     # younger than 120 s
    jtis = auth.revoke_device("dev")
    assert len(jtis) == 2
    assert auth.validate_token(t1) is None and auth.validate_token(t2) is None


def test_auth_refuses_quarantined_device():
    from core.zerotrust.auth_engine import AuthEngine
    m = TrustStateMachine(CFG)
    m.enroll("dev", 1)
    auth = AuthEngine(trust_states=m)
    tok = auth._generate_jwt("dev", {"trust_level": "hardware"})
    m.transition("dev", T.QUARANTINED_PENDING, "t")
    assert auth.validate_token(tok) is None            # state denies even w/o blacklist
    assert auth.authenticate_device("dev", b"", b"x", b"\x01" * 32) is None


# ------------------------------------------------------------ out of scope inputs
def test_out_of_scope_entry_conditions_are_direct_call_transitions():
    """Invalid/stale record + config mismatch (R2) and tamper (R10) enter
    QUARANTINED; failed-unlock limit (R10) enters REVOKED. Their PRODUCERS are
    NOT-DONE; the state machine accepts the input today."""
    for cond, to in (("invalid or stale record", T.QUARANTINED),
                     ("configuration mismatch", T.QUARANTINED),
                     ("tamper event", T.QUARANTINED),
                     ("failed unlock limit", T.REVOKED)):
        m = TrustStateMachine(CFG)
        m.enroll("d", 1)
        if to is T.QUARANTINED:
            m.transition("d", T.QUARANTINED_PENDING, cond)
        m.transition("d", to, cond)
        assert m.state("d") is to and m.audit[-1]["reason"] == cond


# ------------------------------------------- R1 fix round: A1 + capture time
def test_a1_warmup_alert_does_not_enter_degraded():
    """Amendment A1: a warm-up alert edge alone is not a DEGRADED condition."""
    assert CFG.warmup_alert is False
    tr = ConsensusTracker(CFG)
    v = tr.observe("w", adjudicated=False, is_attack=True, class_name="DPA",
                   warmup_alert=True)
    assert v.level is None and v.conditions == []


class _WallClockForbidden:
    """A clock that fails the test if the hold ever consults wall time."""

    def __call__(self):
        raise AssertionError("hold consulted the wall clock, not capture time")


def _degraded_at(t0: float) -> TrustStateMachine:
    m = TrustStateMachine(CFG, clock=_WallClockForbidden())
    m.enroll("d", 1)
    m.transition("d", T.DEGRADED, "single-rung alert", at=t0)
    return m


def test_hold_restores_after_hold_in_capture_time_with_no_alert():
    t0 = 5_000.0
    m = _degraded_at(t0)
    assert m.maybe_restore_degraded("d", at=t0 + CFG.degraded_hold_s - 0.023) is False
    assert m.state("d") is T.DEGRADED
    assert m.maybe_restore_degraded("d", at=t0 + CFG.degraded_hold_s) is True
    assert m.state("d") is T.TRUSTED


def test_alert_during_hold_resets_it_in_capture_time():
    t0 = 5_000.0
    m = _degraded_at(t0)
    t_alert = t0 + CFG.degraded_hold_s - 1
    m.transition("d", T.DEGRADED, "alert again", at=t_alert)   # same state = alert
    assert m.maybe_restore_degraded("d", at=t0 + CFG.degraded_hold_s + 1) is False
    assert m.maybe_restore_degraded("d", at=t_alert + CFG.degraded_hold_s - 0.023) is False
    assert m.maybe_restore_degraded("d", at=t_alert + CFG.degraded_hold_s) is True


def test_wall_clock_elapsing_does_not_restore():
    """A replay can run for hours of wall time; only capture time counts."""
    clk = Clock()
    m = TrustStateMachine(CFG, clock=clk)
    m.enroll("d", 1)
    m.transition("d", T.DEGRADED, "single-rung alert", at=100.0)
    clk.t += 10 * CFG.degraded_hold_s
    assert m.maybe_restore_degraded("d", at=100.0 + CFG.degraded_hold_s / 2) is False
    assert m.state("d") is T.DEGRADED

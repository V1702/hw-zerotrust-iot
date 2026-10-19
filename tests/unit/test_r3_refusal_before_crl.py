"""R3: the REVOKED refusal does not wait on the CRL.

``_enter_revoked`` acknowledges once the ledger commit is durable and the live checks
refuse the device (``AuthEngine.validate_token`` -- what the broker's go-auth
``/mqtt/user`` asks on every CONNECT -- plus the jti blacklist, nftables and key
destruction). The signed CRL is published by ``ResponseEngine._crl_worker`` after the
ack. Two properties, each with an accept-good and a mutation control:

1. the refusal is in force (and the ledger durable) while the CRL publish is held;
   MUTANT: the ack waits on the CRL -> the ordering check FAILS;
2. a kill between the refusal and the CRL publish is rolled forward by start-up
   reconciliation, which re-publishes the serial from the ledger (the crash harness
   of test_r2_crash_recovery); MUTANT: reconciliation never re-publishes -> FAILS.
"""
from __future__ import annotations

import threading
import time

import pytest

from core.zerotrust.revocation_ledger import RevocationLedger
from deployment.r2 import mutants as MU
from tests.unit.test_r2_crash_recovery import (  # noqa: F401  (lab is a fixture)
    Crash, Gateway, _assert_revoked_everywhere, _crl_serials, _device, lab)

ENGINE = "core/ai_defense/response_engine.py"
ACK_WAITS_ON_CRL = (
    ENGINE,
    "        self.crl_pending = self._crl_worker.submit(self._publish_crl, device_id, serial,\n"
    "                                                   stamps)\n",
    "        self.crl_pending = self._crl_worker.submit(self._publish_crl, device_id, serial,\n"
    "                                                   stamps)\n"
    "        self.crl_pending.result()\n",
)
NO_REPUBLISH = (ENGINE, "            if lacking:\n", "            if False:\n")


def _with_engine(gw: Gateway, cls) -> Gateway:
    e = gw.engine
    gw.engine = cls(policy_engine=e._policy, micro_seg=e._seg, key_manager=e._keys,
                    auth_engine=e._auth, trust_states=e.trust_states,
                    net_enforcer=e.net_enforcer, identity_manager=e.identity_manager,
                    crl_publisher=e.crl_publisher, sla_monitor=e.sla_monitor)
    return gw


def _mutant(monkeypatch, pid, point, tag):
    monkeypatch.setitem(MU.POINTS, pid, point)
    return MU.load_mutant(ENGINE, [pid], tag).ResponseEngine


def _refused_before_crl(rig, gw: Gateway, crl, name: str) -> None:
    rd = _device(rig, gw, name)
    tok = rig.logged_in_hardware(rd).token
    assert gw.auth.validate_token(tok) is not None            # accept-good: live check admits
    gate, orig = threading.Event(), gw.pub.publish

    def held(*a, **k):
        assert gate.wait(10)
        return orig(*a, **k)

    gw.pub.publish = held
    t = threading.Thread(target=gw.engine._enter_revoked, args=(name, "unit", {}, []),
                         daemon=True)
    t.start()
    t.join(2.0)
    try:
        assert not t.is_alive(), "REVOKED did not acknowledge while the CRL was held"
        assert gw.auth.validate_token(tok) is None              # the live check refuses
        assert RevocationLedger(rig.paths["ledger"]).is_revoked(rd.serial)   # durable
        assert rd.serial not in _crl_serials(crl)               # and no CRL yet
    finally:
        gate.set()
        t.join(10)
    gw.engine.wait_crl()
    assert rd.serial in _crl_serials(crl)                       # the CRL follows


def test_refusal_is_in_force_before_the_crl_publishes(lab):
    rig, crl, copy = lab
    _refused_before_crl(rig, Gateway(rig, crl, copy, first=True), crl, "r3-ord")


def test_mutation__ack_waiting_on_the_crl_fails_the_ordering_check(lab, monkeypatch):
    rig, crl, copy = lab
    gw = _with_engine(Gateway(rig, crl, copy, first=True),
                      _mutant(monkeypatch, "r3_ack_waits_on_crl", ACK_WAITS_ON_CRL, "r3_ackwait"))
    with pytest.raises(AssertionError, match="did not acknowledge"):
        _refused_before_crl(rig, gw, crl, "r3-ord-mut")


def _killed_before_publish(rig, crl, copy, name: str):
    gw1 = Gateway(rig, crl, copy, first=True)
    rd = _device(rig, gw1, name)

    def kill(*a, **k):
        raise Crash("killed between the refusal and the CRL publish")

    gw1.pub.publish = kill
    gw1.engine._enter_revoked(name, "unit", {}, [])            # acknowledged
    gw1.engine.refusal_in_force(name)                           # the deferred CRL starts
    with pytest.raises(Crash):
        gw1.engine.wait_crl()
    assert RevocationLedger(rig.paths["ledger"]).is_revoked(rd.serial)
    assert rd.serial not in _crl_serials(crl) and rd.serial not in _crl_serials(copy)
    return rd


def test_kill_between_refusal_and_crl_publish_is_rolled_forward_at_startup(lab):
    rig, crl, copy = lab
    rd = _killed_before_publish(rig, crl, copy, "r3-kill")
    gw2 = Gateway(rig, crl, copy, first=False)                  # the restarted process
    report = gw2.engine.recover_revocations()
    assert report["republished"] and rd.serial in report["revoked"]
    _assert_revoked_everywhere(rig, gw2, rd, crl, copy, "r3-kill")


def test_mutation__reconciliation_without_republish_leaves_the_serial_off_the_crl(
        lab, monkeypatch):
    rig, crl, copy = lab
    rd = _killed_before_publish(rig, crl, copy, "r3-kill-mut")
    gw2 = _with_engine(Gateway(rig, crl, copy, first=False),
                       _mutant(monkeypatch, "r3_no_republish", NO_REPUBLISH, "r3_norepub"))
    report = gw2.engine.recover_revocations()
    assert not report["republished"]
    with pytest.raises(AssertionError):
        _assert_revoked_everywhere(rig, gw2, rd, crl, copy, "r3-kill-mut")


# --------------------------------------------------------------------------- #
# R3 CRL DEFERRAL: no CRL work starts until the refusal is observed in force
# --------------------------------------------------------------------------- #
DEFER_SKIPPED = (ENGINE, "        if self._crl_defer and gate is not None:\n",
                 "        if False:\n")


def _crl_starts_after_refusal(rig, gw: Gateway, crl, name: str) -> None:
    rd = _device(rig, gw, name)
    tok = rig.logged_in_hardware(rd).token
    assert gw.auth.validate_token(tok) is not None            # accept-good: live check admits
    calls, orig = [], gw.pub.publish

    def spy(*a, **k):
        calls.append(time.perf_counter_ns())
        return orig(*a, **k)

    gw.pub.publish = spy
    gw.engine._enter_revoked(name, "unit", {}, [])            # acknowledged
    time.sleep(0.2)                                             # the worker had every chance
    try:
        assert calls == [], "CRL work started before the refusal was observed"
        assert gw.auth.validate_token(tok) is None              # the refusal is in force
        assert RevocationLedger(rig.paths["ledger"]).is_revoked(rd.serial)   # durable
        assert rd.serial not in _crl_serials(crl)
    finally:
        t_release = time.perf_counter_ns()
        gw.engine.refusal_in_force(name)
        gw.engine.wait_crl()
    assert len(calls) == 1 and calls[0] >= t_release           # started by the release
    assert rd.serial in _crl_serials(crl)                       # the CRL follows


def test_deferred_crl_starts_only_after_the_refusal_is_in_force(lab):
    rig, crl, copy = lab
    _crl_starts_after_refusal(rig, Gateway(rig, crl, copy, first=True), crl, "r3-defer")


def test_mutation__crl_starting_before_the_refusal_fails_the_ordering_check(lab, monkeypatch):
    rig, crl, copy = lab
    gw = _with_engine(Gateway(rig, crl, copy, first=True),
                      _mutant(monkeypatch, "r3_defer_skipped", DEFER_SKIPPED, "r3_nodefer"))
    with pytest.raises(AssertionError, match="CRL work started before the refusal"):
        _crl_starts_after_refusal(rig, gw, crl, "r3-defer-mut")


def test_unreleased_deferral_is_bounded(lab):
    """Production has no observer: the CRL still starts, CRL_DEFER_MAX_S after the ack."""
    from core.ai_defense.response_engine import CRL_DEFER_MAX_S
    rig, crl, copy = lab
    gw = Gateway(rig, crl, copy, first=True)
    rd = _device(rig, gw, "r3-defer-bound")
    st: dict = {}
    gw.engine._enter_revoked("r3-defer-bound", "unit", st, [])
    gw.engine.wait_crl()
    waited = (st["crl_start"] - st["keys_zeroized"]) / 1e9
    assert 0.9 * CRL_DEFER_MAX_S <= waited < CRL_DEFER_MAX_S + 2.0   # Windows timer slack
    assert rd.serial in _crl_serials(crl)

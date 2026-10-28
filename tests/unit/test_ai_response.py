"""Unit tests — Phase 8 response engine, countermeasures, SLA monitor."""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock

from core.ai_defense.response_engine import ResponseEngine
from core.ai_defense.attack_classifier import ClassificationResult, AttackType
from core.ai_defense.countermeasures import Countermeasures
from core.ai_defense.sla_monitor import SLAMonitor, SLA_THRESHOLDS_MS


def _engine():
    return ResponseEngine(policy_engine=MagicMock(), micro_seg=MagicMock(),
                          key_manager=MagicMock(), mqtt_client=MagicMock(),
                          alerter=MagicMock(), auth_engine=MagicMock())


def _cls(atype, risk="CRITICAL"):
    return ClassificationResult(attack_type=atype, confidence=0.99, risk_level=risk)


# --------------------------------------------------------------------------- #
# ResponseEngine.handle_attack — per attack type
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("atype,expected", [
    (AttackType.NO_ATTACK, "monitor"),
    (AttackType.TIMING, "timing_jitter"),
    (AttackType.CACHE, "timing_jitter"),
    (AttackType.SPA, "rotate_session_key"),
    (AttackType.DPA, "rotate_session_key"),
    (AttackType.EM, "em_shielding"),
    (AttackType.FAULT, "emergency_key_wipe"),
    (AttackType.COMBINED, "isolate_device"),
])
@pytest.mark.wallclock
@pytest.mark.quiet_host   # failed full-suite runs under load: pytest.ini quiet_host
def test_handle_attack_dispatch(atype, expected):
    eng = _engine()
    res = eng.handle_attack("dev1", _cls(atype), {})
    assert expected in res.actions_taken
    assert res.success is True
    assert res.response_time_ms < 100.0
    assert res["attack_type"] == atype.name


def test_combined_triggers_isolation_wipe_alert():
    eng = _engine()
    eng.handle_attack("devC", _cls(AttackType.COMBINED), {})
    eng._seg.isolate_device.assert_called()
    eng._alerter.create_alert.assert_called()
    # key wipe path touched the key manager
    assert eng._keys.method_calls


def test_spa_rotates_key_and_masks():
    eng = _engine()
    eng.handle_attack("devS", _cls(AttackType.SPA, "HIGH"), {})
    eng._mqtt.publish.assert_called()       # key push / commands over MQTT


def test_isolate_device_returns_true():
    eng = _engine()
    assert eng._isolate_device("devI", "reason") is True
    eng._seg.isolate_device.assert_called()
    eng._auth.revoke_device.assert_called_with("devI")


def test_rotate_and_wipe():
    eng = _engine()
    assert eng._rotate_session_key("devR") is True
    eng._keys.rotate_session_key.assert_called_with("devR")
    assert eng._emergency_key_wipe("devW") is True
    eng._keys.wipe_device_keys.assert_called_with("devW")
    # restore_device is now the R1 operator restore (QUARANTINED -> TRUSTED),
    # exercised against real collaborators in tests/unit/test_r1_trust.py.


# --------------------------------------------------------------------------- #
# V5 integration fix (V5_SPECIFICITY_PLAN.md §5): UNKNOWN (index 8, v4/v5
# open-set head) is a NON-DESTRUCTIVE abstain/escalate path — alert+monitor
# only, never key-wipe/isolate/rotate — so a benign-noise false alarm stays
# operator-recoverable.
# --------------------------------------------------------------------------- #
def test_unknown_is_alert_and_monitor_only():
    eng = _engine()
    res = eng.handle_attack("devU", _cls(AttackType.UNKNOWN, "MEDIUM"), {})
    assert set(res.actions_taken) == {"alert_operator", "log_event", "monitor"}
    assert res.success is True
    assert res["attack_type"] == "UNKNOWN"
    eng._alerter.create_alert.assert_called()
    # explicitly NO destructive action was reachable
    eng._seg.isolate_device.assert_not_called()
    assert not eng._keys.method_calls           # no wipe/rotate touched the HSM
    eng._auth.revoke.assert_not_called()


def test_unknown_index8_int_coerces_and_is_nondestructive():
    eng = _engine()
    # a raw index-8 prediction (v4/v5 9th head) must not raise ValueError
    assert ResponseEngine._attack_type(
        type("C", (), {"attack_type": 8})()) == AttackType.UNKNOWN
    # out-of-range future index degrades to UNKNOWN, not a crash
    assert ResponseEngine._attack_type(
        type("C", (), {"attack_type": 42})()) == AttackType.UNKNOWN
    res = eng.handle_attack("devU8", ClassificationResult(
        attack_type=AttackType.UNKNOWN, confidence=0.9, risk_level="MEDIUM"), {})
    assert "monitor" in res.actions_taken
    assert "emergency_key_wipe" not in res.actions_taken
    assert "isolate_device" not in res.actions_taken


def test_unknown_classifier_action_is_alert_operator():
    from core.ai_defense.attack_classifier import (
        _ACTION_BY_TYPE, _SEVERITY, ResponseAction)
    assert AttackType(8) is AttackType.UNKNOWN      # enum accepts index 8
    assert _SEVERITY[AttackType.UNKNOWN] == "MEDIUM"
    assert _ACTION_BY_TYPE[AttackType.UNKNOWN] == ResponseAction.ALERT_OPERATOR


def test_attack_type_from_string_and_int():
    eng = _engine()
    s = eng.handle_attack("d", ClassificationResult(
        attack_type=AttackType.DPA, confidence=0.9, risk_level="HIGH"), {})
    assert s.attack_type == "DPA"
    # string / int coercion in the helper
    assert ResponseEngine._attack_type(type("C", (), {"attack_type": "FAULT"})()) == AttackType.FAULT
    assert ResponseEngine._attack_type(type("C", (), {"attack_type": 7})()) == AttackType.COMBINED


def test_response_history_and_stats():
    eng = _engine()
    for _ in range(3):
        eng.handle_attack("devH", _cls(AttackType.DPA, "HIGH"), {})
    eng.handle_attack("other", _cls(AttackType.EM, "HIGH"), {})
    assert len(eng.get_response_history("devH")) == 3
    stats = eng.get_response_stats()
    assert stats["total_responses"] == 4
    assert stats["by_attack"]["DPA"] == 3
    assert 0.0 <= stats["success_rate"] <= 1.0


def test_legacy_respond_still_works():
    from core.ai_defense.response_engine import Countermeasure
    from core.ai_defense.attack_classifier import AttackEvent
    seg = MagicMock()
    eng = ResponseEngine(micro_seg=seg)
    applied = eng.respond(AttackEvent("dev_001", "fault_injection", 0.99))
    assert Countermeasure.ISOLATE_DEVICE in applied
    seg.isolate_device.assert_called_with("dev_001", "legacy countermeasure")
    assert eng.get_log()


# --------------------------------------------------------------------------- #
# Countermeasures
# --------------------------------------------------------------------------- #
def test_timing_jitter_range():
    cm = Countermeasures()
    for _ in range(50):
        j = cm.add_timing_jitter(100, 500)
        assert 100 <= j <= 500


def test_countermeasure_commands():
    mqtt = MagicMock()
    cm = Countermeasures(mqtt_client=mqtt)
    assert cm.enable_power_masking("d") is True
    assert cm.enable_em_shielding_mode("d") is True
    assert cm.trigger_random_dummy_operations("d", 50) is True
    assert cm.blind_intermediate_values("d") is True
    assert mqtt.publish.call_count == 4
    active = cm.active_countermeasures("d")
    assert {"power_masking", "em_shielding", "dummy_ops", "blinding"} <= active
    cm.clear("d")
    assert cm.active_countermeasures("d") == set()


def test_timing_jitter_swapped_bounds():
    cm = Countermeasures()
    j = cm.add_timing_jitter(500, 100)   # swapped -> still valid
    assert 100 <= j <= 500


# --------------------------------------------------------------------------- #
# SLAMonitor
# --------------------------------------------------------------------------- #
def test_sla_compliant_and_violation():
    mon = SLAMonitor()
    ok = mon.record_response("a1", 50.0, "CRITICAL")
    bad = mon.record_response("a2", 150.0, "CRITICAL")
    assert ok.compliant is True and bad.compliant is False
    assert ok.sla_threshold_ms == SLA_THRESHOLDS_MS["CRITICAL"] == 100.0
    violations = mon.get_sla_violations()
    assert len(violations) == 1 and violations[0].over_by_ms == 50.0


def test_sla_thresholds_by_severity():
    mon = SLAMonitor()
    assert mon.record_response("h", 199.0, "HIGH").compliant is True
    assert mon.record_response("h2", 201.0, "HIGH").compliant is False
    assert mon.record_response("l", 480.0, "LOW").compliant is True
    assert mon.record_response("m", 499.0, "MEDIUM").compliant is True


def test_sla_report():
    mon = SLAMonitor()
    mon.record_response("a", 50.0, "CRITICAL")
    mon.record_response("b", 150.0, "CRITICAL")
    mon.record_response("c", 80.0, "CRITICAL")
    rep = mon.check_sla_compliance(last_n=10)
    assert rep.total == 3 and rep.compliant == 2 and rep.violations == 1
    assert abs(rep.compliance_rate - 2/3) < 1e-6
    assert "CRITICAL" in rep.by_severity
    assert set(rep.to_dict()) >= {"total", "compliant", "violations",
                                  "compliance_rate", "avg_response_ms"}
    mon.reset()
    assert mon.check_sla_compliance().total == 0

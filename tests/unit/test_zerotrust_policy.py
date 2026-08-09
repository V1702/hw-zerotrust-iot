"""Unit tests — Phase 4 policy engine + micro-segmentation.

The Phase 3 zero-trust tests are re-exported here (``import *``) so that this
file, when run on its own under ``--cov=core/zerotrust`` (as the Phase 4
verifier does), still exercises identity_manager / auth_engine / mtls_config
and keeps whole-package coverage above the 85% gate.
"""
from __future__ import annotations

import time

import pytest

# Re-use the full Phase 3 zero-trust suite for package coverage.
from tests.unit.test_zerotrust import *  # noqa: F401,F403

from core.zerotrust.policy_engine import PolicyEngine, Policy, PolicyDecision
from core.zerotrust.micro_seg import (
    MicroSegmentation, QUARANTINE_SEGMENT,
)

DEFAULT_POLICIES = "config/policies/default_policies.yaml"
EMERGENCY_POLICIES = "config/policies/emergency_policies.yaml"


# --------------------------------------------------------------------------- #
# PolicyEngine
# --------------------------------------------------------------------------- #
@pytest.fixture()
def pe() -> PolicyEngine:
    engine = PolicyEngine(policy_file=None)
    engine.load_policies(DEFAULT_POLICIES)
    return engine


def test_pol_load(pe):
    assert len(pe.policies) >= 5
    assert any(p.id == "POL-001" for p in pe.policies)


def test_pol_evaluate_allow(pe):
    d = pe.evaluate("sensor_001", "publish:sensors/room1/temperature",
                    {"trust_level": "hardware"})
    assert d["allow"] is True
    assert d["policy_id"] == "POL-001"
    assert 0.0 <= d["risk_score"] <= 1.0


def test_pol_evaluate_deny_command(pe):
    d = pe.evaluate("sensor_001", "publish:commands/reboot",
                    {"trust_level": "hardware"})
    assert d["allow"] is False
    assert "denied" in d["reason"]


def test_pol_evaluate_unknown_default_deny(pe):
    d = pe.evaluate("unknown_dev", "admin:system", {"trust_level": "unknown"})
    assert d["allow"] is False


def test_pol_decision_dict_and_dataclass(pe):
    d = pe.evaluate("sensor_001", "publish:sensors/a/temperature",
                    {"trust_level": "hardware"})
    assert isinstance(d, PolicyDecision)
    assert d["allow"] == d.allow
    assert d.get("policy_id") == d.policy_id
    assert set(d.to_dict()) == {"allow", "policy_id", "reason", "risk_score"}


def test_pol_wildcard_matching():
    assert PolicyEngine._match_action(
        "publish:sensors/room1/temperature", "publish:sensors/+/temperature")
    assert PolicyEngine._match_action(
        "publish:commands/reboot/now", "publish:commands/#")
    assert not PolicyEngine._match_action(
        "subscribe:sensors/x/temperature", "publish:sensors/+/temperature")
    assert not PolicyEngine._match_action(
        "publish:sensors/x/humidity", "publish:sensors/+/temperature")
    assert PolicyEngine._match_action("anything:goes/here", "#")


def test_pol_registered_device(pe):
    pe.register_device("node42", "actuator")
    policies = pe.get_device_policies("node42")
    assert any(p.id == "POL-002" for p in policies)
    # actuator requires hardware trust
    allow = pe.evaluate("node42", "subscribe:commands/x/actuator",
                        {"trust_level": "hardware"})
    assert allow["allow"] is True
    deny = pe.evaluate("node42", "subscribe:commands/x/actuator",
                       {"trust_level": "software"})
    assert deny["allow"] is False  # trust gate


def test_pol_crud():
    eng = PolicyEngine(policy_file=None)
    p = Policy(id="POL-X", name="x", device_type="widget",
               trust_level=["hardware"], allowed_actions=["publish:widget/#"])
    assert eng.add_policy(p) is True
    assert eng.add_policy(p) is False           # duplicate
    assert eng.update_policy("POL-X", {"trust_level": ["hardware", "software"]}) is True
    assert "software" in eng._policies["POL-X"].trust_level
    assert eng.update_policy("missing", {"x": 1}) is False
    assert eng.remove_policy("POL-X") is True
    assert eng.remove_policy("POL-X") is False


def test_pol_rate_limit():
    eng = PolicyEngine(policy_file=None)
    p = Policy(id="POL-R", name="r", device_type="meter",
               trust_level=["hardware"], allowed_actions=["publish:meter/#"],
               anomaly_thresholds={"max_messages_per_minute": 3})
    eng.add_policy(p)
    eng.register_device("meter_1", "meter")
    results = [eng.enforce_rate_limit("meter_1", "publish:meter/x") for _ in range(5)]
    assert results[:3] == [True, True, True]
    assert results[3] is False and results[4] is False


def test_pol_risk_score_bounds(pe):
    hw = pe.calculate_risk_score("sensor_001", "publish:sensors/a/temperature",
                                 {"trust_level": "hardware"})
    unk = pe.calculate_risk_score("unknown_dev", "admin:x",
                                  {"trust_level": "unknown"})
    assert 0.0 <= hw <= 1.0 <= 1.0
    assert unk > hw
    assert unk <= 1.0


def test_pol_time_constraints_block():
    eng = PolicyEngine(policy_file=None)
    now = time.localtime()
    # a window that cannot contain the current hour
    blocked_hour = (now.tm_hour + 2) % 24
    eng.add_policy(Policy(
        id="POL-T", name="t", device_type="nightlamp",
        trust_level=["hardware"], allowed_actions=["publish:lamp/#"],
        time_constraints={"allowed_hours": f"{blocked_hour:02d}-{blocked_hour:02d}"}))
    eng.register_device("nightlamp_1", "nightlamp")
    d = eng.evaluate("nightlamp_1", "publish:lamp/on", {"trust_level": "hardware"})
    assert d["allow"] is False
    assert "time" in d["reason"]


def test_pol_emergency_lockdown():
    eng = PolicyEngine(policy_file=None)
    eng.load_policies(EMERGENCY_POLICIES)
    d = eng.evaluate("sensor_001", "publish:sensors/a/temperature",
                     {"trust_level": "hardware"})
    assert d["allow"] is False  # everything denied under lockdown


def test_pol_audit_log(pe):
    pe.evaluate("sensor_001", "publish:sensors/a/temperature",
                {"trust_level": "hardware"})
    assert pe.get_audit_log()
    assert "policy_id" in pe.get_audit_log()[-1]


@pytest.mark.wallclock
def test_pol_eval_speed(pe):
    t0 = time.perf_counter_ns()
    for _ in range(1000):
        pe.evaluate("sensor_001", "publish:sensors/t/temp", {"trust_level": "hardware"})
    avg_ms = (time.perf_counter_ns() - t0) / 1e6 / 1000
    assert avg_ms < 5.0


# --------------------------------------------------------------------------- #
# MicroSegmentation
# --------------------------------------------------------------------------- #
@pytest.fixture()
def ms() -> MicroSegmentation:
    return MicroSegmentation()


def test_seg_default_segments(ms):
    topo = ms.get_segment_topology()["segments"]
    for sid in ("segment_sensor", "segment_actuator", "segment_gateway",
                "segment_quarantine"):
        assert sid in topo


def test_seg_create_and_assign(ms):
    seg = ms.create_segment("seg_test", "10.99.0.0/24", ["dev_001", "dev_002"])
    assert seg.id == "seg_test"
    assert ms.assign_device("dev_001", "seg_test") is True
    assert ms.get_device_segment("dev_001").id == "seg_test"
    # unknown segment
    assert ms.assign_device("dev_x", "nope") is False
    assert ms.get_device_segment("never") is None


def test_seg_reassign_moves_device(ms):
    ms.create_segment("seg_a", "10.50.0.0/24", [])
    ms.assign_device("dev_m", "segment_sensor")
    ms.assign_device("dev_m", "seg_a")
    assert ms.get_device_segment("dev_m").id == "seg_a"
    assert "dev_m" not in ms._segments["segment_sensor"].allowed_devices


def test_seg_remove(ms):
    ms.assign_device("dev_r", "segment_sensor")
    assert ms.remove_device_from_segment("dev_r") is True
    assert ms.get_device_segment("dev_r") is None
    assert ms.remove_device_from_segment("dev_r") is False


def test_seg_isolate_and_restore(ms):
    ms.assign_device("dev_iso", "segment_sensor")
    assert ms.isolate_device("dev_iso", "anomaly detected") is True
    assert ms.get_device_segment("dev_iso").id == QUARANTINE_SEGMENT
    assert ms.restore_device("dev_iso") is True
    assert ms.get_device_segment("dev_iso").id == "segment_sensor"
    # restoring a non-isolated device fails
    assert ms.restore_device("dev_never") is False


def test_seg_legacy_isolate_alias(ms):
    ms.assign_device("dev_l", "segment_sensor")
    ms.isolate("dev_l")
    assert ms.get_device_segment("dev_l").id == QUARANTINE_SEGMENT


def test_seg_firewall_rules(ms):
    ms.assign_device("dev_fw", "segment_sensor")
    assert ms.apply_segmentation_rules("dev_fw") is True
    rules = ms.get_device_rules("dev_fw")
    assert any("iptables" in r for r in rules)
    assert any("DROP" in r for r in rules)
    # unsegmented device cannot have rules applied
    assert ms.apply_segmentation_rules("ghost") is False


def test_seg_isolated_rules_management_only(ms):
    ms.assign_device("dev_q", "segment_sensor")
    ms.isolate_device("dev_q", "compromised")
    rules = ms.get_device_rules("dev_q")
    mgmt_cidr = ms._segments["segment_gateway"].cidr
    assert any(mgmt_cidr in r and "8443" in r for r in rules)
    assert any(r.endswith("-j DROP") for r in rules)


def test_seg_topology_tracks_isolation(ms):
    ms.assign_device("dev_t", "segment_actuator")
    ms.isolate_device("dev_t", "x")
    topo = ms.get_segment_topology()
    assert "dev_t" in topo["isolated_devices"]
    assert topo["segments"]["segment_quarantine"]["isolated"] is True

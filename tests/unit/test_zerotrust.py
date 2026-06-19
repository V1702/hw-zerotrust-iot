"""Unit tests — zero-trust auth, policy engine, identity manager, micro-seg."""
import pytest


def test_policy_allow(policy_engine):
    from core.zerotrust.policy_engine import Decision
    d = policy_engine.evaluate("dev_001", "esp32_v1", "attested", "aes_encrypt")
    assert d == Decision.ALLOW


def test_policy_deny_unknown_op(policy_engine):
    from core.zerotrust.policy_engine import Decision
    d = policy_engine.evaluate("dev_001", "esp32_v1", "attested", "ssh_exec")
    assert d == Decision.DENY


def test_policy_deny_low_trust(policy_engine):
    from core.zerotrust.policy_engine import Decision
    d = policy_engine.evaluate("dev_001", "esp32_v1", "unverified", "aes_encrypt")
    assert d == Decision.DENY


def test_identity_issue_cert(identity_manager):
    cert_pem, key_pem = identity_manager.issue_device_cert("dev_test_001")
    assert b"CERTIFICATE" in cert_pem
    assert b"PRIVATE KEY" in key_pem


def test_identity_verify_cert(identity_manager):
    cert_pem, _ = identity_manager.issue_device_cert("dev_verify_001")
    from cryptography import x509
    cert = x509.load_pem_x509_certificate(cert_pem)
    cert_der = cert.public_bytes(__import__("cryptography.hazmat.primitives.serialization", fromlist=["Encoding"]).Encoding.DER)
    device_id = identity_manager.verify_device_cert(cert_der)
    assert device_id == "dev_verify_001"


def test_micro_seg_assign():
    from core.zerotrust.micro_seg import MicroSegmentation
    seg = MicroSegmentation()
    rule = seg.assign_segment("dev_001")
    assert rule.vlan_id >= 100
    assert seg.is_allowed("dev_001", "gateway.ztiot.local", 8443)
    assert not seg.is_allowed("dev_001", "gateway.ztiot.local", 22)


def test_micro_seg_isolate():
    from core.zerotrust.micro_seg import MicroSegmentation
    seg = MicroSegmentation()
    seg.assign_segment("dev_iso")
    seg.isolate("dev_iso")
    assert not seg.is_allowed("dev_iso", "gateway.ztiot.local", 8443)

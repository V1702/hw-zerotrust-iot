"""Security/penetration tests — verify defenses hold against simulated attacks."""
import pytest
import numpy as np


@pytest.mark.security
def test_wrong_pin_rejected(hsm):
    result = hsm.C_Login(1, "wrong_pin")
    assert result != 0  # must not be CKR_OK


@pytest.mark.security
def test_replay_token_rejected(hsm, puf_engine, policy_engine):
    from core.zerotrust.auth_engine import AuthEngine
    auth = AuthEngine(hsm, puf_engine, policy_engine)
    token = auth.authenticate_device("dev_sec_001", b"cert", b"resp", b"\x01" * 32)
    assert token is not None
    # A revoked token must not validate (replay protection).
    assert auth.revoke_token(token.token) is True
    assert auth.validate_token(token.token) is None


@pytest.mark.security
def test_max_auth_attempts_lockout(hsm, puf_engine, policy_engine):
    from core.zerotrust.auth_engine import AuthEngine
    auth = AuthEngine(hsm, puf_engine, policy_engine)
    # Exhaust the rate-limit window with failed challenge responses
    # (a fresh challenge each time forces every attempt to fail and count).
    for _ in range(AuthEngine.MAX_ATTEMPTS + 1):
        auth.issue_challenge("dev_lockout")
        auth.authenticate_device("dev_lockout", b"cert", b"wrong", b"\xff" * 32)
    # Further attempts are now rate-limited / rejected.
    assert auth.authenticate_device("dev_lockout", b"cert", b"resp", b"\x00" * 32) is None


@pytest.mark.security
def test_policy_deny_all_default(policy_engine):
    d = policy_engine.evaluate("unknown_dev", "admin:system", {"trust_level": "unknown"})
    assert d["allow"] is False


@pytest.mark.security
def test_secure_storage_wrong_password():
    from core.hsm.secure_storage import SecureStorage
    from cryptography.exceptions import InvalidTag
    s1 = SecureStorage("correct_password_32_chars_padded!")
    s1.put("k", b"secret")
    s2 = SecureStorage("wrong_password_32_chars_padded!!")
    with pytest.raises((InvalidTag, Exception)):
        s2.get("k")

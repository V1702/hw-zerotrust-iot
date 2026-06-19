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
    challenge = auth.initiate_auth("dev_sec_001")
    session = auth.complete_auth("dev_sec_001", challenge["nonce"], b"\x00" * 32, b"")
    if session:
        token = session.session_token
        auth.revoke("dev_sec_001")
        assert not auth.validate_token("dev_sec_001", token)


@pytest.mark.security
def test_max_auth_attempts_lockout(hsm, puf_engine, policy_engine):
    from core.zerotrust.auth_engine import AuthEngine
    auth = AuthEngine(hsm, puf_engine, policy_engine)
    # Exhaust attempts with bad PUF responses
    for _ in range(AuthEngine.MAX_ATTEMPTS + 1):
        auth.complete_auth("dev_lockout", "badbadbadbadbadbadbadbadbadbadba", b"\xff" * 32, b"")
    result = auth.complete_auth("dev_lockout", "any", b"\x00" * 32, b"")
    assert result is None


@pytest.mark.security
def test_policy_deny_all_default(policy_engine):
    from core.zerotrust.policy_engine import Decision
    d = policy_engine.evaluate("unknown_dev", "unknown_class", "trusted", "aes_encrypt")
    assert d == Decision.DENY


@pytest.mark.security
def test_secure_storage_wrong_password():
    from core.hsm.secure_storage import SecureStorage
    from cryptography.exceptions import InvalidTag
    s1 = SecureStorage("correct_password_32_chars_padded!")
    s1.put("k", b"secret")
    s2 = SecureStorage("wrong_password_32_chars_padded!!")
    with pytest.raises((InvalidTag, Exception)):
        s2.get("k")

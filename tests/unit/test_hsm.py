"""Unit tests — HSM simulator, key manager, PUF, secure storage."""
import pytest
import numpy as np


def test_hsm_init(hsm):
    assert hsm._hsm is not None


def test_hsm_login(hsm):
    result = hsm.C_Login(1, "123456")
    assert result == 0  # CKR_OK


def test_key_generation(hsm):
    rv = hsm.C_GenerateKey(1, 1, "aes128", "test_key")
    assert rv == 0


def test_aes_encrypt_decrypt(hsm):
    hsm.C_GenerateKey(1, 1, "aes128", "enc_key")
    rv, ct = hsm.C_Encrypt(1, 1, b"Hello, ZeroTrust" )
    assert rv == 0
    assert len(ct) == 16
    assert ct != b"Hello, ZeroTrust"


def test_ecdsa_sign(hsm):
    hsm.C_GenerateKey(1, 2, "ecc_p256", "sign_key")
    rv, sig = hsm.C_Sign(1, 2, b"test message for ECDSA")
    assert rv == 0
    assert len(sig) > 0


def test_power_traces_emitted(hsm):
    traces = hsm.get_traces()
    assert isinstance(traces, list)


def test_puf_enrollment(puf_engine):
    result = puf_engine.enroll(num_challenges=5)
    assert result["crp_count"] >= 5


def test_puf_verify_known_challenge(puf_engine):
    challenge = puf_engine.get_fresh_challenge()
    response = puf_engine._generate_response(challenge)
    assert puf_engine.verify(challenge, response)


def test_puf_reject_wrong_response(puf_engine):
    challenge = puf_engine.get_fresh_challenge()
    bad_response = b"\xff" * 32
    assert not puf_engine.verify(challenge, bad_response)


def test_secure_storage_put_get():
    from core.hsm.secure_storage import SecureStorage
    store = SecureStorage("test_master_password_32_chars!!")
    store.put("key_001", b"supersecret_key_data")
    retrieved = store.get("key_001")
    assert retrieved == b"supersecret_key_data"


def test_secure_storage_delete():
    from core.hsm.secure_storage import SecureStorage
    store = SecureStorage("test_master_password_32_chars!!")
    store.put("key_del", b"data")
    assert store.delete("key_del")
    with pytest.raises(KeyError):
        store.get("key_del")

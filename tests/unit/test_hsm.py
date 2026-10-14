"""Unit tests for the HSM + PUF core (Phase 2).

Covers HSMInterface, KeyManager, PUFEngine, SecureStorage and HardwareBridge.
Target coverage >= 85% across core/hsm.
"""
import numpy as np
import pytest

from core.hsm.hsm_interface import (HSMInterface, HSMConnectionError,
                                    HSMKeyError, HSMOperationError)
from core.hsm.key_manager import KeyManager, KeyInfo
from core.hsm.puf_engine import PUFEngine
from core.hsm.secure_storage import SecureStorage
from core.hsm.hw_bridge import HardwareBridge

LIB = "/usr/lib/softhsm/libsofthsm2.so"


# --------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def hsm():
    h = HSMInterface(pkcs11_lib_path=LIB, token_label="ztiot_token", pin="123456")
    assert h.connect()
    yield h
    h.disconnect()


@pytest.fixture(scope="module")
def rsa_handle(hsm):
    return hsm.generate_key("RSA-4096", "rsa_test_key")


@pytest.fixture(scope="module")
def ec_handle(hsm):
    return hsm.generate_key("EC-P256", "ec_test_key")


# --------------------------------------------------------- HSMInterface
def test_connect_and_backend(hsm):
    assert hsm._connected is True
    assert hsm.backend == "software-pkcs11"
    assert hsm._native_available() is False  # no PyKCS11/lib on Windows


def test_connect_retry_then_fail(monkeypatch):
    monkeypatch.setattr(HSMInterface, "RETRY_BACKOFF_S", 0.0)
    bad = HSMInterface(pkcs11_lib_path=LIB, token_label="t", pin="")
    with pytest.raises(HSMConnectionError):
        bad.connect()


def test_operation_requires_connection():
    h = HSMInterface(pkcs11_lib_path=LIB, token_label="t", pin="123456")
    with pytest.raises(HSMConnectionError):
        h.generate_key("AES-256-GCM", "x")


def test_generate_unsupported_key_type(hsm):
    with pytest.raises(HSMKeyError):
        hsm.generate_key("AES-128", "weak")


def test_aes_encrypt_decrypt_roundtrip(hsm):
    kh = hsm.generate_key("AES-256-GCM", "aes_rt")
    data = b"test_data_for_verification_12345"
    ct = hsm.encrypt(kh, data)
    assert ct != data and len(ct) > len(data)
    assert hsm.decrypt(kh, ct) == data
    hsm.destroy_key(kh)


def test_aes_decrypt_tamper_detected(hsm):
    kh = hsm.generate_key("AES-256-GCM", "aes_tamper")
    ct = bytearray(hsm.encrypt(kh, b"hello world"))
    ct[-1] ^= 0xFF
    with pytest.raises(HSMOperationError):
        hsm.decrypt(kh, bytes(ct))
    with pytest.raises(HSMOperationError):
        hsm.decrypt(kh, b"short")


def test_rsa_encrypt_decrypt(hsm, rsa_handle):
    data = b"rsa-oaep-secret"
    ct = hsm.encrypt(rsa_handle, data)
    assert hsm.decrypt(rsa_handle, ct) == data


def test_rsa_sign_verify(hsm, rsa_handle):
    data = b"sign me"
    sig = hsm.sign(rsa_handle, data)
    assert hsm.verify(rsa_handle, data, sig) is True
    assert hsm.verify(rsa_handle, b"tampered", sig) is False


def test_ec_sign_verify(hsm, ec_handle):
    data = b"ecdsa message"
    sig = hsm.sign(ec_handle, data)
    assert hsm.verify(ec_handle, data, sig) is True
    assert hsm.verify(ec_handle, data + b"x", sig) is False


def test_ec_encrypt_unsupported(hsm, ec_handle):
    with pytest.raises(HSMOperationError):
        hsm.encrypt(ec_handle, b"data")


def test_sign_unsupported_for_aes(hsm):
    kh = hsm.generate_key("AES-256-GCM", "aes_nosign")
    with pytest.raises(HSMOperationError):
        hsm.sign(kh, b"data")
    hsm.destroy_key(kh)


def test_unknown_handle_raises(hsm):
    with pytest.raises(HSMKeyError):
        hsm.decrypt("deadbeef", b"x")
    with pytest.raises(HSMKeyError):
        hsm.destroy_key("deadbeef")


def test_get_random(hsm):
    r = hsm.get_random(16)
    assert len(r) == 16 and r != hsm.get_random(16)
    with pytest.raises(HSMOperationError):
        hsm.get_random(0)


def test_list_keys_and_handle_lookup(hsm):
    kh = hsm.generate_key("AES-256-GCM", "listed_key")
    labels = [k["label"] for k in hsm.list_keys()]
    assert "listed_key" in labels
    assert hsm.get_key_handle("listed_key") == kh
    with pytest.raises(HSMKeyError):
        hsm.get_key_handle("nonexistent")
    hsm.destroy_key(kh)


def test_export_import_public_key(hsm, ec_handle, rsa_handle):
    ec_pem = hsm.export_public_key(ec_handle)
    assert b"PUBLIC KEY" in ec_pem
    imported = hsm.import_public_key(ec_pem, "imported_ec")
    # verify works with public-only imported key
    sig = hsm.sign(ec_handle, b"data")
    assert hsm.verify(imported, b"data", sig) is True
    with pytest.raises(HSMKeyError):       # cannot sign with public-only
        hsm.sign(imported, b"data")
    rsa_pem = hsm.export_public_key(rsa_handle)
    assert b"PUBLIC KEY" in rsa_pem


def test_export_public_key_rejects_symmetric(hsm):
    kh = hsm.generate_key("AES-256-GCM", "sym_nopub")
    with pytest.raises(HSMKeyError):
        hsm.export_public_key(kh)
    hsm.destroy_key(kh)


def test_get_traces(hsm):
    assert isinstance(hsm.get_traces(), list)


# --------------------------------------------------------------- KeyManager
@pytest.fixture(scope="module")
def km(hsm):
    return KeyManager(hsm, sqlite_path=":memory:", rotation_interval_s=3600)


def test_device_identity_key(km):
    kp = km.generate_device_identity_key("dev_001")
    assert kp.key_type == "EC-P256"
    assert b"PUBLIC KEY" in kp.public_pem
    assert km.get_key(kp.label) == kp.handle


def test_session_key(km):
    sk = km.generate_session_key("sess_abc")
    assert len(sk) == 32


def test_rotate_key(km):
    km.generate_device_identity_key("dev_rotate")
    old = km.get_key("device-identity-dev_rotate")
    new = km.rotate_key("device-identity-dev_rotate")
    assert new != old


def test_rotate_unknown_key(km):
    with pytest.raises(HSMKeyError):
        km.rotate_key("does-not-exist")


def test_delete_key(km):
    km.generate_session_key("sess_del")
    assert km.delete_key("session-sess_del") is True
    assert km.delete_key("session-sess_del") is False


def test_export_import_via_manager(km, hsm):
    kp = km.generate_device_identity_key("dev_export")
    pem = km.export_public_key(kp.label)
    handle = km.import_public_key(pem, "imported_via_km")
    assert handle is not None
    infos = {i.label for i in km.list_device_keys()}
    assert "imported_via_km" in infos


def test_validate_key_type_rejected(hsm):
    weak_mgr = KeyManager(hsm, sqlite_path=":memory:")
    with pytest.raises(HSMKeyError):
        weak_mgr._validate_key_type("RSA-2048")


def test_needs_rotation_and_cycle(hsm):
    mgr = KeyManager(hsm, sqlite_path=":memory:", rotation_interval_s=-1)
    mgr.generate_device_identity_key("dev_expired")
    label = "device-identity-dev_expired"
    assert mgr.needs_rotation(label) is True
    assert mgr.needs_rotation("missing") is False
    rotated = mgr.run_rotation_cycle()
    assert label in rotated


def test_rotation_scheduler_lifecycle(km):
    km.start_rotation_scheduler(check_period_s=0.05)
    km.start_rotation_scheduler(check_period_s=0.05)  # idempotent
    import time
    time.sleep(0.12)
    km.stop_rotation_scheduler()
    assert km._scheduler is None


def test_metadata_store_backend(km):
    assert km.store.backend == "sqlite"
    km.store.close()
    km.store = type(km.store)(sqlite_path=":memory:")  # reopen for safety


# --------------------------------------------------------------- PUFEngine
def test_puf_enroll_returns_sample_challenge():
    puf = PUFEngine("puf_dev_001")
    data = puf.enroll(num_rounds=5)
    assert data["crp_count"] == 5
    assert isinstance(data["sample_challenge"], bytes)
    assert "fingerprint" in data


def test_puf_enroll_legacy_alias():
    puf = PUFEngine("puf_legacy")
    data = puf.enroll(num_challenges=6)
    assert data["crp_count"] == 6


def test_puf_fingerprint_size_and_stability():
    puf = PUFEngine("puf_fp")
    fp = puf.get_device_fingerprint()
    assert len(fp) == 32
    assert fp == puf.get_device_fingerprint()


def test_puf_authenticate_reliability():
    puf = PUFEngine("puf_rel")
    challenge = puf.enroll()["sample_challenge"]
    responses = [puf.authenticate(challenge) for _ in range(20)]
    assert all(r == responses[0] for r in responses)  # fuzzy-extracted, stable
    assert puf.verify_response(challenge, responses[0]) is True
    assert puf.verify_response(challenge, b"\x00" * 32) is False


def test_puf_uniqueness_across_devices():
    devs = [PUFEngine(f"uniq_dev_{i:03d}") for i in range(10)]
    bits = np.array([np.unpackbits(np.frombuffer(d.get_device_fingerprint(),
                                                 dtype=np.uint8)) for d in devs])
    hds = [np.mean(bits[i] != bits[j])
           for i in range(len(devs)) for j in range(i + 1, len(devs))]
    assert np.mean(hds) * 100 > 45.0


def test_puf_health_metrics():
    puf = PUFEngine("puf_health")
    h = puf.check_puf_health(num_samples=10, num_peers=4)
    assert h["reliability"] > 90.0
    assert 30.0 < h["uniformity"] < 70.0
    assert h["uniqueness"] > 0.0


def test_puf_fuzzy_extractor_uncorrectable():
    puf = PUFEngine("puf_fuzz")
    ch = b"\x01" * 16
    helper = puf._golden_response(ch)
    garbage = b"\xff" * 32
    out = puf._apply_fuzzy_extractor(garbage, helper)
    assert len(out) == 32  # falls back to raw bits, still 256-bit key


def test_puf_legacy_methods():
    puf = PUFEngine("puf_legacy2")
    puf.enroll(num_rounds=3)
    ch = puf.get_fresh_challenge()
    resp = puf._generate_response(ch)
    assert puf.verify(ch, resp) is True
    assert puf.verify(ch, b"\x00" * 32) is False
    # fresh challenge with empty DB
    assert isinstance(PUFEngine("empty").get_fresh_challenge(), bytes)


# ------------------------------------------------------------- SecureStorage
def test_secure_storage_crud():
    store = SecureStorage(master_password="correct horse battery staple")
    store.store("k1", b"secret-value", {"owner": "dev_001"})
    assert store.retrieve("k1") == b"secret-value"
    assert store.list_keys() == ["k1"]
    assert store.list_keys(prefix="z") == []
    assert store.delete("k1") is True
    assert store.delete("k1") is False
    with pytest.raises(KeyError):
        store.retrieve("k1")


def test_secure_storage_integrity():
    store = SecureStorage(master_key=b"\x01" * 32)
    store.store("a", b"aaa", {})
    store.store("b", b"bbb", {})
    assert store.integrity_check() is True
    # tamper with stored ciphertext -> integrity + retrieve must fail
    # flip a bit: overwriting with a constant is a no-op 1 time in 256
    ct = store._store["a"].ciphertext
    store._store["a"].ciphertext = ct[:-1] + bytes([ct[-1] ^ 0x01])
    assert store.integrity_check() is False
    with pytest.raises(ValueError):
        store.retrieve("a")


def test_secure_storage_key_derivation_and_init():
    store = SecureStorage(master_key=b"\x02" * 32)
    dk1 = store._derive_storage_key(b"\x02" * 32, b"salt0000000000000ctx")
    dk2 = store._derive_storage_key(b"\x02" * 32, b"salt0000000000000ctx")
    assert dk1 == dk2 and len(dk1) == 32
    with pytest.raises(ValueError):
        SecureStorage()


def test_secure_storage_legacy_put_get():
    store = SecureStorage(master_password="pw")
    store.put("legacy", b"data")
    assert store.get("legacy") == b"data"


# ------------------------------------------------------------- HardwareBridge
@pytest.fixture(scope="module")
def bridge():
    return HardwareBridge()


def test_power_trace(bridge):
    trace = bridge.read_power_trace("dev_001", duration_ms=1)
    assert isinstance(trace, np.ndarray)
    assert len(trace) == bridge.power_samples(1)


def test_em_trace(bridge):
    trace = bridge.read_em_trace("dev_001", duration_ms=1)
    assert isinstance(trace, np.ndarray)
    assert len(trace) == bridge.em_samples(1)


def test_inject_fault(bridge):
    assert bridge.inject_fault("dev_001", "voltage_glitch") is True
    assert bridge.inject_fault("dev_001", "bogus_fault") is False
    # injected fault perturbs subsequent power trace
    trace = bridge.read_power_trace("dev_001", duration_ms=1)
    assert trace.max() > 400.0


def test_device_status(bridge):
    ok = bridge.get_device_status("dev_001")
    assert ok["configured"] is True and ok["type"] == "ESP32"
    unknown = bridge.get_device_status("dev_999")
    assert unknown["configured"] is False

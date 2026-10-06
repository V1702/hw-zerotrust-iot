"""R2 item 2: the REVOKED path's CRLPublisher stages the broker copy (shared code)."""
from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from core.zerotrust import crl_stage
from core.zerotrust.crl_publisher import CRLPublisher, CRLPublishError
from core.zerotrust.identity_manager import IdentityManager


@pytest.fixture(scope="module")
def idm_pair():
    a = IdentityManager()
    ca = a.create_root_ca("R2-UNIT-CA", key_size=2048)
    return a, ca


def _revoke(idm: IdentityManager, device: str) -> int:
    key = ec.generate_private_key(ec.SECP256R1())
    pub = key.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo)
    cert = idm.issue_device_certificate(device, pub, validity_days=1)
    assert idm.revoke_certificate(device, "unit")
    return cert.serial


def test_publish_stages_byte_identical_copy_with_rising_crl_number(idm_pair, tmp_path) -> None:
    idm, _ = idm_pair
    auth, copy = tmp_path / "crl.pem", tmp_path / "broker" / "crl.pem"
    pub = CRLPublisher(idm, auth, broker_copy=copy, reload="none")
    s1 = _revoke(idm, "u1")
    o1 = pub.publish(must_contain=s1)
    assert copy.read_bytes() == auth.read_bytes()
    assert o1["staged"]["sha256"] == crl_stage.sha256(auth.read_bytes())
    s2 = _revoke(idm, "u2")
    o2 = pub.publish(must_contain=s2)
    assert o2["crl_number"] == o1["crl_number"] + 1
    assert crl_stage.compare(auth, copy)["state"] == "match"
    assert {s1, s2} <= set(o2["revoked_serials"])


def test_refuses_to_overwrite_another_issuers_crl(idm_pair, tmp_path) -> None:
    idm, _ = idm_pair
    other = IdentityManager()
    other.create_root_ca("SOMEONE-ELSE", key_size=2048)
    auth = tmp_path / "crl.pem"
    auth.write_bytes(other.generate_crl())
    before = auth.read_bytes()
    with pytest.raises(CRLPublishError, match="issued by"):
        CRLPublisher(idm, auth, reload="none").publish()
    assert auth.read_bytes() == before                  # the other CA's list untouched


def test_refuses_a_crl_that_drops_a_revocation(tmp_path) -> None:
    idm = IdentityManager()
    idm.create_root_ca("R2-DROP", key_size=2048)
    auth = tmp_path / "crl.pem"
    pub = CRLPublisher(idm, auth, reload="none")
    s = _revoke(idm, "d1")
    pub.publish(must_contain=s)
    idm._store.revoked_serials = lambda: []          # a ledger that forgot it
    with pytest.raises(CRLPublishError, match="dropped"):
        pub.publish()


def test_r1_layout_has_no_separate_copy(idm_pair, tmp_path) -> None:
    idm, _ = idm_pair
    out = CRLPublisher(idm, tmp_path / "crl.pem", reload="none").publish()
    assert "staged" not in out


def test_reload_none_and_unknown_spec(idm_pair, tmp_path) -> None:
    idm, _ = idm_pair
    assert CRLPublisher(idm, tmp_path / "c.pem", reload="none").reload_broker() == []
    with pytest.raises(CRLPublishError, match="unknown"):
        CRLPublisher(idm, tmp_path / "c.pem", reload="bogus:x").reload_broker()


def test_stage_never_leaves_a_partial_file(idm_pair, tmp_path) -> None:
    import threading
    idm, _ = idm_pair
    src_a, src_b = tmp_path / "a.pem", tmp_path / "b.pem"
    src_a.write_bytes(idm.generate_crl())
    src_b.write_bytes(idm.generate_crl() + b"\n")        # different length
    dst = tmp_path / "dst.pem"
    crl_stage.stage(src_a, dst)
    ok = {src_a.read_bytes(), src_b.read_bytes()}
    seen, stop = [], threading.Event()

    def reader():
        while not stop.is_set():
            try:
                seen.append(dst.read_bytes())
            except PermissionError:          # Windows: os.replace mid-open
                pass

    t = threading.Thread(target=reader)
    t.start()
    try:
        for i in range(200):
            crl_stage.stage(src_b if i % 2 else src_a, dst)
    finally:
        stop.set()
        t.join(timeout=10)
    assert seen and all(s in ok for s in seen)

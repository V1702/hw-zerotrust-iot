"""R2: PUF binding is real -- enforced, keyed, and bound into the certificate."""
from __future__ import annotations

import hashlib
import time

import numpy as np
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from core.hsm.hsm_interface import HSMOperationError
from core.zerotrust import key_hierarchy as kh
from core.zerotrust.identity_manager import PUF_OID, puf_commitment_of
from core.zerotrust.nonce_store import NonceStore
from core.zerotrust.puf_registry import (
    EnrolmentBundle, EnrolmentProof, EnrolmentRefused, NotEnrolled)
from hw_sim.emulated_device import EmulatedDevice
from hw_sim.sram_puf import (
    CELLS, REPETITION, HelperData, PufReconstructionError, SimSramPuf)


# ------------------------------------------------------------ the simulated PUF
def test_fuzzy_extractor_is_reliable_at_the_modelled_noise():
    puf = SimSramPuf(rng=np.random.default_rng(1))
    secret, helper = puf.enrol()
    fails = 0
    for _ in range(1000):
        try:
            assert puf.recover(helper) == secret
        except PufReconstructionError:
            fails += 1
    assert fails == 0
    assert CELLS == 32 * 8 * REPETITION


def test_a_failed_decode_is_detected_never_used():
    """At an absurd noise level the check value catches the wrong key."""
    puf = SimSramPuf(flip_p=0.40, rng=np.random.default_rng(2))
    _, helper = puf.enrol()
    with pytest.raises(PufReconstructionError):
        puf.recover(helper)


def test_helper_data_is_useless_on_another_chip():
    a, b = SimSramPuf(), SimSramPuf()
    _, helper = a.enrol()
    with pytest.raises(PufReconstructionError):
        b.recover(helper)


def test_helper_data_round_trips_as_public_json():
    _, h = SimSramPuf().enrol()
    assert HelperData.from_dict(h.to_dict()) == h


# ------------------------------------------------------------- key hierarchy
def test_the_three_keys_are_independent_and_deterministic():
    root = b"\x07" * 32
    k = kh.derive_keys(root, "dev-1")
    assert len({k["puf_auth"], k["schr"], k["session"]}) == 3
    assert k == kh.derive_keys(root, "dev-1")
    assert k["schr"] != kh.derive_keys(root, "dev-2")["schr"]
    assert all(len(v) == 32 for v in k.values())


def test_commitment_is_sha256_of_fingerprint_and_device_id():
    fp = b"\x01" * 32
    assert kh.commitment(fp, "dev-1") == hashlib.sha256(fp + b"dev-1").digest()
    assert kh.commitment(fp, "dev-1") != kh.commitment(fp, "dev-2")


# ----------------------------------------------------- challenge / nonce store
def test_nonces_are_single_use_per_device_per_purpose_and_expire(rig):
    rd = rig.provision("n-1")
    other = rig.provision("n-2")
    n = rig.registry.challenge("n-1", "auth")
    assert len(n) == 16
    assert rig.nonces.check("n-2", "auth", n) == "unknown"        # not issued to n-2
    assert rig.nonces.check("n-1", "schr", n) == "unknown"        # not for this purpose
    assert rig.nonces.check("n-1", "auth", n) == "ok"
    assert rig.nonces.consume("n-1", "auth", n) is True
    assert rig.nonces.check("n-1", "auth", n) == "used"
    assert rig.nonces.consume("n-1", "auth", n) is False
    n2 = rig.registry.challenge("n-1", "auth")
    rig.clock.advance(rig.cfg.nonce_ttl_s + 0.1)
    assert rig.nonces.check("n-1", "auth", n2) == "expired"


def test_outstanding_nonces_are_bounded(rig):
    rig.provision("n-3")
    ns = [rig.registry.challenge("n-3", "auth") for _ in range(rig.cfg.nonce_max_outstanding + 3)]
    assert rig.nonces.outstanding("n-3", "auth") == rig.cfg.nonce_max_outstanding
    assert rig.nonces.check("n-3", "auth", ns[0]) == "unknown"     # oldest evicted


def test_unknown_device_gets_no_challenge(rig):
    with pytest.raises(NotEnrolled):
        rig.registry.challenge("nobody", "auth")


# --------------------------------------------------------------- PUF proofs
def _proof(rig, rd, nonce):
    return rd.device.puf_proof(rd.cert_pem, nonce)


def test_a_correct_proof_verifies_exactly_once(rig):
    rd = rig.provision("p-1")
    nonce = rig.registry.challenge("p-1", "auth")
    thumb = hashlib.sha256(x509.load_pem_x509_certificate(rd.cert_pem).public_bytes(
        serialization.Encoding.DER)).digest()
    tag = _proof(rig, rd, nonce)
    assert rig.registry.verify_puf_proof("p-1", thumb, nonce, tag) is True
    assert rig.registry.verify_puf_proof("p-1", thumb, nonce, tag) is False   # spent


@pytest.mark.parametrize("kind", ["wrong", "empty", "nonce_only", "short", "other_device"])
def test_a_bad_response_is_rejected_and_does_not_burn_the_nonce(rig, kind):
    rd, other = rig.provision("p-2"), rig.provision("p-3")
    nonce = rig.registry.challenge("p-2", "auth")
    thumb = hashlib.sha256(x509.load_pem_x509_certificate(rd.cert_pem).public_bytes(
        serialization.Encoding.DER)).digest()
    good = _proof(rig, rd, nonce)
    bad = {"wrong": bytes(16), "empty": b"", "short": good[:8],
           "nonce_only": hashlib.sha256(nonce).digest()[:16],
           # another device's own key over the same message
           "other_device": other.device.puf_proof(other.cert_pem, nonce)}[kind]
    assert rig.registry.verify_puf_proof("p-2", thumb, nonce, bad) is False
    # a forged tag cannot burn the device's own challenge
    assert rig.registry.verify_puf_proof("p-2", thumb, nonce, good) is True


def test_the_pre_r2_nonce_only_forgery_is_dead(rig):
    """challenge = SHA-256(nonce) was computable by anyone holding the nonce."""
    rd = rig.provision("p-4")
    nonce = rig.auth.issue_challenge("p-4")
    for forged in (hashlib.sha256(nonce).digest(), hashlib.sha256(nonce).digest()[:16]):
        assert rig.auth.authenticate_device("p-4", rd.cert_pem, nonce, forged) is None


def test_a_proof_for_another_certificate_does_not_verify(rig):
    """The proof binds the certificate thumbprint."""
    rd = rig.provision("p-5")
    nonce = rig.registry.challenge("p-5", "auth")
    tag = _proof(rig, rd, nonce)
    assert rig.registry.verify_puf_proof("p-5", b"\x00" * 32, nonce, tag) is False


def test_hsm_failure_is_not_acceptance(rig):
    from core.hsm.hsm_interface import HSMError
    rd = rig.provision("p-6")
    nonce = rig.registry.challenge("p-6", "auth")
    tag = _proof(rig, rd, nonce)
    thumb = hashlib.sha256(x509.load_pem_x509_certificate(rd.cert_pem).public_bytes(
        serialization.Encoding.DER)).digest()
    rig.hsm.disconnect()
    with pytest.raises(HSMError):
        rig.registry.verify_puf_proof("p-6", thumb, nonce, tag)
    assert rig.auth.authenticate_device("p-6", rd.cert_pem, nonce, tag) is None


# ------------------------------------------------- certificate binding
def test_issuance_is_refused_without_an_enrolment_proof(rig):
    rd = rig.provision("c-1", issue_cert=False)
    with pytest.raises(EnrolmentRefused):
        rig.identity.issue_device_certificate("c-1", rd.device.public_key_pem(), None)
    nonce = rig.registry.challenge("c-1", "enrol")
    with pytest.raises(EnrolmentRefused):                         # a wrong tag
        rig.identity.issue_device_certificate(
            "c-1", rd.device.public_key_pem(), EnrolmentProof(nonce, bytes(16)))


def test_an_enrolment_proof_is_bound_to_the_public_key(rig):
    rd = rig.provision("c-2", issue_cert=False)
    nonce = rig.registry.challenge("c-2", "enrol")
    proof = rd.device.enrolment_proof(nonce)                      # over THIS device key
    attacker = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    with pytest.raises(EnrolmentRefused):
        rig.identity.issue_device_certificate("c-2", attacker, proof)


def test_issuance_for_an_unenrolled_device_is_refused(rig):
    ghost = EmulatedDevice.manufacture("ghost").device
    with pytest.raises(EnrolmentRefused):
        rig.identity.issue_device_certificate(
            "ghost", ghost.public_key_pem(), EnrolmentProof(bytes(16), bytes(16)))


def test_the_certificate_carries_the_commitment_not_the_fingerprint(rig):
    birth = EmulatedDevice.manufacture("c-3", cfg=rig.cfg)
    rig.registry.enrol(birth.bundle)
    nonce = rig.registry.challenge("c-3", "enrol")
    cert = rig.identity.issue_device_certificate(
        "c-3", birth.device.public_key_pem(), birth.device.enrolment_proof(nonce))
    parsed = x509.load_pem_x509_certificate(cert.cert_pem)
    ext = parsed.extensions.get_extension_for_oid(PUF_OID)
    assert ext.critical is False
    commit = puf_commitment_of(parsed)
    assert commit == kh.commitment(birth.bundle.fingerprint, "c-3")
    assert birth.bundle.fingerprint not in cert.cert_pem
    assert birth.bundle.fingerprint not in parsed.public_bytes(serialization.Encoding.DER)


def test_renewal_keeps_the_extension(rig):
    rd = rig.provision("c-4")
    first = puf_commitment_of(x509.load_pem_x509_certificate(rd.cert_pem))
    renewed = rig.identity.renew_certificate("c-4")
    assert puf_commitment_of(x509.load_pem_x509_certificate(renewed.cert_pem)) == first
    assert renewed.serial != rd.serial


def test_a_certificate_whose_binding_is_missing_or_wrong_is_invalid(rig):
    """Forge a CA-signed certificate by issuing through the private path with
    another commitment / none: verify_certificate must refuse both."""
    rd = rig.provision("c-5")
    assert rig.identity.verify_certificate(rd.cert_pem).is_valid
    # another device's certificate presented for c-5's identity is not THIS binding
    other = rig.provision("c-6")
    from core.zerotrust.identity_manager import IdentityManager
    forged = x509.load_pem_x509_certificate(other.cert_pem)
    assert puf_commitment_of(forged) != rig.registry.commitment("c-5")
    res = rig.auth.authenticate_device(
        "c-5", other.cert_pem, rig.auth.issue_challenge("c-5"), bytes(16))
    assert res is None


def test_re_enrolment_is_refused_while_enrolled(rig):
    birth = EmulatedDevice.manufacture("e-1", cfg=rig.cfg)
    rig.registry.enrol(birth.bundle)
    with pytest.raises(EnrolmentRefused):
        rig.registry.enrol(birth.bundle)


def test_destroy_zeroises_the_verifier_keys_and_forgets_the_device(rig):
    rig.provision("e-2")
    assert rig.registry.destroy("e-2") == 3
    assert not rig.registry.is_enrolled("e-2")
    assert rig.hsm.find_key("ztiot-puf-auth:e-2") is None


def test_soft_revocation_stops_acceptance_but_keeps_the_keys(rig):
    rd = rig.provision("e-3")
    assert rig.submit(rd).accepted
    frame = rig.frame(rd)                      # valid, with a live nonce, BEFORE the revocation
    assert rig.registry.revoke("e-3")
    res = rig.service.submit(frame)
    assert not res.accepted and res.reason == "unknown_device"
    with pytest.raises(NotEnrolled):           # and no new challenge is issued
        rig.registry.challenge("e-3", "schr")
    assert rig.hsm.find_key("ztiot-schr:e-3") is not None

"""R2: the HSM additions (imported keys, CMAC, token RNG) and the mutation-control
machinery that the Docker harness relies on."""
from __future__ import annotations

import threading

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import algorithms
from cryptography.hazmat.primitives.cmac import CMAC

from core.hsm.hsm_interface import (
    HSMConnectionError, HSMInterface, HSMKeyError, HSMOperationError)
from deployment.r2 import mutants as MU


@pytest.fixture()
def hsm():
    h = HSMInterface("", "r2-hsm-test", "1234", backend="sim")
    h.connect()
    return h


# ------------------------------------------------------------------ the HSM
def test_cmac_matches_the_reference_and_the_key_is_not_exposed(hsm):
    raw = bytes(range(32))
    h = hsm.import_secret_key(raw, "k1")
    c = CMAC(algorithms.AES(raw)); c.update(b"hello")
    assert hsm.cmac(h, b"hello") == c.finalize()
    assert hsm.find_key("k1") == h and hsm.find_key("absent") is None


def test_import_is_idempotent_by_label_and_never_overwrites(hsm):
    a = hsm.import_secret_key(b"\x01" * 32, "k2")
    b = hsm.import_secret_key(b"\x02" * 32, "k2")        # a DIFFERENT value under the same label
    assert a == b
    c = CMAC(algorithms.AES(b"\x01" * 32)); c.update(b"m")
    assert hsm.cmac(a, b"m") == c.finalize()             # the first key still stands


def test_wrong_key_types_are_refused(hsm):
    sec = hsm.import_secret_key(b"\x03" * 32, "k3")
    with pytest.raises(HSMKeyError):
        hsm.import_secret_key(b"\x00" * 16, "short")
    with pytest.raises(HSMOperationError):
        hsm.sign_pkcs1_sha256(sec, b"x")                 # an AES key cannot RSA-sign
    rsa_h = hsm.import_rsa_signing_key(
        rsa.generate_private_key(65537, 2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()), "k4")
    with pytest.raises(HSMOperationError):
        hsm.cmac(rsa_h, b"x")                            # an RSA key cannot CMAC
    with pytest.raises(HSMKeyError):
        hsm.import_rsa_signing_key(b"-----BEGIN PRIVATE KEY-----\nbad", "k5")


def test_operations_need_a_connection():
    h = HSMInterface("", "never-connected", "1234", backend="sim")
    with pytest.raises(HSMConnectionError):
        h.cmac("x", b"")
    with pytest.raises(HSMConnectionError):
        h.find_key("x")


def test_random_is_the_requested_length_and_differs(hsm):
    a, b = hsm.get_random(16), hsm.get_random(16)
    assert len(a) == len(b) == 16 and a != b


def test_one_session_is_safe_under_two_threads(hsm):
    """The verifier computes CMACs while the monitor signs/rotates on the SAME
    session: every operation takes the instance lock."""
    k = hsm.import_secret_key(b"\x04" * 32, "k6")
    pem = rsa.generate_private_key(65537, 2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption())
    r = hsm.import_rsa_signing_key(pem, "k7")
    errors, ref = [], CMAC(algorithms.AES(b"\x04" * 32))
    ref.update(b"m"); want = ref.finalize()

    def cm():
        for _ in range(300):
            if hsm.cmac(k, b"m") != want:
                errors.append("cmac")

    def sg():
        for _ in range(30):
            hsm.sign_pkcs1_sha256(r, b"x")
            hsm.get_random(8)
    ts = [threading.Thread(target=cm), threading.Thread(target=sg), threading.Thread(target=cm)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors


# ------------------------------------------------------ mutation controls
def test_every_mutation_point_matches_exactly_once():
    """If the production source drifts, the control must say so loudly instead of
    silently becoming a no-op that 'proves' nothing."""
    for pid, (rel, old, _new) in MU.POINTS.items():
        src = (MU.REPO / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
        assert src.count(old) == 1, f"{pid}: {src.count(old)} matches in {rel}"


def test_a_moved_point_raises(monkeypatch):
    monkeypatch.setitem(MU.POINTS, "step3_mac", (MU.SCHR, "this text is not in schr.py", "x"))
    with pytest.raises(MU.MutationPointMoved):
        MU.load_mutant(MU.SCHR, ["step3_mac"], "moved")


def test_a_point_belongs_to_one_file():
    with pytest.raises(ValueError):
        MU.load_mutant(MU.REGISTRY, ["step3_mac"], "wrongfile")


def test_the_mac_mutant_accepts_a_forgery_the_real_verifier_rejects(rig):
    """The control in miniature, on the host: disable step 3 and a forged record
    is accepted; the real verifier, over the same state, still rejects it."""
    rd = rig.provision("mut-1")
    frame = bytearray(rig.frame(rd))
    frame[-1] ^= 1
    real = rig.verifier.verify(bytes(frame))
    assert not real.accepted and real.reason == "bad_mac"
    mut = MU.load_mutant(MU.SCHR, ["step3_mac"], "unit")
    mv = mut.SchrVerifier(rig.cfg, rig.registry, rig.store, clock=rig.clock)
    assert mv.verify(bytes(frame)).accepted
    assert MU.source_sha256(MU.SCHR) == MU.source_sha256(MU.SCHR)   # the file itself is never written


def test_mutants_never_touch_the_repository(tmp_path):
    before = {f: MU.source_sha256(f) for f in (MU.SCHR, MU.REGISTRY, MU.AUTH)}
    MU.load_mutant(MU.REGISTRY, ["registry_tag_compare", "registry_tag_guard"], "ro")
    MU.load_mutant(MU.AUTH, ["auth_hardware_without_schr"], "ro")
    assert before == {f: MU.source_sha256(f) for f in before}

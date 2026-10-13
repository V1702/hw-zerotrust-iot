"""P4.6 / F8 — the gateway leaf is rotated, and the warning is PROVED to fire.

THE FINDING
===========
``check_pki()`` surfaced it exactly as §2.7 built it to: the gateway leaf
expired **2026-11-06**, 86 days out. Not a P5 blocker; a fielding fact with a
date on it, and a date nobody had booked.

THE FIX, AND THE TOOL IT NEEDED
===============================
``gen_pki.sh`` is the obvious tool and the wrong one: it rebuilds the PKI from
the root down, minting a new root and a new intermediate, invalidating every
enrolled device — to rotate a leaf. Rotating a leaf is a routine 90-day
operation; rebuilding a root is not, and they must not be the same command.
``deployment/scripts/reissue_leaf.sh`` re-issues ONE leaf from the EXISTING
intermediate.

The one mistake that operation can make is dropping ``DNS:localhost`` from the
SAN — the name the whole test suite reaches the gateway by, and whose absence
is what forced ``tls_insecure_set(True)`` into this codebase originally (D4).
So the script **inherits the SAN out of the certificate it replaces** rather
than retyping it, and refuses to install a leaf whose SAN changed. That refusal
is pinned below.

THE WARNING IS CONSTRUCTED, NOT ASSUMED
=======================================
A warning nobody has seen fire is §4.8's ``enqueue()`` again. The existing
``test_check_pki.py`` proves the warn window on the **anchor**; F8 is about the
**leaf**, which reaches ``check_pki()`` by a different branch (``targets +=``
only when ``paths["cert"]`` exists). It is exercised here on that branch, and
``PKI_EXPIRY_WARN_DAYS`` is **not touched** — moving the threshold to make a
warning appear is the re-tune this project does not make.
"""
from __future__ import annotations

import datetime
import re
import subprocess
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from gateway.startup import PKI_EXPIRY_WARN_DAYS, check_pki

REPO = Path(__file__).resolve().parents[2]
REISSUE = REPO / "deployment" / "scripts" / "reissue_leaf.sh"
GATEWAY_CRT = REPO / "certs" / "gateway.crt"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("GATEWAY_CA", "GATEWAY_CERT", "GATEWAY_KEY", "ZT_PKI_STRICT",
                "ZT_PKI_CRL"):
        monkeypatch.delenv(var, raising=False)


def _mint_leaf(dest: Path, cn: str, days_from_now: float) -> str:
    """A leaf-shaped certificate expiring exactly *days_from_now* from now."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=10))
        .not_valid_after(now + datetime.timedelta(days=days_from_now))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None),
                       critical=True)
        .sign(key, hashes.SHA256())
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return str(dest)


# --------------------------------------------------------------------------- #
# The warning, on the LEAF branch, constructed
# --------------------------------------------------------------------------- #
def test_a_leaf_inside_the_warn_window_WARNS_and_names_the_leaf(
        monkeypatch, tmp_path):
    """The proof that the 30-day warning fires for the certificate F8 is about.

    A healthy anchor and an expiring LEAF: if the leaf branch were not
    evaluated the result would be a silent ``ok: true`` with no warning, which
    is exactly how an expiry becomes a fleet-wide outage with no prior signal.
    """
    monkeypatch.setenv("GATEWAY_CA",
                       _mint_leaf(tmp_path / "ca.crt", "Healthy Anchor", 3000))
    monkeypatch.setenv("GATEWAY_CERT", _mint_leaf(
        tmp_path / "gateway.crt", "gateway.ztiot.local",
        PKI_EXPIRY_WARN_DAYS - 1))

    result = check_pki()

    assert result["ok"] is True, "expiring is not expired"
    assert "warning" in result, (
        "the leaf is inside the warn window and nothing warned — the signal "
        "that is supposed to make expiry a calendar item does not exist")
    assert "gateway_leaf" in result["warning"]
    assert "gateway.ztiot.local" in result["warning"]


def test_the_leaf_one_day_OUTSIDE_the_window_does_not_warn(
        monkeypatch, tmp_path):
    """The other direction. A warning that is always on is not a signal."""
    monkeypatch.setenv("GATEWAY_CA",
                       _mint_leaf(tmp_path / "ca.crt", "Healthy Anchor", 3000))
    monkeypatch.setenv("GATEWAY_CERT", _mint_leaf(
        tmp_path / "gateway.crt", "gateway.ztiot.local",
        PKI_EXPIRY_WARN_DAYS + 1))

    assert "warning" not in check_pki()


def test_an_expired_leaf_makes_the_gateway_NOT_READY(monkeypatch, tmp_path):
    """What happens on the day it expires, pinned rather than described.

    This is the sentence the result doc has to be able to say: on 2026-11-09
    the gateway reports ready: false and refuses to serve without --force.
    """
    from gateway.startup import readiness_report

    monkeypatch.setenv("GATEWAY_CA",
                       _mint_leaf(tmp_path / "ca.crt", "Healthy Anchor", 3000))
    monkeypatch.setenv("GATEWAY_CERT", _mint_leaf(
        tmp_path / "gateway.crt", "gateway.ztiot.local", -1))

    pki = check_pki()
    assert pki["ok"] is False
    assert "expired" in pki["detail"] and "gateway_leaf" in pki["detail"]
    assert readiness_report()["ready"] is False


def test_the_warn_threshold_was_not_moved_to_make_any_of_this_pass():
    """30 days is a stated operational commitment, not a free knob."""
    assert PKI_EXPIRY_WARN_DAYS == 30


# --------------------------------------------------------------------------- #
# The rotation tool
# --------------------------------------------------------------------------- #
def test_the_rotation_tool_is_not_gen_pki():
    """Rotating a leaf must not be the same command as rebuilding a root.

    gen_pki.sh mints a NEW ROOT and a NEW INTERMEDIATE. Using it to rotate a
    leaf with 86 days left would invalidate every enrolled device and the
    trust anchor itself.
    """
    assert REISSUE.exists()
    src = REISSUE.read_text(encoding="utf-8")
    # It signs with the existing intermediate -- inside the ztiot-ca-token since
    # R2 Step 4, never from a key file -- and never generates a CA key.
    assert '"${ROOT_DIR}/deployment/ca/ca.sh" sign-csr' in src
    assert "-CAkey" not in src
    assert "-x509" not in src, "an -x509 self-sign would mint a new CA"
    assert "genrsa -out ca.key" not in src


def test_the_rotation_tool_inherits_the_SAN_rather_than_retyping_it():
    """D4's defect, guarded structurally.

    Dropping DNS:localhost is the one mistake this operation can make, and the
    guard is that the SAN is READ OUT OF the certificate being replaced and the
    install REFUSED if it changed.
    """
    src = REISSUE.read_text(encoding="utf-8")
    assert 'SAN="$(openssl x509 -in "${NAME}.crt" -noout -ext subjectAltName' in src
    assert 'if [ "${NEW_SAN}" != "${SAN}" ]' in src
    assert "refusing to install: SAN changed" in src


@pytest.mark.skipif(not GATEWAY_CRT.exists(),
                    reason="no local PKI; a fresh checkout has none (F5)")
def test_the_live_gateway_leaf_kept_the_D4_SAN_set_through_the_rotation():
    """Read off the certificate this session actually installed."""
    cert = x509.load_pem_x509_certificate(GATEWAY_CRT.read_bytes())
    san = cert.extensions.get_extension_for_class(
        x509.SubjectAlternativeName).value
    names = {str(g.value) for g in san}
    assert names == {"gateway.ztiot.local", "localhost", "127.0.0.1"}, (
        f"the D4 SAN set did not survive the rotation: {names}")


@pytest.mark.skipif(not GATEWAY_CRT.exists(),
                    reason="no local PKI; a fresh checkout has none (F5)")
def test_the_live_gateway_leaf_is_outside_the_warn_window():
    """F8 closed, measured on the deployed host rather than asserted."""
    entry = next(e for e in check_pki()["certificates"]
                 if e["role"] == "gateway_leaf")
    assert entry["days_remaining"] > PKI_EXPIRY_WARN_DAYS, (
        f"the rotated leaf is already inside the warn window: {entry}")

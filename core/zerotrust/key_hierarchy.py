"""Per-device key hierarchy and the byte strings that get authenticated (R2).

ONE contract shared by the device (emulator now, silicon in R3) and the
verifier. Everything here is a pure function of its arguments.

Keys
----
A device's PUF reconstructs ONE 32-byte root secret (``hw_sim.sram_puf``: SRAM
start-up bits + a fuzzy extractor; never stored on the device). Three
independent 32-byte keys are derived from it with HKDF-SHA256, one label each,
so a leak of one authenticator says nothing about the others:

    puf_auth  -- proves the device holds its PUF (challenge/response, enrolment)
    schr      -- authenticates Side-Channel Health Records
    session   -- reserved for session binding (derived and enrolled; not yet used)

The verifier's copy of each key is imported into the HSM token as a CMAC-only,
non-extractable object (``HSMInterface.import_secret_key``); the database holds
only the public commitment below.

Commitment
----------
``SHA-256(puf_fingerprint || device_id)`` -- the value written into the issued
X.509 certificate's private extension. The raw fingerprint never leaves the
enrolment channel and is not stored.
"""
from __future__ import annotations

import hashlib

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KDF_SALT = b"ZTIOT-R2-KDF-v1"

LABEL_PUF_AUTH = b"ztiot/puf-auth"
LABEL_SCHR = b"ztiot/schr"
LABEL_SESSION = b"ztiot/session"
LABEL_FINGERPRINT = b"ztiot/puf-fingerprint"
KEY_LABELS = {"puf_auth": LABEL_PUF_AUTH, "schr": LABEL_SCHR, "session": LABEL_SESSION}

#: Domain labels bound into every authenticated message. A tag computed for one
#: purpose can never verify as another.
DOMAIN_PUF_AUTH = b"ZTIOT-PUF-AUTH-v1"
DOMAIN_ENROL = b"ZTIOT-ENROL-v1"
DOMAIN_SCHR = b"ZTIOT-SCHR-v1"
DOMAIN_FEATURE_DIGEST = b"ZTIOT-FDIG-v1"

NONCE_LEN = 16
TAG_LEN = 16
DEVICE_ID_MAX = 32

#: Private OID (IANA experimental arc 1.3.6.1.3) of the certificate extension carrying the
#: commitment. Frozen in docs/schr.md.
PUF_COMMITMENT_OID = "1.3.6.1.3.9100.2.1"


def hkdf(root: bytes, label: bytes, device_id: str) -> bytes:
    if len(root) != 32:
        raise ValueError("root secret must be 32 bytes")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=KDF_SALT,
                info=label + b"/" + device_id.encode("ascii")).derive(root)


def derive_keys(root: bytes, device_id: str) -> dict[str, bytes]:
    """``{"puf_auth", "schr", "session"}`` -> 32-byte keys."""
    return {name: hkdf(root, label, device_id) for name, label in KEY_LABELS.items()}


def fingerprint(root: bytes, device_id: str) -> bytes:
    """The device's PUF fingerprint: one-way from the root secret."""
    return hkdf(root, LABEL_FINGERPRINT, device_id)


def commitment(fp: bytes, device_id: str) -> bytes:
    """``SHA-256(fingerprint || device_id)`` -- what the certificate carries."""
    return hashlib.sha256(fp + device_id.encode("ascii")).digest()


def _id(device_id: str) -> bytes:
    raw = device_id.encode("ascii")
    if not 1 <= len(raw) <= DEVICE_ID_MAX:
        raise ValueError("device_id must be 1..32 ASCII bytes")
    return bytes([len(raw)]) + raw


def puf_proof_message(device_id: str, cert_thumbprint: bytes, nonce: bytes) -> bytes:
    """What the device MACs to prove it holds its PUF to a verifier:
    ``domain || len(id) id || SHA-256(cert DER) || nonce``."""
    if len(cert_thumbprint) != 32 or len(nonce) != NONCE_LEN:
        raise ValueError("thumbprint must be 32 bytes and nonce 16")
    return DOMAIN_PUF_AUTH + _id(device_id) + cert_thumbprint + nonce


def enrolment_proof_message(device_id: str, spki_sha256: bytes, nonce: bytes) -> bytes:
    """The issuance gate: ``domain || len(id) id || SHA-256(public key) || nonce``.
    Binds the proof to the exact key the certificate will certify."""
    if len(spki_sha256) != 32 or len(nonce) != NONCE_LEN:
        raise ValueError("key hash must be 32 bytes and nonce 16")
    return DOMAIN_ENROL + _id(device_id) + spki_sha256 + nonce

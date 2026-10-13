"""The gateway's CA: ONE hierarchy, signing THROUGH the HSM interface (R2 item 0).

Before R2 the gateway could build its own CA at start-up (``IdentityManager()``
with no arguments minted a throwaway root) while ``certs/`` held a different,
real hierarchy (root -> intermediate -> leaves). A device certificate issued by
the gateway therefore chained to nothing the broker trusted, and a CRL it
signed had an issuer the broker's ``crlfile`` did not match -- the "production
REVOKED CA != certs/ issuer" gap.

Now there is one hierarchy and the gateway holds no CA of its own:

    root (certs/ca.crt)  ->  intermediate (certs/intermediate.crt)  ->  leaves

The intermediate is what signs device certificates and the CRL. Its private key
is imported ONCE into the HSM token (sensitive, non-extractable on the native
backend) by an explicit provisioning step (:func:`import_ca_key_once`, run by
``deployment/ca/ca.sh import-once``), and every signature is made through
``HSMInterface.sign_pkcs1_sha256``.
``HsmRsaPrivateKey`` is the adapter that lets ``cryptography``'s certificate and
CRL builders call that signature without ever holding the key.

There is no fallback. Start-up (:func:`load_ca`) NEVER reads a key file (R2
Step 4): until 2026-10-13 it imported ``certs/intermediate.key`` whenever the
token lacked the key, so on the host's ``sim`` backend every start re-read the
key from disk. A token without the key, a missing certificate, a certificate
that is not a CA, one that does not chain to the root, or one that is expired,
raises :class:`CAConfigError`; the gateway refuses to start. It never creates a
CA.
"""
from __future__ import annotations

import datetime
import os
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from core.hsm.hsm_interface import HSMInterface, HSMKeyError

REPO = Path(__file__).resolve().parents[2]

CA_CERT_ENV = "ZT_CA_CERT_PATH"       # the INTERMEDIATE certificate
CA_CHAIN_ENV = "ZT_CA_CHAIN_PATH"     # root (+ intermediate) bundle
CA_LEDGER_ENV = "ZT_CA_LEDGER_PATH"   # the openssl index.txt (the revocation ledger)
CA_HSM_LABEL = "ztiot-intermediate-ca"

DEFAULT_CERT = REPO / "certs" / "intermediate.crt"
DEFAULT_CHAIN = REPO / "certs" / "ca-chain.crt"
DEFAULT_LEDGER = REPO / "certs" / "crl-db" / "index.txt"


class CAConfigError(RuntimeError):
    """The gateway has no usable CA. It does not make one up."""


class HsmRsaPrivateKey(rsa.RSAPrivateKey):
    """An RSA private key that lives in an HSM.

    Only what ``x509.CertificateBuilder.sign`` / ``CertificateRevocationListBuilder
    .sign`` need is implemented: ``sign`` (PKCS#1 v1.5 + SHA-256, the signature
    scheme of every certificate this CA issues), ``public_key`` and ``key_size``.
    Everything that would hand the key out raises -- there is nothing to hand.
    """

    def __init__(self, hsm: HSMInterface, label: str, public_key: rsa.RSAPublicKey):
        self._hsm = hsm
        self._label = label       # resolved on EVERY signature: a handle dies with its session
        self._pub = public_key

    def sign(self, data, padding_, algorithm):
        if not isinstance(padding_, padding.PKCS1v15):
            raise ValueError("the CA key signs RSASSA-PKCS1-v1_5 only")
        if not isinstance(algorithm, hashes.SHA256):
            raise ValueError("the CA key signs with SHA-256 only")
        handle = self._hsm.find_key(self._label)
        if handle is None:
            raise HSMKeyError(f"the HSM no longer holds {self._label!r}: cannot sign")
        return self._hsm.sign_pkcs1_sha256(handle, bytes(data))

    def public_key(self) -> rsa.RSAPublicKey:
        return self._pub

    @property
    def key_size(self) -> int:
        return self._pub.key_size

    def decrypt(self, ciphertext, padding_):
        raise NotImplementedError("the CA key is sign-only and lives in the HSM")

    def private_numbers(self):
        raise NotImplementedError("the CA key does not leave the HSM")

    def private_bytes(self, encoding, format, encryption_algorithm):  # noqa: A002
        raise NotImplementedError("the CA key does not leave the HSM")

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


@dataclass(frozen=True)
class CASigner:
    """Everything IdentityManager needs from the CA, and nothing else."""

    key: HsmRsaPrivateKey
    cert: x509.Certificate            # the intermediate
    chain_pem: bytes                  # root (+ intermediate) as distributed
    root: x509.Certificate


def _read(path: Path, what: str) -> bytes:
    if not path.is_file():
        raise CAConfigError(f"{what} not found at {path}; the gateway does not "
                            f"create a CA -- provision certs/ (gen_pki.sh) first")
    return path.read_bytes()


def _load_ca_cert(cert_path, chain_path):
    cert_p = Path(cert_path or os.environ.get(CA_CERT_ENV) or DEFAULT_CERT)
    chain_p = Path(chain_path or os.environ.get(CA_CHAIN_ENV) or DEFAULT_CHAIN)

    cert = x509.load_pem_x509_certificate(_read(cert_p, "intermediate CA certificate"))
    chain_pem = _read(chain_p, "CA chain (root) bundle")
    certs = x509.load_pem_x509_certificates(chain_pem)
    roots = [c for c in certs if c.issuer == c.subject]
    if len(roots) != 1:
        raise CAConfigError(f"{chain_p} must contain exactly one self-signed root, "
                            f"found {len(roots)}")
    root = roots[0]

    try:
        bc = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound as exc:
        raise CAConfigError(f"{cert_p} has no BasicConstraints") from exc
    if not bc.ca:
        raise CAConfigError(f"{cert_p} is not a CA certificate")
    if cert.issuer == cert.subject:
        raise CAConfigError(f"{cert_p} is self-signed: the gateway signs with the "
                            f"INTERMEDIATE, never the root")
    try:
        cert.verify_directly_issued_by(root)
    except (ValueError, TypeError, InvalidSignature) as exc:
        raise CAConfigError(f"{cert_p} is not issued by the root in {chain_p}: "
                            f"{type(exc).__name__}: {exc}") from exc
    now = datetime.datetime.now(datetime.timezone.utc)
    if not (cert.not_valid_before_utc <= now <= cert.not_valid_after_utc):
        raise CAConfigError(f"{cert_p} is outside its validity window")
    if not isinstance(cert.public_key(), rsa.RSAPublicKey):
        raise CAConfigError(f"{cert_p} is not an RSA CA")

    return cert, cert_p, chain_pem, root


def load_ca(hsm: HSMInterface, cert_path: str | Path | None = None,
            chain_path: str | Path | None = None) -> CASigner:
    """Bind the intermediate CA to the key the HSM token ALREADY holds.

    Reads no key file, ever. Raises :class:`CAConfigError`."""
    cert, cert_p, chain_pem, root = _load_ca_cert(cert_path, chain_path)
    if hsm.find_key(CA_HSM_LABEL) is None:
        raise CAConfigError(
            f"the HSM token holds no key labelled {CA_HSM_LABEL!r}: nothing to "
            f"sign with. Start-up never imports a key file and never creates a "
            f"CA; provision the token once (deployment/ca/ca.sh import-once)")
    key = HsmRsaPrivateKey(hsm, CA_HSM_LABEL, cert.public_key())
    # The token may already hold a key under this label from an earlier run:
    # prove it is THIS certificate's key before anything is signed with it.
    probe = b"ztiot-ca-self-test"
    try:
        cert.public_key().verify(key.sign(probe, padding.PKCS1v15(), hashes.SHA256()),
                                 probe, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature as exc:
        raise CAConfigError(f"the HSM key {CA_HSM_LABEL!r} does not match "
                            f"{cert_p}: refusing to sign with it") from exc
    return CASigner(key, cert, chain_pem, root)


def import_ca_key_once(hsm: HSMInterface, key_pem: bytes,
                       cert_path: str | Path | None = None,
                       chain_path: str | Path | None = None) -> str:
    """The ONE-TIME provisioning step: put the intermediate's key in the token.

    Never called at start-up. Refuses if the token already holds a key under
    the CA label (no silent replacement) or if the key is not the
    certificate's. On native PKCS#11 the object is CKA_TOKEN, CKA_SENSITIVE,
    not CKA_EXTRACTABLE (``HSMInterface.import_rsa_signing_key``)."""
    cert, cert_p, _, _ = _load_ca_cert(cert_path, chain_path)
    if hsm.find_key(CA_HSM_LABEL) is not None:
        raise CAConfigError(f"the token already holds {CA_HSM_LABEL!r}; "
                            f"refusing to import a second copy")
    priv = serialization.load_pem_private_key(key_pem, None)
    if priv.public_key().public_numbers() != cert.public_key().public_numbers():
        raise CAConfigError(f"the key is not the private key of {cert_p}")
    return hsm.import_rsa_signing_key(key_pem, CA_HSM_LABEL)

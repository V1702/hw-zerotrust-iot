"""Mint a throwaway, NON-development PKI for tests (§2.7 P2/P3).

Why this exists
---------------
``ZT_PKI_STRICT=1`` refuses to build a TLS context whose trust anchor is the
ZTIOT development root. That refusal is the feature. But
``test_mtls_handshake_simulation`` performed a real TLS 1.3 loopback handshake
**using the dev PKI** without saying so, so the correct refusal read as a suite
regression, and the flag was recorded across five documents as "inadmissible on
invariant 9".

The flag was never the problem — the test was under-specified. This module
mints a genuine, ephemeral CA whose subject deliberately does **not** match
``DEV_ROOT_MARKERS``, so the same handshake can be proven *under strict mode*.
That is strictly more coverage than the original test, not less.

It also mints a CRL, which is what P3's revocation proof needs: a positive
control requires one leaf that is revoked and one that is not, issued by the
same CA, checked in the same test.

Everything is generated in-process with ``cryptography`` — no ``openssl``
binary, no network, nothing written outside the caller's ``tmp_path``.

Trap, learned the hard way: the strict-mode check matches on SUBJECT NAME, not
on key identity. A "test CA" named ``CN=ZTIOT Root CA`` would be refused and
would look exactly like a code bug. :data:`TEST_ROOT_CN` is chosen to share no
substring with either marker.
"""
from __future__ import annotations

import datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

#: Deliberately shares no substring with DEV_ROOT_MARKERS
#: ("ZTIOT Root CA", "ZTIOT Intermediate CA"). Do not "tidy" this into
#: something containing "ZTIOT ... CA" -- strict mode would refuse it.
TEST_ROOT_CN = "Ephemeral Throwaway Test Root"

#: RSA-2048, not 4096: this is minted per test session and 4096 costs seconds
#: for no added assurance in a throwaway.
_KEY_BITS = 2048


def _key():
    return rsa.generate_private_key(public_exponent=65537, key_size=_KEY_BITS)


def _write_key(path: Path, key) -> None:
    path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()))


def _write_cert(path: Path, cert) -> None:
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def _name(cn: str) -> x509.Name:
    return x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "US"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Throwaway"),
        x509.NameAttribute(NameOID.COMMON_NAME, cn),
    ])


def build_test_pki(dest: Path, revoked: tuple[str, ...] = (),
                   with_intermediate: bool = False) -> dict:
    """Mint a self-contained non-dev PKI into *dest*.

    Returns a dict of string paths::

        ca, gateway_cert, gateway_key,
        device_001_cert, device_001_key,
        device_002_cert, device_002_key,
        crl                      # signed by the root, revoking *revoked*

    *revoked* names leaves ("device_002") whose serials go into the CRL. An
    empty tuple still emits a **valid, empty** CRL — which matters, because
    "revocation is enforced" and "this leaf is revoked" are two different
    claims and a test must be able to separate them.

    ``with_intermediate=True`` (R2 FU4): a two-level hierarchy, root ->
    intermediate, the shape ``ca_signer.load_ca`` requires (it refuses to sign
    with a self-signed CA). The leaves and the CRL are then issued by the
    INTERMEDIATE, and the dict gains ``intermediate``, ``intermediate_key`` and
    ``chain`` (root + intermediate). The default output is unchanged.
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)

    now = datetime.datetime.now(datetime.timezone.utc)
    not_before = now - datetime.timedelta(minutes=5)   # clock-skew slack

    # ---------------------------- root CA ---------------------------------- #
    # Trap: OpenSSL's verifier rejects this chain with "Missing Authority Key
    # Identifier" unless the root carries a SubjectKeyIdentifier and every leaf
    # carries the matching AuthorityKeyIdentifier. The dev PKI gets these for
    # free from `openssl x509 -req`; building certificates by hand does not.
    ca_key = _key()
    ca_ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(_name(TEST_ROOT_CN))
        .issuer_name(_name(TEST_ROOT_CN))
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=False, content_commitment=False,
            key_encipherment=False, data_encipherment=False,
            key_agreement=False, key_cert_sign=True, crl_sign=True,
            encipher_only=False, decipher_only=False), critical=True)
        .add_extension(ca_ski, critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    ca_path = dest / "test-ca.crt"
    _write_cert(ca_path, ca_cert)
    _write_key(dest / "test-ca.key", ca_key)

    signer_key, signer_cert, signer_ski = ca_key, ca_cert, ca_ski
    extra: dict = {}
    if with_intermediate:
        signer_key = _key()
        signer_ski = x509.SubjectKeyIdentifier.from_public_key(signer_key.public_key())
        signer_cert = (
            x509.CertificateBuilder()
            .subject_name(_name(TEST_ROOT_CN + " Intermediate"))
            .issuer_name(ca_cert.subject)
            .public_key(signer_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(not_before)
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=True, content_commitment=False,
                key_encipherment=False, data_encipherment=False,
                key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=False, decipher_only=False), critical=True)
            .add_extension(signer_ski, critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski),
                critical=False)
            .sign(ca_key, hashes.SHA256())
        )
        _write_cert(dest / "test-intermediate.crt", signer_cert)
        _write_key(dest / "test-intermediate.key", signer_key)
        (dest / "test-chain.crt").write_bytes(
            ca_cert.public_bytes(serialization.Encoding.PEM)
            + signer_cert.public_bytes(serialization.Encoding.PEM))
        extra = {"intermediate": str(dest / "test-intermediate.crt"),
                 "intermediate_key": str(dest / "test-intermediate.key"),
                 "chain": str(dest / "test-chain.crt")}

    # ------------------------------ leaves --------------------------------- #
    serials: dict[str, int] = {}

    def issue(name: str, cn: str, eku, sans: list) -> None:
        leaf_key = _key()
        serial = x509.random_serial_number()
        serials[name] = serial
        leaf = (
            x509.CertificateBuilder()
            .subject_name(_name(cn))
            .issuer_name(signer_cert.subject)
            .public_key(leaf_key.public_key())
            .serial_number(serial)
            .not_valid_before(not_before)
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None),
                           critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=True, content_commitment=False,
                key_encipherment=True, data_encipherment=False,
                key_agreement=False, key_cert_sign=False, crl_sign=False,
                encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([eku]), critical=False)
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()),
                critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(signer_ski),
                critical=False)
            .sign(signer_key, hashes.SHA256())
        )
        _write_cert(dest / f"{name}.crt", leaf)
        _write_key(dest / f"{name}.key", leaf_key)

    # The gateway leaf keeps the D4 SAN set verbatim: losing DNS:localhost is
    # what forced tls_insecure_set(True) into the codebase in the first place.
    issue("gateway", "gateway.ztiot.local", ExtendedKeyUsageOID.SERVER_AUTH,
          [x509.DNSName("gateway.ztiot.local"), x509.DNSName("localhost")])
    # CNs match the dev PKI's so the existing assertions carry over unchanged.
    issue("device_001", "ztiot-device-001", ExtendedKeyUsageOID.CLIENT_AUTH,
          [x509.DNSName("ztiot-device-001")])
    issue("device_002", "ztiot-device-002", ExtendedKeyUsageOID.CLIENT_AUTH,
          [x509.DNSName("ztiot-device-002")])

    # ------------------------------- CRL ----------------------------------- #
    crl_builder = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(signer_cert.subject)
        .last_update(not_before)
        .next_update(now + datetime.timedelta(days=1))
        # OpenSSL matches a CRL to its issuer by AKI as well as by name.
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(signer_ski),
            critical=False)
    )
    for name in revoked:
        if name not in serials:
            raise KeyError(f"cannot revoke unknown leaf {name!r}")
        crl_builder = crl_builder.add_revoked_certificate(
            x509.RevokedCertificateBuilder()
            .serial_number(serials[name])
            .revocation_date(not_before)
            .build())
    crl = crl_builder.sign(signer_key, hashes.SHA256())
    crl_path = dest / "test-ca.crl.pem"
    crl_path.write_bytes(crl.public_bytes(serialization.Encoding.PEM))

    return {
        "ca": str(ca_path),
        "gateway_cert": str(dest / "gateway.crt"),
        "gateway_key": str(dest / "gateway.key"),
        "device_001_cert": str(dest / "device_001.crt"),
        "device_001_key": str(dest / "device_001.key"),
        "device_002_cert": str(dest / "device_002.crt"),
        "device_002_key": str(dest / "device_002.key"),
        "crl": str(crl_path),
        "revoked": list(revoked),
        **extra,
    }

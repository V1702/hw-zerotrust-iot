"""A throwaway TWO-LEVEL lab PKI with the same layout as ``certs/`` (R2 item 0).

    root (ca.crt-in-chain)  ->  intermediate  ->  server / device leaves

The lab and the unit tests used to build a one-level CA inside the gateway
(``IdentityManager.create_root_ca``). The gateway no longer creates CAs, so this
is where a lab CA comes from: BUILD-TIME tooling, never imported by ``core/`` or
``gateway/``. The layout is ``certs/``'s (gen_pki.sh), which is the point -- the
gateway code path under test is the production one:

    root.crt                       self-signed root (its key is DISCARDED)
    intermediate.crt / .key        what the gateway binds to the HSM
    ca-chain.crt                   root + intermediate
    crl-db/index.txt, crlnumber    the revocation ledger (openssl format), empty
    crl.pem                        signed by the intermediate, empty, crlNumber 1
"""
from __future__ import annotations

import datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

#: deliberately shares no substring with ``mtls_config.DEV_ROOT_MARKERS``
#: ("ZTIOT Root CA", "ZTIOT Intermediate CA"): the strict-PKI check matches on
#: subject NAME, so a lab CA must not be mistaken for the development root.
ROOT_CN = "Lab Hierarchy Root"
INTERMEDIATE_CN = "Lab Hierarchy Intermediate"


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COUNTRY_NAME, "US"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ZTIOT-LAB"),
                      x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def build_hierarchy(dest: str | Path, key_bits: int = 2048,
                    days_root: int = 3650, days_intermediate: int = 1825) -> dict[str, Path]:
    d = Path(dest)
    d.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    root_key = rsa.generate_private_key(65537, key_bits)
    inter_key = rsa.generate_private_key(65537, key_bits)
    root = (x509.CertificateBuilder().subject_name(_name(ROOT_CN)).issuer_name(_name(ROOT_CN))
            .public_key(root_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=days_root))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=False, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True,
                crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
            .sign(root_key, hashes.SHA256()))
    inter = (x509.CertificateBuilder().subject_name(_name(INTERMEDIATE_CN))
             .issuer_name(root.subject).public_key(inter_key.public_key())
             .serial_number(x509.random_serial_number())
             .not_valid_before(now - datetime.timedelta(minutes=5))
             .not_valid_after(now + datetime.timedelta(days=days_intermediate))
             .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
             .add_extension(x509.KeyUsage(
                 digital_signature=True, content_commitment=False, key_encipherment=False,
                 data_encipherment=False, key_agreement=False, key_cert_sign=True,
                 crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
             .sign(root_key, hashes.SHA256()))
    crl = (x509.CertificateRevocationListBuilder().issuer_name(inter.subject)
           .last_update(now - datetime.timedelta(minutes=1))
           .next_update(now + datetime.timedelta(days=30))
           .add_extension(x509.CRLNumber(1), critical=False)
           .sign(inter_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    paths = {
        "root": d / "root.crt", "intermediate": d / "intermediate.crt",
        "intermediate_key": d / "intermediate.key", "chain": d / "ca-chain.crt",
        "crl": d / "crl.pem", "ledger": d / "crl-db" / "index.txt",
        "crlnumber": d / "crl-db" / "crlnumber",
    }
    paths["root"].write_bytes(root.public_bytes(pem))
    paths["intermediate"].write_bytes(inter.public_bytes(pem))
    paths["intermediate_key"].write_bytes(inter_key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    paths["chain"].write_bytes(root.public_bytes(pem) + inter.public_bytes(pem))
    paths["crl"].write_bytes(crl.public_bytes(pem))
    paths["ledger"].parent.mkdir(exist_ok=True)
    paths["ledger"].write_text("", encoding="ascii")
    (d / "crl-db" / "index.txt.attr").write_text("unique_subject = no\n", encoding="ascii")
    paths["crlnumber"].write_text("02\n", encoding="ascii")
    # root key discarded: nothing in this tree can mint a second intermediate
    return paths

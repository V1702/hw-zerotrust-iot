"""CA operations THROUGH THE TOKEN (R2 Step 4). Run inside the CA container:

    deployment/ca/ca.sh selftest
    deployment/ca/ca.sh sign-csr --csr /certs/x.csr --eku clientAuth --san DNS:x --out /certs/x.crt
    deployment/ca/ca.sh revoke --cert /certs/x.crt [--reason keyCompromise]
    deployment/ca/ca.sh import-once --key /import/intermediate.key     (ONE time, ever)

Every signature is PKCS#11 ``C_Sign`` on the ``ztiot-ca-token`` SoftHSM token
(``ca_signer.load_ca``); nothing here reads a CA key file except ``import-once``,
which refuses if the token already holds the key. No subcommand creates a CA.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.x509.oid import ExtendedKeyUsageOID

from core.zerotrust.revocation_ledger import RevocationLedger, openssl_dn, write_durable

CERTS = Path(os.environ.get("ZT_CERTS_DIR", "/certs"))


def _hsm():
    from core.hsm.hsm_interface import HSMInterface
    hsm = HSMInterface(pkcs11_lib_path=os.environ.get("ZT_HSM_PKCS11_LIB", ""),
                       token_label=os.environ.get("HSM_TOKEN_LABEL", ""),
                       pin=os.environ.get("HSM_PIN", ""))
    hsm.connect()
    return hsm


def _signer(hsm):
    from core.zerotrust.ca_signer import load_ca
    return load_ca(hsm, CERTS / "intermediate.crt", CERTS / "ca-chain.crt")


def _ledger() -> RevocationLedger:
    return RevocationLedger(CERTS / "crl-db" / "index.txt", CERTS / "crl-db" / "crlnumber")


def selftest(_a) -> dict:
    hsm = _hsm()
    s = _signer(hsm)
    return {"ok": True, "hsm_backend": hsm.backend, "token": hsm.token_label,
            "ca_subject": s.cert.subject.rfc4514_string(),
            "ca_key": "HSM token key " + repr(s.key._label),
            "signature_self_test": "verified against intermediate.crt"}


def import_once(a) -> dict:
    from core.zerotrust.ca_signer import import_ca_key_once
    hsm = _hsm()
    handle = import_ca_key_once(hsm, Path(a.key).read_bytes(),
                                CERTS / "intermediate.crt", CERTS / "ca-chain.crt")
    _signer(hsm)                                     # the start-up path finds it
    return {"ok": True, "imported": True, "handle": handle, "hsm_backend": hsm.backend}


_EKU = {"serverAuth": ExtendedKeyUsageOID.SERVER_AUTH,
        "clientAuth": ExtendedKeyUsageOID.CLIENT_AUTH}


def _general_names(san: str) -> list:
    import ipaddress
    out = []
    for item in filter(None, (p.strip() for p in san.split(","))):
        kind, _, val = item.partition(":")
        if kind == "DNS":
            out.append(x509.DNSName(val))
        elif kind == "IP":
            out.append(x509.IPAddress(ipaddress.ip_address(val)))
        else:
            raise ValueError(f"unsupported SAN entry {item!r} (DNS: or IP: only)")
    return out


def sign_csr(a) -> dict:
    csr = x509.load_pem_x509_csr(Path(a.csr).read_bytes())
    if not csr.is_signature_valid:
        raise ValueError("CSR signature does not verify")
    hsm = _hsm()
    s = _signer(hsm)
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    b = (x509.CertificateBuilder().subject_name(csr.subject).issuer_name(s.cert.subject)
         .public_key(csr.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - datetime.timedelta(minutes=1))
         .not_valid_after(now + datetime.timedelta(days=a.days))
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
         .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=True,
                                      content_commitment=False, data_encipherment=False,
                                      key_agreement=False, key_cert_sign=False,
                                      crl_sign=False, encipher_only=False,
                                      decipher_only=False), critical=True)
         .add_extension(x509.ExtendedKeyUsage([_EKU[a.eku]]), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
             s.cert.public_key()), critical=False)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(csr.public_key()),
                        critical=False))
    if a.san:
        b = b.add_extension(x509.SubjectAlternativeName(_general_names(a.san)),
                            critical=False)
    if a.crl_uri:
        b = b.add_extension(x509.CRLDistributionPoints([x509.DistributionPoint(
            [x509.UniformResourceIdentifier(a.crl_uri)], None, None, None)]),
            critical=False)
    cert = b.sign(private_key=s.key, algorithm=hashes.SHA256())
    cert.verify_directly_issued_by(s.cert)
    _ledger().record_issued(cert.serial_number, openssl_dn(cert.subject),
                            cert.not_valid_after_utc)
    write_durable(Path(a.out), cert.public_bytes(serialization.Encoding.PEM))
    return {"ok": True, "out": a.out, "serial": f"{cert.serial_number:X}",
            "subject": cert.subject.rfc4514_string(),
            "not_after": cert.not_valid_after_utc.isoformat(), "signed_by": "HSM token"}


def revoke(a) -> dict:
    cert = x509.load_pem_x509_certificate(Path(a.cert).read_bytes())
    hsm = _hsm()
    s = _signer(hsm)                       # refuse to touch the ledger without the CA
    cert.verify_directly_issued_by(s.cert)
    changed = _ledger().revoke(cert.serial_number, openssl_dn(cert.subject),
                               cert.not_valid_after_utc, a.reason)
    return {"ok": True, "serial": f"{cert.serial_number:X}", "ledger_changed": changed,
            "next": "deployment/ca/ca.sh reissue-crl publishes it"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.zerotrust.ca_cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest").set_defaults(fn=selftest)
    i = sub.add_parser("import-once")
    i.add_argument("--key", required=True)
    i.set_defaults(fn=import_once)
    c = sub.add_parser("sign-csr")
    c.add_argument("--csr", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--eku", choices=sorted(_EKU), required=True)
    c.add_argument("--san", default="")
    c.add_argument("--crl-uri", default="")
    c.add_argument("--days", type=int, default=90)
    c.set_defaults(fn=sign_csr)
    r = sub.add_parser("revoke")
    r.add_argument("--cert", required=True)
    r.add_argument("--reason", default="keyCompromise")
    r.set_defaults(fn=revoke)
    a = ap.parse_args(argv)
    try:
        print(json.dumps(a.fn(a)))
        return 0
    except Exception as exc:                              # noqa: BLE001 -- fail closed, say why
        print(json.dumps({"ok": False, "error_type": type(exc).__name__,
                          "detail": str(exc)[:400]}))
        return 2


if __name__ == "__main__":
    sys.exit(main())

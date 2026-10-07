"""R1/R2 lab PKI: ONE two-level hierarchy for the broker, the gateway and every device.

    python -m deployment.r1.pki_init /pki

Writes (same layout as ``certs/``): root.crt, intermediate.{crt,key},
ca-chain.crt (= ca.crt, the bundle every client and the broker trust),
broker.{key,crt} (SAN DNS:broker), gateway.{key,crt} (SAN DNS:gateway,
IP:10.0.1.1 = the gateway's address on the device side), crl.pem (signed by the
INTERMEDIATE, empty) and crl-db/ (the revocation ledger). The gateway binds the
intermediate to its HSM; it never creates a CA. The intermediate is RSA-4096
(the production size), so CRL-signing latency is not flattered. This is a LAB
hierarchy generated per run, never a production anchor.
"""
from __future__ import annotations

import datetime
import ipaddress
import shutil
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from deployment.lab_pki import build_hierarchy

GATEWAY_DEVICE_SIDE_IP = "10.0.1.1"


def _server_cert(ca_key, ca_cert, cn: str, dns: list[str], ips: list[str]):
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    san = [x509.DNSName(d) for d in dns] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
            .issuer_name(ca_cert.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
                           critical=False)
            .sign(ca_key, hashes.SHA256()))
    return key, cert


def _write(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.write_bytes(data)
    path.chmod(mode)


def main(out: str) -> None:
    d = Path(out)
    d.mkdir(parents=True, exist_ok=True)
    paths = build_hierarchy(d, key_bits=4096)
    for p in paths.values():                     # the broker runs as uid 1883
        if p.is_file():
            p.chmod(0o644)
    inter_key = serialization.load_pem_private_key(paths["intermediate_key"].read_bytes(), None)
    inter = x509.load_pem_x509_certificate(paths["intermediate"].read_bytes())
    for name, dns, ips in (("broker", ["broker"], []),
                           ("gateway", ["gateway"], [GATEWAY_DEVICE_SIDE_IP])):
        key, cert = _server_cert(inter_key, inter, name, dns, ips)
        _write(d / f"{name}.key", key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()), 0o644)   # lab: broker runs as uid 1883
        _write(d / f"{name}.crt", cert.public_bytes(serialization.Encoding.PEM))
    shutil.copy(paths["chain"], d / "ca.crt")      # clients + broker trust the chain
    (d / "crl-db").chmod(0o755)
    print(f"R1/R2 lab PKI (root -> intermediate) written to {d}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/pki")

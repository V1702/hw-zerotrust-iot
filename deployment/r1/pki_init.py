"""R1 lab PKI: one CA for the broker, the gateway and every device.

    python -m deployment.r1.pki_init /pki

Writes ca.{key,crt}, broker.{key,crt} (SAN DNS:broker), gateway.{key,crt}
(SAN DNS:gateway, IP:10.0.1.1 = the gateway's address on the device side) and
crl.pem (signed, empty). The CA is created by ``IdentityManager`` at its
production default size (RSA-4096), so CRL-signing latency is not flattered.
This is a LAB CA generated per run, never a production anchor.
"""
from __future__ import annotations

import datetime
import ipaddress
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from core.zerotrust.identity_manager import IdentityManager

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
    idm = IdentityManager()
    ca = idm.create_root_ca("ZTIoT-R1-LAB-CA")             # RSA-4096 default
    _write(d / "ca.key", ca.key_pem, 0o600)
    _write(d / "ca.crt", ca.cert_pem)
    ca_key = serialization.load_pem_private_key(ca.key_pem, None)
    ca_cert = x509.load_pem_x509_certificate(ca.cert_pem)
    for name, dns, ips in (("broker", ["broker"], []),
                           ("gateway", ["gateway"], [GATEWAY_DEVICE_SIDE_IP])):
        key, cert = _server_cert(ca_key, ca_cert, name, dns, ips)
        _write(d / f"{name}.key", key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()), 0o644)   # lab: broker runs as uid 1883
        _write(d / f"{name}.crt", cert.public_bytes(serialization.Encoding.PEM))
    _write(d / "crl.pem", idm.generate_crl())
    print(f"R1 lab PKI written to {d}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/pki")

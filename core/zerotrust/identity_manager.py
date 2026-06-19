"""X.509 certificate + device identity management."""
from __future__ import annotations
import datetime
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa, ec
from loguru import logger


class IdentityManager:
    def __init__(self, ca_key_pem: bytes | None = None, ca_cert_pem: bytes | None = None):
        if ca_key_pem and ca_cert_pem:
            self._ca_key = serialization.load_pem_private_key(ca_key_pem, None)
            self._ca_cert = x509.load_pem_x509_certificate(ca_cert_pem)
        else:
            self._ca_key, self._ca_cert = self._generate_ca()
        self._device_certs: dict[str, x509.Certificate] = {}

    def _generate_ca(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=4096)
        name = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, "ZeroTrust-IoT-CA"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ZTIOT"),
        ])
        cert = (
            x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime.now(datetime.timezone.utc))
            .not_valid_after(datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )
        logger.info("CA certificate generated")
        return key, cert

    def issue_device_cert(self, device_id: str, validity_days: int = 90) -> tuple[bytes, bytes]:
        """Returns (cert_pem, key_pem)."""
        dev_key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, device_id),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ZTIOT-Device"),
        ])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject).issuer_name(self._ca_cert.subject)
            .public_key(dev_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime.now(datetime.timezone.utc))
            .not_valid_after(datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=validity_days))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(device_id)]), critical=False)
            .sign(self._ca_key, hashes.SHA256())
        )
        self._device_certs[device_id] = cert
        cert_pem = cert.public_bytes(serialization.Encoding.PEM)
        key_pem = dev_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()
        )
        logger.info(f"Issued device cert: {device_id} valid={validity_days}d")
        return cert_pem, key_pem

    def verify_device_cert(self, cert_der: bytes) -> str | None:
        """Returns device_id (CN) if cert is valid, else None."""
        try:
            cert = x509.load_der_x509_certificate(cert_der)
            cert.verify_directly_issued_by(self._ca_cert)
            cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value
            return cn
        except Exception as e:
            logger.warning(f"Cert verify failed: {e}")
            return None

    def get_ca_cert_pem(self) -> bytes:
        return self._ca_cert.public_bytes(serialization.Encoding.PEM)

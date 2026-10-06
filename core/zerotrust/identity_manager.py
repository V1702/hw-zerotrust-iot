"""X.509 Certificate Authority + device identity management (Task 3.1).

Implements a development PKI on top of :mod:`cryptography` (pyca/cryptography):

  * Root CA creation (self-signed, configurable key size)
  * device certificate issuance / renewal / revocation
  * certificate verification (signature + validity window + revocation)
  * certificate chain retrieval, CSR creation (PUF-bound)
  * OCSP stub responder, CRL generation, certificate pinning

All issued certificates and every lifecycle event are persisted with a full
audit trail.  PostgreSQL is used when a DSN is configured/reachable, otherwise
an automatic SQLite fallback keeps the dev box (no Docker) working — mirroring
the pattern established by :class:`core.hsm.key_manager._MetadataStore`.
"""
from __future__ import annotations

import datetime
import hashlib
import os
import threading
from dataclasses import dataclass

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from loguru import logger

_UTC = datetime.timezone.utc


def _now() -> datetime.datetime:
    return datetime.datetime.now(_UTC)


# --------------------------------------------------------------------------- #
# Result / value dataclasses
# --------------------------------------------------------------------------- #
@dataclass
class CACert:
    """Root (or intermediate) CA material returned by :meth:`create_root_ca`."""

    ca_name: str
    cert_pem: bytes
    key_pem: bytes
    public_key_pem: bytes
    serial: int
    not_valid_after: datetime.datetime

    def to_pem(self) -> bytes:
        return self.cert_pem


@dataclass
class X509Cert:
    """An issued device (or CA) certificate."""

    device_id: str
    cert_pem: bytes
    serial: int
    thumbprint: str  # SHA-256 of the DER encoding (hex)
    not_valid_before: datetime.datetime
    not_valid_after: datetime.datetime
    is_ca: bool = False

    def to_pem(self) -> bytes:
        return self.cert_pem


@dataclass
class VerifyResult:
    """Outcome of :meth:`verify_certificate`."""

    is_valid: bool
    reason: str = "ok"
    device_id: str | None = None
    thumbprint: str | None = None

    def __bool__(self) -> bool:
        return self.is_valid

    def __str__(self) -> str:
        return f"VerifyResult(valid={self.is_valid}, reason={self.reason!r}, device={self.device_id})"


@dataclass
class CSR:
    """A PUF-bound certificate signing request."""

    device_id: str
    csr_pem: bytes
    key_pem: bytes
    puf_fingerprint: str


# --------------------------------------------------------------------------- #
# Persistent certificate + audit store (PostgreSQL -> SQLite fallback)
# --------------------------------------------------------------------------- #
class _CertStore:
    """Stores issued certificates and a full audit trail.

    Tables:
      certs(serial PK, device_id, thumbprint, not_after, revoked, reason, pem)
      cert_audit(id PK, ts, device_id, event, detail)
    """

    def __init__(self, dsn: str | None = None, sqlite_path: str = ":memory:"):
        self.backend = "sqlite"
        self._ph = "?"
        self._conn = None
        if dsn:
            try:
                import psycopg2

                self._conn = psycopg2.connect(dsn)
                self._conn.autocommit = True
                self.backend = "postgresql"
                self._ph = "%s"
                logger.info("IdentityManager cert store: PostgreSQL connected")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"PostgreSQL unavailable ({exc}); using SQLite")
        if self._conn is None:
            import sqlite3

            self._conn = sqlite3.connect(sqlite_path, check_same_thread=False)
            self.backend = "sqlite"
            self._ph = "?"
        self._lock = threading.Lock()
        self._init_schema()

    def _init_schema(self) -> None:
        serial_t = "TEXT"  # serials are 160-bit; store as decimal text everywhere
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                f"CREATE TABLE IF NOT EXISTS certs ("
                f"serial {serial_t} PRIMARY KEY, device_id TEXT, thumbprint TEXT, "
                f"not_after REAL, revoked INTEGER DEFAULT 0, reason TEXT, pem TEXT)"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS cert_audit ("
                + ("id SERIAL PRIMARY KEY, " if self.backend == "postgresql"
                   else "id INTEGER PRIMARY KEY AUTOINCREMENT, ")
                + "ts REAL, device_id TEXT, event TEXT, detail TEXT)"
            )
            self._conn.commit()

    def record_cert(self, serial: int, device_id: str, thumbprint: str,
                    not_after: float, pem: bytes) -> None:
        sql = (f"INSERT INTO certs (serial,device_id,thumbprint,not_after,revoked,reason,pem) "
               f"VALUES ({self._ph},{self._ph},{self._ph},{self._ph},0,NULL,{self._ph})")
        if self.backend == "postgresql":
            sql += " ON CONFLICT (serial) DO UPDATE SET device_id=EXCLUDED.device_id"
        else:
            sql = sql.replace("INSERT INTO", "INSERT OR REPLACE INTO")
        with self._lock:
            self._conn.cursor().execute(
                sql, (str(serial), device_id, thumbprint, not_after, pem.decode()))
            self._conn.commit()

    def mark_revoked(self, serial: int, reason: str) -> bool:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                f"UPDATE certs SET revoked=1, reason={self._ph} WHERE serial={self._ph}",
                (reason, str(serial)))
            self._conn.commit()
            return cur.rowcount > 0

    def is_revoked(self, serial: int) -> bool:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                f"SELECT revoked FROM certs WHERE serial={self._ph}", (str(serial),))
            row = cur.fetchone()
        return bool(row and row[0])

    def revoked_serials(self) -> list[int]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT serial FROM certs WHERE revoked=1")
            return [int(r[0]) for r in cur.fetchall()]

    def audit(self, device_id: str, event: str, detail: str = "") -> None:
        import time

        with self._lock:
            self._conn.cursor().execute(
                f"INSERT INTO cert_audit (ts,device_id,event,detail) "
                f"VALUES ({self._ph},{self._ph},{self._ph},{self._ph})",
                (time.time(), device_id, event, detail))
            self._conn.commit()

    def get_audit(self, limit: int = 100) -> list[dict]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                f"SELECT ts,device_id,event,detail FROM cert_audit "
                f"ORDER BY id DESC LIMIT {int(limit)}")
            rows = cur.fetchall()
        return [{"ts": r[0], "device_id": r[1], "event": r[2], "detail": r[3]} for r in rows]

    def close(self) -> None:
        self._conn.close()


# --------------------------------------------------------------------------- #
# IdentityManager
# --------------------------------------------------------------------------- #
class IdentityManager:
    """Certificate Authority and device identity manager."""

    def __init__(self, ca_key_pem: bytes | None = None,
                 ca_cert_pem: bytes | None = None,
                 dsn: str | None = None,
                 sqlite_path: str = ":memory:"):
        self._store = _CertStore(dsn or os.environ.get("ZTIOT_PG_DSN"), sqlite_path)
        # device_id -> (X509Cert, public_key_pem, validity_days)
        self._device_certs: dict[str, tuple[X509Cert, bytes, int]] = {}
        # device_id -> pinned thumbprint
        self._pins: dict[str, str] = {}

        if ca_key_pem and ca_cert_pem:
            self._ca_key = serialization.load_pem_private_key(ca_key_pem, None)
            self._ca_cert = x509.load_pem_x509_certificate(ca_cert_pem)
            self._ca_name = self._ca_cert.subject.get_attributes_for_oid(
                NameOID.COMMON_NAME)[0].value
        else:
            # Auto-generate a default CA so legacy callers (gateway DI / fixtures)
            # that construct IdentityManager() with no args keep working.
            ca = self.create_root_ca("ZeroTrust-IoT-CA")
            self._ca_name = ca.ca_name

    # ----------------------------- CA lifecycle ---------------------------- #
    def create_root_ca(self, ca_name: str, key_size: int = 4096) -> CACert:
        """Create (or replace) the self-signed root CA used to sign devices."""
        key = rsa.generate_private_key(public_exponent=65537, key_size=key_size)
        name = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, ca_name),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ZTIOT"),
        ])
        cert = (
            x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(_now() - datetime.timedelta(minutes=1))
            .not_valid_after(_now() + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True,
                key_encipherment=False, content_commitment=False,
                data_encipherment=False, key_agreement=False,
                encipher_only=False, decipher_only=False), critical=True)
            .sign(key, hashes.SHA256())
        )
        self._ca_key = key
        self._ca_cert = cert
        self._ca_name = ca_name

        key_pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption())
        pub_pem = key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo)
        self._store.audit(ca_name, "ca_created", f"key_size={key_size}")
        logger.info(f"Root CA created: {ca_name} ({key_size}-bit)")
        return CACert(
            ca_name=ca_name,
            cert_pem=cert.public_bytes(serialization.Encoding.PEM),
            key_pem=key_pem,
            public_key_pem=pub_pem,
            serial=cert.serial_number,
            not_valid_after=cert.not_valid_after_utc,
        )

    # ------------------------- device certificates ------------------------- #
    def issue_device_certificate(self, device_id: str, device_public_key: bytes,
                                 validity_days: int = 365) -> X509Cert:
        """Issue an X.509 certificate for ``device_id`` binding ``device_public_key``.

        ``device_public_key`` is a PEM-encoded ``SubjectPublicKeyInfo`` blob
        (e.g. produced by the HSM/PUF key provisioning).
        """
        pub = serialization.load_pem_public_key(device_public_key)
        subject = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, device_id),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ZTIOT-Device"),
        ])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject).issuer_name(self._ca_cert.subject)
            .public_key(pub)
            .serial_number(x509.random_serial_number())
            .not_valid_before(_now() - datetime.timedelta(minutes=1))
            .not_valid_after(_now() + datetime.timedelta(days=validity_days))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(device_id)]),
                           critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),
                           critical=False)
            .sign(self._ca_key, hashes.SHA256())
        )
        x = self._wrap(device_id, cert)
        self._device_certs[device_id] = (x, device_public_key, validity_days)
        self._store.record_cert(cert.serial_number, device_id, x.thumbprint,
                                cert.not_valid_after_utc.timestamp(), x.cert_pem)
        self._store.audit(device_id, "cert_issued",
                          f"serial={cert.serial_number} validity_days={validity_days}")
        logger.info(f"Issued device cert: {device_id} ({validity_days}d)")
        return x

    def renew_certificate(self, device_id: str) -> X509Cert:
        """Re-issue a certificate for an existing device using its stored key."""
        if device_id not in self._device_certs:
            raise KeyError(f"unknown device: {device_id}")
        _, pub_pem, validity = self._device_certs[device_id]
        self._store.audit(device_id, "cert_renew_requested", "")
        return self.issue_device_certificate(device_id, pub_pem, validity)

    def revoke_certificate(self, device_id: str, reason: str) -> bool:
        """Revoke the most recent certificate issued to ``device_id``."""
        entry = self._device_certs.get(device_id)
        if not entry:
            logger.warning(f"revoke: unknown device {device_id}")
            return False
        serial = entry[0].serial
        ok = self._store.mark_revoked(serial, reason)
        self._store.audit(device_id, "cert_revoked", f"serial={serial} reason={reason}")
        logger.warning(f"Certificate revoked: {device_id} reason={reason}")
        return ok

    def verify_certificate(self, cert_pem: bytes) -> VerifyResult:
        """Verify signature chain, validity window and revocation status."""
        try:
            cert = x509.load_pem_x509_certificate(cert_pem)
        except Exception as exc:  # noqa: BLE001
            return VerifyResult(False, f"parse_error: {exc}")

        thumb = self._thumbprint(cert)
        try:
            device_id = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value
        except Exception:  # noqa: BLE001
            device_id = None

        # 1. signature chain
        try:
            cert.verify_directly_issued_by(self._ca_cert)
        except Exception as exc:  # noqa: BLE001
            return VerifyResult(False, f"bad_signature: {exc}", device_id, thumb)

        # 2. validity window
        now = _now()
        if now < cert.not_valid_before_utc:
            return VerifyResult(False, "not_yet_valid", device_id, thumb)
        if now > cert.not_valid_after_utc:
            return VerifyResult(False, "expired", device_id, thumb)

        # 3. revocation
        if self._store.is_revoked(cert.serial_number):
            return VerifyResult(False, "revoked", device_id, thumb)

        return VerifyResult(True, "ok", device_id, thumb)

    def check_revocation_status(self, cert_pem: bytes) -> bool:
        """Return ``True`` if the certificate is revoked."""
        try:
            cert = x509.load_pem_x509_certificate(cert_pem)
        except Exception:  # noqa: BLE001
            return True
        return self._store.is_revoked(cert.serial_number)

    def get_certificate_chain(self, device_id: str) -> list[X509Cert]:
        """Return [device-cert, CA-cert] as the verification chain."""
        chain: list[X509Cert] = []
        entry = self._device_certs.get(device_id)
        if entry:
            chain.append(entry[0])
        chain.append(self._wrap(self._ca_name, self._ca_cert, is_ca=True))
        return chain

    def create_device_csr(self, device_id: str, puf_fingerprint: bytes) -> CSR:
        """Create a PUF-bound CSR (fresh EC P-256 key, PUF id in a SAN URI)."""
        key = ec.generate_private_key(ec.SECP256R1())
        fp_hex = hashlib.sha256(puf_fingerprint).hexdigest()
        csr = (
            x509.CertificateSigningRequestBuilder()
            .subject_name(x509.Name([
                x509.NameAttribute(NameOID.COMMON_NAME, device_id),
                x509.NameAttribute(NameOID.SERIAL_NUMBER, fp_hex),
            ]))
            .add_extension(x509.SubjectAlternativeName([
                x509.DNSName(device_id),
                x509.UniformResourceIdentifier(f"urn:ztiot:puf:{fp_hex}"),
            ]), critical=False)
            .sign(key, hashes.SHA256())
        )
        self._store.audit(device_id, "csr_created", f"puf={fp_hex[:16]}")
        return CSR(
            device_id=device_id,
            csr_pem=csr.public_bytes(serialization.Encoding.PEM),
            key_pem=key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption()),
            puf_fingerprint=fp_hex,
        )

    # ---------------------------- OCSP / CRL ------------------------------- #
    def ocsp_response(self, cert_pem: bytes) -> dict:
        """Stub OCSP responder — returns a minimal status document."""
        revoked = self.check_revocation_status(cert_pem)
        status = "revoked" if revoked else "good"
        return {
            "responseStatus": "successful",
            "certStatus": status,
            "producedAt": _now().isoformat() + "Z",
            "thisUpdate": _now().isoformat() + "Z",
            "nextUpdate": (_now() + datetime.timedelta(hours=1)).isoformat() + "Z",
            "responder": self._ca_name,
        }

    def generate_crl(self, crl_number: int | None = None) -> bytes:
        """Generate a signed CRL listing all revoked serials (PEM).

        Carries a crlNumber (R2): *crl_number* when given (the publisher passes
        one above whatever is already on disk), else this instance's own
        counter. Readiness compares the broker's copy by this number first."""
        if crl_number is None:
            crl_number = self.__dict__.get("_crl_number", 0) + 1
        self._crl_number = max(crl_number, self.__dict__.get("_crl_number", 0))
        builder = (
            x509.CertificateRevocationListBuilder()
            .issuer_name(self._ca_cert.subject)
            .last_update(_now())
            .next_update(_now() + datetime.timedelta(days=1))
            .add_extension(x509.CRLNumber(crl_number), critical=False)
        )
        # R1 fix round: entries are built ONCE per serial and reused (pre-built,
        # incremental): only a newly revoked serial costs a build, and its
        # revocation date stays the date it was first published instead of
        # moving on every re-sign.
        cache = self.__dict__.setdefault("_crl_entries", {})
        for serial in self._store.revoked_serials():
            revoked = cache.get(serial)
            if revoked is None:
                revoked = cache[serial] = (
                    x509.RevokedCertificateBuilder()
                    .serial_number(serial)
                    .revocation_date(_now())
                    .build()
                )
            builder = builder.add_revoked_certificate(revoked)
        crl = builder.sign(private_key=self._ca_key, algorithm=hashes.SHA256())
        return crl.public_bytes(serialization.Encoding.PEM)

    # --------------------------- certificate pinning ----------------------- #
    def pin_certificate(self, device_id: str, cert_pem: bytes) -> str:
        """Pin a certificate's thumbprint for a critical device."""
        cert = x509.load_pem_x509_certificate(cert_pem)
        thumb = self._thumbprint(cert)
        self._pins[device_id] = thumb
        self._store.audit(device_id, "cert_pinned", thumb)
        return thumb

    def verify_pin(self, device_id: str, cert_pem: bytes) -> bool:
        """Return ``True`` iff the presented cert matches the pinned thumbprint."""
        pinned = self._pins.get(device_id)
        if pinned is None:
            return True  # no pin configured -> not enforced
        try:
            cert = x509.load_pem_x509_certificate(cert_pem)
        except Exception:  # noqa: BLE001
            return False
        return self._thumbprint(cert) == pinned

    # ----------------------------- audit access ---------------------------- #
    def get_audit_log(self, limit: int = 100) -> list[dict]:
        return self._store.get_audit(limit)

    def get_ca_cert_pem(self) -> bytes:
        return self._ca_cert.public_bytes(serialization.Encoding.PEM)

    # ----------------- back-compat helpers (legacy callers) ---------------- #
    def issue_device_cert(self, device_id: str, validity_days: int = 90) -> tuple[bytes, bytes]:
        """Legacy: generate an EC key *and* issue a cert. Returns (cert_pem, key_pem)."""
        dev_key = ec.generate_private_key(ec.SECP256R1())
        pub_pem = dev_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo)
        x = self.issue_device_certificate(device_id, pub_pem, validity_days)
        key_pem = dev_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption())
        return x.cert_pem, key_pem

    def verify_device_cert(self, cert_der: bytes) -> str | None:
        """Legacy: verify a DER cert, return CN if valid else None."""
        try:
            cert = x509.load_der_x509_certificate(cert_der)
        except ValueError as exc:      # malformed DER: an invalid cert, said so
            logger.warning(f"verify_device_cert: unparseable DER ({exc})")
            return None
        result = self.verify_certificate(cert.public_bytes(serialization.Encoding.PEM))
        return result.device_id if result.is_valid else None

    # ------------------------------- helpers ------------------------------- #
    @staticmethod
    def _thumbprint(cert: x509.Certificate) -> str:
        return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()

    def _wrap(self, device_id: str, cert: x509.Certificate, is_ca: bool = False) -> X509Cert:
        return X509Cert(
            device_id=device_id,
            cert_pem=cert.public_bytes(serialization.Encoding.PEM),
            serial=cert.serial_number,
            thumbprint=self._thumbprint(cert),
            not_valid_before=cert.not_valid_before_utc,
            not_valid_after=cert.not_valid_after_utc,
            is_ca=is_ca,
        )

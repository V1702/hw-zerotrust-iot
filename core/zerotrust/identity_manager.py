"""X.509 device identity management on the ONE project CA hierarchy (Task 3.1, R2).

R2 (item 0 + PUF binding). This module no longer CREATES a CA. It is handed the
project's INTERMEDIATE (``core.zerotrust.ca_signer.CASigner``: the certificate
plus a key that signs THROUGH the HSM interface) and the single revocation
ledger (``core.zerotrust.revocation_ledger``: the openssl ``index.txt``), and it
refuses to exist without them.

  * device certificate issuance / renewal / revocation
  * certificate verification (signature + validity + revocation + PUF binding)
  * certificate chain retrieval, CSR creation (PUF-bound)
  * OCSP-style status responder, CRL generation, certificate pinning
  * every issued certificate carries the PUF commitment extension; issuance is
    REFUSED without an enrolment proof, and renewal keeps the extension

All issued certificates and every lifecycle event are persisted with a full
audit trail.  PostgreSQL is used when a DSN is configured/reachable, otherwise
an automatic SQLite fallback keeps the dev box (no Docker) working -- the cert
store is only a CACHE and audit trail: the revocation ledger is the authority.
"""
from __future__ import annotations

import datetime
import hashlib
import os
import threading
import time
from dataclasses import dataclass

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID, ObjectIdentifier
from loguru import logger

from core.zerotrust import key_hierarchy as kh
from core.zerotrust.ca_signer import CASigner
from core.zerotrust.puf_registry import (
    EnrolmentProof, EnrolmentRefused, NotEnrolled, PufRegistry)
from core.zerotrust.revocation_ledger import RevocationLedger, openssl_dn

_UTC = datetime.timezone.utc
PUF_OID = ObjectIdentifier(kh.PUF_COMMITMENT_OID)
#: Device certificates live in the namespace the intermediate is name-constrained
#: to (gen_pki.sh: permitted DNS .ztiot.local). The CN stays the bare device id.
DEVICE_DNS_SUFFIX = ".ztiot.local"


def _now() -> datetime.datetime:
    return datetime.datetime.now(_UTC)


# --------------------------------------------------------------------------- #
# Result / value dataclasses
# --------------------------------------------------------------------------- #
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
    puf_fingerprint: str      # the COMMITMENT hex, never the raw fingerprint


def puf_commitment_of(cert: x509.Certificate) -> bytes | None:
    """The 32-byte commitment in a certificate's private extension, or None."""
    try:
        ext = cert.extensions.get_extension_for_oid(PUF_OID)
    except x509.ExtensionNotFound:
        return None
    raw = ext.value.value
    if len(raw) != 34 or raw[:2] != b"\x04\x20":      # DER OCTET STRING, 32 bytes
        return None
    return raw[2:]


# --------------------------------------------------------------------------- #
# Persistent certificate + audit store (PostgreSQL -> SQLite fallback)
# --------------------------------------------------------------------------- #
class _CertStore:
    """Stores issued certificates and a full audit trail.

    Tables:
      certs(serial PK, device_id, thumbprint, not_after, revoked, reason, pem)
      cert_audit(id PK, ts, device_id, event, detail)

    ``revoked`` is DERIVED from the revocation ledger (R2 item 0): written after
    it, re-imported from it at start-up, never consulted for a decision.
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
            self._conn.execute("PRAGMA synchronous=EXTRA")  # see r2_store.py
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
        """Derived mirror of the ledger's R line. UPSERT: a serial this store
        never issued (revoked offline, or before this process started) is
        recorded as revoked too."""
        sql = (f"INSERT INTO certs (serial,device_id,thumbprint,not_after,revoked,reason,pem) "
               f"VALUES ({self._ph},'','',0,1,{self._ph},'') "
               f"ON CONFLICT (serial) DO UPDATE SET revoked=1, reason=EXCLUDED.reason")
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(sql, (str(serial), reason))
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

    def latest_serial(self, device_id: str) -> int | None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(f"SELECT serial FROM certs WHERE device_id={self._ph} "
                        f"ORDER BY not_after DESC", (device_id,))
            rows = cur.fetchall()
        return int(rows[0][0]) if rows else None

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
    """Device identity manager on the project's intermediate CA."""

    def __init__(self, signer: CASigner, ledger: RevocationLedger,
                 puf_registry: PufRegistry, dsn: str | None = None,
                 sqlite_path: str = ":memory:"):
        if signer is None or ledger is None or puf_registry is None:
            raise TypeError("IdentityManager needs a CASigner, a RevocationLedger "
                            "and a PufRegistry; it does not create any of them")
        self._signer = signer
        self._ca_key = signer.key                  # signs through the HSM
        self._ca_cert = signer.cert                # the INTERMEDIATE
        self._ca_name = signer.cert.subject.get_attributes_for_oid(
            NameOID.COMMON_NAME)[0].value
        self._ledger = ledger
        self._puf = puf_registry
        self._store = _CertStore(dsn or os.environ.get("ZTIOT_PG_DSN"), sqlite_path)
        # device_id -> (X509Cert, public_key_pem, validity_days)
        self._device_certs: dict[str, tuple[X509Cert, bytes, int]] = {}
        # device_id -> pinned thumbprint
        self._pins: dict[str, str] = {}
        # R2 item 0: the cert-store flag is DERIVED from the ledger
        for serial in ledger.revoked():
            self._store.mark_revoked(serial, "derived from the revocation ledger")

    # ------------------------------ CA material --------------------------- #
    @property
    def ledger(self) -> RevocationLedger:
        return self._ledger

    @property
    def puf_registry(self) -> PufRegistry:
        return self._puf

    def flush_ledger_async(self, advance_crlnumber_to: int | None = None,
                           also=(), flush_ledger: bool = True) -> None:
        """Start the ledger's fsync beside the caller (after a ``sync=False``
        revocation). The REVOKED path calls this LAST: an fsync in flight blocks other
        metadata operations on the same filesystem (the CRL rename, the crlnumber
        rename) until its journal commit lands, so it must not overlap them.
        ``advance_crlnumber_to`` runs after the fsync, in the same thread."""
        self._pending_flush = self._ledger.flush_async(advance_crlnumber_to, also,
                                                       flush_ledger=flush_ledger)

    def wait_durable(self, timeout: float = 30.0) -> bool:
        """Block until the last ``sync=False`` revocation has reached stable storage."""
        t = self.__dict__.get("_pending_flush")
        if t is None:
            return True
        t.join(timeout)
        return not t.is_alive() and t.error is None

    def get_ca_cert_pem(self) -> bytes:
        return self._ca_cert.public_bytes(serialization.Encoding.PEM)

    def get_chain_pem(self) -> bytes:
        """root + intermediate, as distributed to relying parties."""
        return self._signer.chain_pem

    # ------------------------- device certificates ------------------------- #
    def issue_device_certificate(self, device_id: str, device_public_key: bytes,
                                 enrolment_proof: EnrolmentProof,
                                 validity_days: int = 365) -> X509Cert:
        """Issue an X.509 certificate for ``device_id`` binding ``device_public_key``.

        REFUSED (``EnrolmentRefused``) unless ``enrolment_proof`` is the device's
        CMAC, under its enrolled PUF key, over THIS public key and a nonce the
        verifier issued to it for purpose ``enrol``. The certificate carries the
        PUF commitment extension.
        """
        pub = serialization.load_pem_public_key(device_public_key)
        spki = pub.public_bytes(serialization.Encoding.DER,
                                serialization.PublicFormat.SubjectPublicKeyInfo)
        if enrolment_proof is None or not self._puf.verify_enrolment_proof(
                device_id, hashlib.sha256(spki).digest(),
                enrolment_proof.nonce, enrolment_proof.tag):
            self._store.audit(device_id, "cert_refused", "enrolment proof failed")
            raise EnrolmentRefused(
                f"no valid enrolment proof for {device_id}: certificate refused")
        return self._issue(device_id, device_public_key, validity_days)

    def _issue(self, device_id: str, device_public_key: bytes, validity_days: int) -> X509Cert:
        try:
            commitment = self._puf.commitment(device_id)
        except NotEnrolled as exc:
            raise EnrolmentRefused(f"{device_id} has no PUF enrolment") from exc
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
            .add_extension(x509.SubjectAlternativeName(
                [x509.DNSName(device_id + DEVICE_DNS_SUFFIX)]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),
                           critical=False)
            .add_extension(x509.UnrecognizedExtension(PUF_OID, b"\x04\x20" + commitment),
                           critical=False)
            .sign(self._ca_key, hashes.SHA256())          # through the HSM
        )
        x = self._wrap(device_id, cert)
        self._device_certs[device_id] = (x, device_public_key, validity_days)
        self._store.record_cert(cert.serial_number, device_id, x.thumbprint,
                                cert.not_valid_after_utc.timestamp(), x.cert_pem)
        self._ledger.record_issued(cert.serial_number, openssl_dn(subject),
                                   cert.not_valid_after_utc)
        self._store.audit(device_id, "cert_issued",
                          f"serial={cert.serial_number} validity_days={validity_days}")
        logger.info(f"Issued device cert: {device_id} ({validity_days}d)")
        return x

    def renew_certificate(self, device_id: str) -> X509Cert:
        """Re-issue a certificate for an existing device using its stored key.
        The PUF commitment extension is carried over (it comes from the
        enrolment, which renewal does not touch)."""
        if device_id not in self._device_certs:
            raise KeyError(f"unknown device: {device_id}")
        _, pub_pem, validity = self._device_certs[device_id]
        self._store.audit(device_id, "cert_renew_requested", "")
        return self._issue(device_id, pub_pem, validity)

    def revoke_certificate(self, device_id: str, reason: str, sync: bool = True) -> bool:
        """Revoke the most recent certificate issued to ``device_id``.

        The LEDGER write is the revocation (authoritative); the cert-store flag
        follows it. ``sync=False`` is for the latency-budgeted REVOKED path: the
        ledger is renamed into place at once (visible to the CRL that is signed
        next) and the caller owes a :meth:`flush_ledger_async` once the
        latency-critical steps are done; :meth:`wait_durable` joins it."""
        entry = self._device_certs.get(device_id)
        if not entry:
            logger.warning(f"revoke: unknown device {device_id}")
            return False
        cert = x509.load_pem_x509_certificate(entry[0].cert_pem)
        serial = entry[0].serial
        self._ledger.revoke(serial, openssl_dn(cert.subject),
                            cert.not_valid_after_utc, reason, sync=sync)
        ok = self._store.mark_revoked(serial, reason)
        self._store.audit(device_id, "cert_revoked", f"serial={serial} reason={reason}")
        logger.warning(f"Certificate revoked: {device_id} reason={reason}")
        return ok

    def verify_certificate(self, cert_pem: bytes) -> VerifyResult:
        """Verify signature chain, validity window, revocation and PUF binding."""
        try:
            cert = x509.load_pem_x509_certificate(cert_pem)
        except ValueError as exc:
            return VerifyResult(False, f"parse_error: {exc}")

        thumb = self._thumbprint(cert)
        cns = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        device_id = cns[0].value if cns else None

        # 1. signature chain (issued by THE intermediate)
        try:
            cert.verify_directly_issued_by(self._ca_cert)
        except (ValueError, TypeError, InvalidSignature) as exc:
            return VerifyResult(False, f"bad_signature: {exc}", device_id, thumb)

        # 2. validity window
        now = _now()
        if now < cert.not_valid_before_utc:
            return VerifyResult(False, "not_yet_valid", device_id, thumb)
        if now > cert.not_valid_after_utc:
            return VerifyResult(False, "expired", device_id, thumb)

        # 3. revocation: the LEDGER decides
        if self._ledger.is_revoked(cert.serial_number):
            return VerifyResult(False, "revoked", device_id, thumb)

        # 4. PUF binding: the commitment in the certificate must be the one the
        #    device was enrolled with
        carried = puf_commitment_of(cert)
        if carried is None:
            return VerifyResult(False, "puf_binding_missing", device_id, thumb)
        try:
            enrolled = self._puf.commitment(device_id) if device_id else None
        except NotEnrolled:
            enrolled = None
        if enrolled is None or carried != enrolled:
            return VerifyResult(False, "puf_binding_mismatch", device_id, thumb)

        return VerifyResult(True, "ok", device_id, thumb)

    def check_revocation_status(self, cert_pem: bytes) -> bool:
        """Return ``True`` if the certificate is revoked."""
        try:
            cert = x509.load_pem_x509_certificate(cert_pem)
        except ValueError:
            return True                         # unparseable: treat as revoked (fail closed)
        return self._ledger.is_revoked(cert.serial_number)

    def get_certificate_chain(self, device_id: str) -> list[X509Cert]:
        """Return [device-cert, intermediate-cert] as the verification chain."""
        chain: list[X509Cert] = []
        entry = self._device_certs.get(device_id)
        if entry:
            chain.append(entry[0])
        chain.append(self._wrap(self._ca_name, self._ca_cert, is_ca=True))
        return chain

    def create_device_csr(self, device_id: str, puf_fingerprint: bytes) -> CSR:
        """Create a PUF-bound CSR (fresh EC P-256 key). The PUF identity in the
        request is the COMMITMENT ``SHA-256(fingerprint || device_id)``, never
        the fingerprint."""
        key = ec.generate_private_key(ec.SECP256R1())
        fp_hex = kh.commitment(puf_fingerprint, device_id).hex()
        csr = (
            x509.CertificateSigningRequestBuilder()
            .subject_name(x509.Name([
                x509.NameAttribute(NameOID.COMMON_NAME, device_id),
                x509.NameAttribute(NameOID.SERIAL_NUMBER, fp_hex),
            ]))
            .add_extension(x509.SubjectAlternativeName([
                x509.DNSName(device_id + DEVICE_DNS_SUFFIX),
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
        """Minimal OCSP-style responder: returns a status document."""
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

    def generate_crl(self, crl_number: int | None = None, stamps: dict | None = None) -> bytes:
        """Generate a signed CRL listing every serial in the LEDGER (PEM).

        Signed by the intermediate through the HSM. Carries a crlNumber:
        *crl_number* when given (the publisher passes one above whatever is
        already on disk), else this instance's own counter."""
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
        # entries are built ONCE per serial and reused: a serial's revocation
        # date is the one in the ledger, stable across re-signs.
        cache = self.__dict__.setdefault("_crl_entries", {})
        for serial in sorted(self._ledger.revoked()):
            revoked = cache.get(serial)
            if revoked is None:
                revoked = cache[serial] = (
                    x509.RevokedCertificateBuilder()
                    .serial_number(serial)
                    .revocation_date(self._ledger.revocation_time(serial))
                    .build()
                )
            builder = builder.add_revoked_certificate(revoked)
        if stamps is not None:
            stamps["crl_built"] = time.perf_counter_ns()
        crl = builder.sign(private_key=self._ca_key, algorithm=hashes.SHA256())
        if stamps is not None:              # the HSM (PKCS#11) signature
            stamps["crl_signed"] = time.perf_counter_ns()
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
        except ValueError:
            return False
        return self._thumbprint(cert) == pinned

    # ----------------------------- audit access ---------------------------- #
    def get_audit_log(self, limit: int = 100) -> list[dict]:
        return self._store.get_audit(limit)

    def verify_device_cert(self, cert_der: bytes) -> str | None:
        """Verify a DER cert, return CN if valid else None."""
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

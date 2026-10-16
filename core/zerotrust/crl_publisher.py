"""Publish the CA's CRL to the broker and make the broker reload it (R1, R2).

``IdentityManager.revoke_certificate`` marks a serial revoked in the cert store
and ``generate_crl`` signs a CRL — but until R1 nothing wrote that CRL anywhere
a TLS endpoint reads, so a revoked certificate still completed an mTLS
handshake. This class closes that: write atomically to the authoritative path,
check the serial is really in what was written, stage it into the broker's
``crlfile`` copy, then SIGHUP the broker so it re-reads its TLS material.

R2: staging and reload are :mod:`core.zerotrust.crl_stage`, the SAME code
``reissue_crl.sh`` runs. In R1 the broker read the authoritative file directly
(no ``broker_copy``); the DEFAULT broker reads ``config/mosquitto/certs/crl.pem``.

Every step raises on failure; nothing here is best-effort.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from cryptography import x509
from loguru import logger

from core.zerotrust import crl_stage
from core.zerotrust.crl_stage import find_pids  # noqa: F401  (re-exported)
from core.zerotrust.revocation_ledger import fsync_path, write_durable


class CRLPublishError(RuntimeError):
    pass


class CRLPublisher:
    def __init__(self, identity_manager, crl_path: str | Path,
                 broker_process: str = "mosquitto",
                 broker_copy: str | Path | None = None,
                 reload: str | None = None):
        self._identity = identity_manager
        self.crl_path = Path(crl_path)
        self.broker_process = broker_process
        self.broker_copy = Path(broker_copy) if broker_copy else None
        self.reload = reload or f"proc:{broker_process}"
        # one publish at a time: two interleaved ones can let the older list land last
        self._lock = threading.Lock()

    def _previous(self) -> tuple[int, list[bytes]]:
        """crlNumber and PEMs of the CRLs already out: the published one AND the
        broker's copy (after a power loss either can be the newer). A new CRL must
        number above both and drop none of their revocations (fail open otherwise,
        :func:`crl_stage.monotone`), and the published one must be our CA's. A broker
        copy that is not ours is not evidence and is replaced."""
        ca = x509.load_pem_x509_certificate(self._identity.get_ca_cert_pem())
        number, pems = 0, []
        for path in (self.crl_path, self.broker_copy):
            if path is None or not Path(path).exists():
                continue
            pem = Path(path).read_bytes()
            prev = x509.load_pem_x509_crl(pem)
            # name AND signature: two CAs can carry the same DN (a lab rebuilt, a
            # second hierarchy); only the CA's own key proves the list is its own
            if prev.issuer != ca.subject or not prev.is_signature_valid(ca.public_key()):
                if Path(path) == self.crl_path:
                    raise CRLPublishError(
                        f"{self.crl_path} is issued by {prev.issuer.rfc4514_string()}, the "
                        f"gateway CA is {ca.subject.rfc4514_string()}: publishing would "
                        f"replace another CA's revocation list")
                continue
            number = max(number, crl_stage.crl_number(pem) or 0)
            pems.append(pem)
        return number, pems

    def publish(self, must_contain: int | None = None,
                defer_crlnumber: bool = False, stamps: dict | None = None) -> dict:
        with self._lock:
            return self._publish(must_contain, defer_crlnumber, stamps)

    def _publish(self, must_contain, defer_crlnumber, stamps) -> dict:
        """Re-sign, write, verify, stage. Returns the published serial list.

        ``defer_crlnumber=True`` leaves the ledger's ``crlnumber`` file for the caller
        (``out["ledger_crlnumber"]``): it is two more metadata operations on the PKI
        volume, and the latency-budgeted REVOKED path moves them off the critical path
        (``IdentityManager.flush_ledger_async(advance_crlnumber_to=...)``)."""
        number, previous = self._previous()
        pem = self._identity.generate_crl(crl_number=number + 1, stamps=stamps)
        for old in previous:                 # checked BEFORE anything is replaced
            mono = crl_stage.monotone(old, pem, self._identity.ledger.path)
            if not mono["ok"]:
                raise CRLPublishError(f"new CRL dropped revoked serials {mono['dropped']}")
        # durable BEFORE it is staged to the broker (R2 FU1): fsync, rename, dir fsync
        write_durable(self.crl_path, pem)
        # Read-back: the file the broker will load must be byte-identical to
        # what was signed, and must contain the serial. Parsed once, from disk.
        on_disk = self.crl_path.read_bytes()
        if on_disk != pem:
            raise CRLPublishError("CRL on disk differs from the one signed")
        crl = x509.load_pem_x509_crl(on_disk)
        if must_contain is not None and crl.get_revoked_certificate_by_serial_number(
                must_contain) is None:
            raise CRLPublishError(
                f"serial {must_contain} missing from the published CRL")
        serials = sorted(r.serial_number for r in crl)
        if stamps is not None:
            stamps["crl_written"] = time.perf_counter_ns()
        out = {"path": str(self.crl_path), "revoked_serials": serials,
               "crl_number": number + 1}
        # R2 item 0: the openssl side (reissue_crl.sh) numbers from the ledger's
        # crlnumber file; keep it ABOVE what was just published so a scheduled
        # re-issue can never number backwards.
        if defer_crlnumber:
            out["ledger_crlnumber"] = number + 1
        else:
            self._identity.ledger.advance_crlnumber(number + 1)
        if self.broker_copy is not None and self.broker_copy != self.crl_path:
            try:
                out["staged"] = crl_stage.stage(self.crl_path, self.broker_copy)
            except (crl_stage.CRLStageError, OSError) as exc:
                raise CRLPublishError(f"staging to {self.broker_copy} failed: {exc}") from exc
        if stamps is not None:
            stamps["crl_staged"] = time.perf_counter_ns()
        logger.warning(f"CRL published: {self.crl_path} ({len(serials)} revoked)"
                       + (f", staged to {self.broker_copy}" if "staged" in out else ""))
        return out

    def flush(self) -> None:
        """fsync the published CRL and the broker's copy (and their directories).
        Since R2 FU1 ``publish`` is already durable when it returns; this stays for
        callers that copied a CRL into place by other means."""
        fsync_path(self.crl_path)
        if self.broker_copy is not None and self.broker_copy != self.crl_path:
            fsync_path(self.broker_copy)

    def _broker_pids(self) -> list[int]:
        """Cached PIDs, re-validated against /proc/<pid>/comm on every call
        (one read each); a full /proc scan only when the cache is stale."""
        cached = getattr(self, "_pids", None)
        if cached:
            try:
                if all(Path(f"/proc/{p}/comm").read_text().strip() == self.broker_process
                       for p in cached):
                    return cached
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                pass
        self._pids = crl_stage.find_pids(self.broker_process)
        return self._pids

    def reload_broker(self) -> list[int]:
        pids = self._broker_pids() if self.reload.startswith("proc:") else None
        try:
            res = crl_stage.reload_broker(self.reload, pids=pids)
        except crl_stage.CRLStageError as exc:
            raise CRLPublishError(str(exc)) from exc
        logger.warning(f"broker reload (SIGHUP): {res}")
        return res.get("pids", [])

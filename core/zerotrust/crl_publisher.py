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

import os
from pathlib import Path

from cryptography import x509
from loguru import logger

from core.zerotrust import crl_stage
from core.zerotrust.crl_stage import find_pids  # noqa: F401  (re-exported)
from core.zerotrust.revocation_ledger import fsync_path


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

    def _previous(self) -> tuple[int, set[int]]:
        """crlNumber and serials of the CRL already published. A new CRL must
        number above it and drop none of its revocations (fail open otherwise),
        and it must come from the same issuer."""
        if not self.crl_path.exists():
            return 0, set()
        prev = x509.load_pem_x509_crl(self.crl_path.read_bytes())
        ca = x509.load_pem_x509_certificate(self._identity.get_ca_cert_pem())
        # name AND signature: two CAs can carry the same DN (a lab rebuilt, a
        # second hierarchy); only the CA's own key proves the list is its own
        if prev.issuer != ca.subject or not prev.is_signature_valid(ca.public_key()):
            raise CRLPublishError(
                f"{self.crl_path} is issued by {prev.issuer.rfc4514_string()}, the "
                f"gateway CA is {ca.subject.rfc4514_string()}: publishing would "
                f"replace another CA's revocation list")
        return (crl_stage.crl_number(self.crl_path.read_bytes()) or 0,
                {r.serial_number for r in prev})

    def publish(self, must_contain: int | None = None,
                defer_crlnumber: bool = False) -> dict:
        """Re-sign, write, verify, stage. Returns the published serial list.

        ``defer_crlnumber=True`` leaves the ledger's ``crlnumber`` file for the caller
        (``out["ledger_crlnumber"]``): it is two more metadata operations on the PKI
        volume, and the latency-budgeted REVOKED path moves them off the critical path
        (``IdentityManager.flush_ledger_async(advance_crlnumber_to=...)``)."""
        number, prev_serials = self._previous()
        pem = self._identity.generate_crl(crl_number=number + 1)
        tmp = self.crl_path.with_suffix(".tmp")
        tmp.write_bytes(pem)
        os.replace(tmp, self.crl_path)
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
        dropped = prev_serials - set(serials)
        if dropped:
            raise CRLPublishError(f"new CRL dropped revoked serials {sorted(dropped)}")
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
        logger.warning(f"CRL published: {self.crl_path} ({len(serials)} revoked)"
                       + (f", staged to {self.broker_copy}" if "staged" in out else ""))
        return out

    def flush(self) -> None:
        """fsync the published CRL and the broker's copy (and their directories).
        ``publish`` renames both into place WITHOUT an fsync (a flush in flight stalls
        the next rename, which sits inside the REVOKED latency budget); the REVOKED
        path calls this from its background flush, after the last critical step."""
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

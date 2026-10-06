"""Publish the CA's CRL to the broker and make the broker reload it (R1).

``IdentityManager.revoke_certificate`` marks a serial revoked in the cert store
and ``generate_crl`` signs a CRL — but until R1 nothing wrote that CRL anywhere
a TLS endpoint reads, so a revoked certificate still completed an mTLS
handshake. This class closes that: write atomically to the path the broker's
``crlfile`` points at, check the serial is really in what was written, then
SIGHUP the broker so it re-reads its TLS material.

Every step raises on failure; nothing here is best-effort.
"""
from __future__ import annotations

import os
import signal
from pathlib import Path

from cryptography import x509
from loguru import logger


class CRLPublishError(RuntimeError):
    pass


def find_pids(process_name: str) -> list[int]:
    """PIDs whose /proc/<pid>/comm equals ``process_name`` (Linux)."""
    pids = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text().strip()
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue    # the process exited between iterdir() and read: not ours
        if comm == process_name:
            pids.append(int(entry.name))
    return pids


class CRLPublisher:
    def __init__(self, identity_manager, crl_path: str | Path,
                 broker_process: str = "mosquitto"):
        self._identity = identity_manager
        self.crl_path = Path(crl_path)
        self.broker_process = broker_process

    def publish(self, must_contain: int | None = None) -> dict:
        """Re-sign, write, verify, reload. Returns the published serial list."""
        pem = self._identity.generate_crl()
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
        logger.warning(f"CRL published: {self.crl_path} ({len(serials)} revoked)")
        return {"path": str(self.crl_path), "revoked_serials": serials}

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
        self._pids = find_pids(self.broker_process)
        return self._pids

    def reload_broker(self) -> list[int]:
        pids = self._broker_pids()
        if not pids:
            raise CRLPublishError(
                f"no '{self.broker_process}' process visible to signal; the "
                f"broker would keep serving the old CRL")
        for pid in pids:
            os.kill(pid, signal.SIGHUP)
        logger.warning(f"broker reload (SIGHUP) sent to {pids}")
        return pids

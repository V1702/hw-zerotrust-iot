"""The ONE revocation ledger: the openssl CA database (``crl-db/index.txt``).

R2 item 0. Before this module there were two ledgers that never met:

* ``certs/crl-db/index.txt`` -- what ``reissue_crl.sh`` signs the scheduled CRL
  from (its own header calls it "the revocation LEDGER"); and
* the gateway's ``certs`` table (``revoked`` column), what
  ``IdentityManager.generate_crl`` signed the production REVOKED CRL from.

A cert revoked by the gateway was absent from the next scheduled CRL, and one
revoked in ``index.txt`` was invisible to the gateway. A CRL that silently drops
a revocation fails OPEN, which is the worse failure.

AUTHORITY: this file. It is the one the offline tooling (``openssl ca -gencrl``)
already treats as the truth, it survives the gateway (the cert store is
``sqlite :memory:`` unless a DSN is set), and an operator can read it. The
gateway's cert-store ``revoked`` flag is DERIVED from it: written after the
ledger, re-imported from it at start-up, never read for a decision.

Format (openssl ``index.txt``, one line per certificate, tab separated)::

    V  <expiry YYMMDDHHMMSSZ>                    <SERIAL-HEX>  unknown  <subject DN>
    R  <expiry YYMMDDHHMMSSZ>  <revdate>[,<reason>]  <SERIAL-HEX>  unknown  <subject DN>

Writes are atomic and durable (temp file + fsync + ``os.replace`` + directory
fsync: :func:`write_durable`) and serialised across
processes by an OS advisory lock (released by the kernel if the holder is killed); a lock that cannot be taken in 10 s
raises -- it is never stolen.
"""
from __future__ import annotations

import contextlib
import datetime
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography.x509.oid import NameOID
from loguru import logger

#: The revocation reasons openssl's ``index.txt`` understands. Free-text reasons
#: (the trust machine's "repeated quarantine (...)") live in the audit log.
OPENSSL_REASONS = frozenset({
    "unspecified", "keyCompromise", "CACompromise", "affiliationChanged",
    "superseded", "cessationOfOperation", "certificateHold"})

_TS = "%y%m%d%H%M%SZ"
_SHORT = {NameOID.COUNTRY_NAME: "C", NameOID.ORGANIZATION_NAME: "O",
          NameOID.ORGANIZATIONAL_UNIT_NAME: "OU", NameOID.COMMON_NAME: "CN",
          NameOID.SERIAL_NUMBER: "serialNumber"}


class LedgerError(RuntimeError):
    pass


if os.name == "posix":
    import fcntl

    def _os_lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _os_unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
else:
    import msvcrt

    def _os_lock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _os_unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


class FlushThread(threading.Thread):
    """An fsync running beside the caller. ``error`` is set (not swallowed) if the
    flush failed, so :meth:`IdentityManager.wait_durable` can say so."""

    def __init__(self, fn):
        super().__init__(name="ledger-fsync")
        self._fn = fn
        self.error: OSError | None = None

    def run(self) -> None:
        try:
            self._fn()
        except OSError as exc:
            self.error = exc
            logger.error(f"revocation ledger fsync FAILED: {exc}")


@dataclass(frozen=True)
class LedgerEntry:
    status: str                  # "V" | "R"
    expiry: str
    revoked_at: str              # "" for V; "<revdate>[,<reason>]" for R
    serial: int
    subject: str

    def line(self) -> str:
        hexserial = f"{self.serial:X}"
        if len(hexserial) % 2:
            hexserial = "0" + hexserial        # openssl writes an even number of digits
        return "\t".join((self.status, self.expiry, self.revoked_at,
                          hexserial, "unknown", self.subject))


def openssl_dn(name) -> str:
    """``/C=US/O=ZTIOT/CN=x`` -- the subject form ``index.txt`` carries."""
    return "".join(f"/{_SHORT.get(a.oid, a.oid.dotted_string)}={a.value}"
                   for a in name)


def fsync_dir(path: str | Path) -> None:
    """fsync a DIRECTORY (posix): what makes a rename into it durable. A file's own
    fsync does not -- after a power loss the old name can come back."""
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def fsync_path(path: str | Path) -> None:
    """fsync a file and, where the platform allows, its directory (so the rename
    that put it there is durable too)."""
    p = Path(path)
    with open(p, "r+b") as fh:
        os.fsync(fh.fileno())
    fsync_dir(p.parent)


def write_durable(path: str | Path, data: bytes, mode: int | None = None) -> None:
    """temp file in the same directory -> write -> fsync -> rename -> fsync the
    directory. When this returns, *path* holds *data* across a power loss (R2 FU1:
    the emulated power-loss campaign showed a rename without the directory fsync
    comes back as the OLD file)."""
    p = Path(path)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, p)
    fsync_dir(p.parent)


def device_of(entry: "LedgerEntry") -> str | None:
    """The device id (the subject CN) a ledger line was issued to, or None."""
    for part in entry.subject.split("/"):
        if part.startswith("CN="):
            return part[3:] or None
    return None


def _fmt(ts: datetime.datetime) -> str:
    return ts.astimezone(datetime.timezone.utc).strftime(_TS)


def _parse(line: str) -> LedgerEntry:
    f = line.rstrip("\n").split("\t")
    if len(f) != 6 or f[0] not in ("V", "R", "E"):
        raise LedgerError(f"malformed ledger line: {line!r}")
    return LedgerEntry(f[0], f[1], f[2], int(f[3], 16), f[5])


class RevocationLedger:
    """Reads and appends the openssl database. Thread- and process-safe."""

    LOCK_TIMEOUT_S = 10.0

    def __init__(self, index_path: str | Path, crlnumber_path: str | Path | None = None):
        self.path = Path(index_path)
        self.crlnumber_path = (Path(crlnumber_path) if crlnumber_path
                               else self.path.with_name("crlnumber"))
        if not self.path.is_file():
            raise LedgerError(f"revocation ledger {self.path} does not exist; "
                              f"run gen_pki.sh (it creates crl-db/)")
        self._tlock = threading.Lock()
        self._cache: tuple[tuple[int, int], dict[int, LedgerEntry]] | None = None

    # ------------------------------------------------------------- reading
    def _read(self) -> list[LedgerEntry]:
        text = self.path.read_text(encoding="ascii")
        return [_parse(ln) for ln in text.splitlines() if ln.strip()]

    def entries(self) -> list[LedgerEntry]:
        return self._read()

    def revoked(self) -> dict[int, LedgerEntry]:
        """``serial -> entry`` for every R line. Cached by (mtime_ns, size), so
        the hot path (``verify_certificate``) costs one ``stat``."""
        st = self.path.stat()
        key = (st.st_mtime_ns, st.st_size)
        cached = self._cache
        if cached is not None and cached[0] == key:
            return cached[1]
        table = {e.serial: e for e in self._read() if e.status == "R"}
        self._cache = (key, table)
        return table

    def is_revoked(self, serial: int) -> bool:
        return serial in self.revoked()

    # ------------------------------------------------------------- writing
    @contextlib.contextmanager
    def _locked(self):
        """An OS advisory lock on ``<ledger>.lock``: the KERNEL drops it when the
        holder dies. (The first version created the file with O_EXCL and unlinked it
        afterwards; a SIGKILL inside the critical section left the file behind and the
        gateway then refused to start forever -- found by the crash campaign.) A lock
        that is really held for LOCK_TIMEOUT_S still raises; it is never stolen."""
        lock = self.path.with_name(self.path.name + ".lock")
        deadline = time.monotonic() + self.LOCK_TIMEOUT_S
        with self._tlock:
            fd = os.open(lock, os.O_CREAT | os.O_RDWR)
            try:
                while True:
                    try:
                        _os_lock(fd)
                        break
                    except OSError:
                        if time.monotonic() > deadline:
                            raise LedgerError(f"ledger lock {lock} held for "
                                              f"{self.LOCK_TIMEOUT_S:g}s; not stealing it")
                        time.sleep(0.01)
                try:
                    yield
                finally:
                    _os_unlock(fd)
            finally:
                os.close(fd)

    def _write(self, entries: list[LedgerEntry], sync: bool = True) -> None:
        """``sync=True`` (the default, and the REVOKED path since R2 FU1): durable when
        this returns -- file fsync, rename, DIRECTORY fsync. ``sync=False`` leaves the
        flush to the caller (:meth:`flush`)."""
        data = "".join(e.line() + "\n" for e in entries).encode("ascii")
        if sync:
            write_durable(self.path, data)
            return
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, self.path)

    def flush(self) -> None:
        """fsync the ledger (and its directory where the platform allows): the
        durability half of a ``sync=False`` write."""
        fsync_path(self.path)

    def flush_async(self, advance_crlnumber_to: int | None = None,
                    also=(), flush_ledger: bool = True) -> "FlushThread":
        """Start the fsync in a thread and return it (``join()`` to wait). Used by
        the REVOKED path so a filesystem flush -- 5-15 ms here, with stalls far
        longer on a virtualised disk -- does not sit inside the 100 ms verdict ->
        broker-refusal budget. The rename is already atomic and VISIBLE (the CRL
        signed next reads it); only the flush to stable storage runs alongside.
        ``also`` are further ``callable()`` flushes (the published CRL and the
        broker's copy) run after the ledger's: the revocation is durable only when
        ALL of them have returned."""
        def work() -> None:
            if flush_ledger:
                self.flush()
            for fn in also:
                fn()
            if advance_crlnumber_to is not None:
                self.advance_crlnumber(advance_crlnumber_to)

        t = FlushThread(work)
        t.start()
        return t

    def record_issued(self, serial: int, subject: str, not_after: datetime.datetime) -> bool:
        """Add a ``V`` line for a certificate this CA issued. Idempotent."""
        with self._locked():
            entries = self._read()
            if any(e.serial == serial for e in entries):
                return False
            entries.append(LedgerEntry("V", _fmt(not_after), "", serial, subject))
            self._write(entries)
            return True

    def revoke(self, serial: int, subject: str, not_after: datetime.datetime,
               reason: str = "unspecified", at: datetime.datetime | None = None,
               sync: bool = True) -> bool:
        """Mark ``serial`` revoked. Returns True iff it was not already.

        The ledger write is the revocation: only after this returns does the
        rest of the system (cert-store flag, CRL) follow. ``sync=False`` skips
        the fsync (the caller then owns :meth:`flush` / :meth:`flush_async`)."""
        when = _fmt(at or datetime.datetime.now(datetime.timezone.utc))
        rev = when + (f",{reason}" if reason in OPENSSL_REASONS else "")
        with self._locked():
            entries = self._read()
            for i, e in enumerate(entries):
                if e.serial == serial:
                    if e.status == "R":
                        return False
                    entries[i] = LedgerEntry("R", e.expiry, rev, serial, e.subject)
                    break
            else:
                entries.append(LedgerEntry("R", _fmt(not_after), rev, serial, subject))
            self._write(entries, sync=sync)
            self._cache = None
            return True

    def revocation_time(self, serial: int) -> datetime.datetime:
        e = self.revoked()[serial]
        stamp = e.revoked_at.split(",")[0]
        return datetime.datetime.strptime(stamp, _TS).replace(tzinfo=datetime.timezone.utc)

    # ---------------------------------------------------------- crl number
    def crlnumber(self) -> int:
        """The NEXT CRL number the openssl tooling will issue (hex in the file)."""
        return int(self.crlnumber_path.read_text(encoding="ascii").strip() or "1", 16)

    def advance_crlnumber(self, published: int) -> None:
        """After publishing CRL ``published``, make the openssl side continue
        above it, so a later ``reissue_crl.sh`` can never number backwards."""
        with self._locked():
            if self.crlnumber() > published:
                return
            nxt = f"{published + 1:X}"
            nxt = ("0" + nxt) if len(nxt) % 2 else nxt
            # the directory fsync was missing (R2 FU1 count run: after an emulated
            # power loss the crlnumber rename came back as the OLD number)
            write_durable(self.crlnumber_path, (nxt + "\n").encode("ascii"))

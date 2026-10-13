"""Key lifecycle management on top of :class:`HSMInterface`.

Responsibilities:
  * device-identity (EC-P256) and session (AES-256) key provisioning
  * key rotation (manual + background scheduler, default 24h)
  * public-key export/import
  * persistent key metadata in PostgreSQL, with an automatic SQLite fallback
    when no PostgreSQL DSN is configured / reachable (e.g. Docker not running
    on this Windows dev box).

Minimum key strengths are enforced: AES-256, RSA-4096, EC-P256.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field

from loguru import logger

from core.hsm.hsm_interface import HSMInterface, HSMKeyError

# Algorithms permitted by policy and their human-readable minimum strength.
ALLOWED_KEY_TYPES = {"AES-256-GCM", "RSA-4096", "EC-P256"}
DEFAULT_ROTATION_INTERVAL_S = 86_400.0  # 24 hours


@dataclass
class KeyInfo:
    key_id: str
    label: str
    key_type: str
    created_at: float
    expires_at: float | None
    handle: str | None = None

    @property
    def expired(self) -> bool:
        return self.expires_at is not None and time.time() >= self.expires_at


@dataclass
class KeyPair:
    device_id: str
    key_id: str
    label: str
    handle: str
    public_pem: bytes
    key_type: str = "EC-P256"


class _MetadataStore:
    """Relational metadata store: PostgreSQL when available, else SQLite.

    Schema: keys(key_id PK, label, type, created_at, expires_at).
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
                logger.info("KeyManager metadata store: PostgreSQL connected")
            except Exception as exc:                       # noqa: BLE001
                logger.warning(f"PostgreSQL unavailable ({exc}); using SQLite")
        if self._conn is None:
            import sqlite3
            self._conn = sqlite3.connect(sqlite_path, check_same_thread=False)
            self._conn.execute("PRAGMA synchronous=EXTRA")  # see core/zerotrust/r2_store.py
            self.backend = "sqlite"
            self._ph = "?"
        self._lock = threading.Lock()
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "CREATE TABLE IF NOT EXISTS keys ("
                "key_id TEXT PRIMARY KEY, label TEXT, type TEXT, "
                "created_at REAL, expires_at REAL)")
            self._conn.commit()

    def upsert(self, info: KeyInfo) -> None:
        sql = (f"INSERT INTO keys (key_id,label,type,created_at,expires_at) "
               f"VALUES ({self._ph},{self._ph},{self._ph},{self._ph},{self._ph})")
        if self.backend == "postgresql":
            sql += (" ON CONFLICT (key_id) DO UPDATE SET label=EXCLUDED.label,"
                    " type=EXCLUDED.type, created_at=EXCLUDED.created_at,"
                    " expires_at=EXCLUDED.expires_at")
        else:
            sql = sql.replace("INSERT INTO", "INSERT OR REPLACE INTO")
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(sql, (info.key_id, info.label, info.key_type,
                              info.created_at, info.expires_at))
            self._conn.commit()

    def get_by_label(self, label: str) -> KeyInfo | None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                f"SELECT key_id,label,type,created_at,expires_at FROM keys "
                f"WHERE label={self._ph}", (label,))
            row = cur.fetchone()
        return self._row(row) if row else None

    def delete(self, label: str) -> bool:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(f"DELETE FROM keys WHERE label={self._ph}", (label,))
            self._conn.commit()
            return cur.rowcount > 0

    def list_all(self) -> list[KeyInfo]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT key_id,label,type,created_at,expires_at FROM keys")
            rows = cur.fetchall()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(row) -> KeyInfo:
        return KeyInfo(key_id=row[0], label=row[1], key_type=row[2],
                       created_at=row[3], expires_at=row[4])

    def close(self) -> None:
        self._conn.close()


class KeyManager:
    def __init__(self, hsm: HSMInterface, dsn: str | None = None,
                 sqlite_path: str = ":memory:",
                 rotation_interval_s: float = DEFAULT_ROTATION_INTERVAL_S):
        self.hsm = hsm
        self.store = _MetadataStore(dsn, sqlite_path)
        self.rotation_interval_s = rotation_interval_s
        self._handles: dict[str, str] = {}     # label -> handle (live session)
        self._scheduler: threading.Thread | None = None
        self._stop = threading.Event()

    # ----------------------------------------------------------- validation
    @staticmethod
    def _validate_key_type(key_type: str) -> None:
        if key_type not in ALLOWED_KEY_TYPES:
            raise HSMKeyError(
                f"key type {key_type!r} below minimum policy; "
                f"allowed: {sorted(ALLOWED_KEY_TYPES)}")

    def _record(self, label: str, key_type: str, handle: str) -> KeyInfo:
        now = time.time()
        info = KeyInfo(key_id=uuid.uuid4().hex, label=label, key_type=key_type,
                       created_at=now, expires_at=now + self.rotation_interval_s,
                       handle=handle)
        self.store.upsert(info)
        self._handles[label] = handle
        return info

    # ----------------------------------------------------------- provisioning
    def generate_device_identity_key(self, device_id: str) -> KeyPair:
        self._validate_key_type("EC-P256")
        label = f"device-identity-{device_id}"
        handle = self.hsm.generate_key("EC-P256", label)
        info = self._record(label, "EC-P256", handle)
        pub = self.hsm.export_public_key(handle)
        logger.info(f"Device identity key provisioned: {device_id} -> {label}")
        return KeyPair(device_id=device_id, key_id=info.key_id, label=label,
                       handle=handle, public_pem=pub, key_type="EC-P256")

    def generate_session_key(self, session_id: str) -> bytes:
        self._validate_key_type("AES-256-GCM")
        label = f"session-{session_id}"
        handle = self.hsm.generate_key("AES-256-GCM", label)
        self._record(label, "AES-256-GCM", handle)
        # Session symmetric material returned to the caller (ephemeral).
        return self.hsm.get_random(32)

    # ------------------------------------------------------------- operations
    def get_key(self, key_label: str):
        handle = self._handles.get(key_label)
        if handle is None:
            raise HSMKeyError(f"no live handle for label {key_label!r}")
        return handle

    def rotate_key(self, key_label: str) -> str:
        info = self.store.get_by_label(key_label)
        if info is None:
            raise HSMKeyError(f"cannot rotate unknown key {key_label!r}")
        old = self._handles.get(key_label)
        if old is not None:
            # R1: this used to swallow HSMKeyError, so a rotation whose old key
            # could not be destroyed reported success with the old key still on
            # the token. The old key must be GONE, or the rotation failed.
            self.hsm.destroy_key(old)
        new_handle = self.hsm.generate_key(info.key_type, key_label)
        self._record(key_label, info.key_type, new_handle)
        logger.info(f"Key rotated: {key_label} -> {new_handle}")
        return new_handle

    def delete_key(self, key_label: str) -> bool:
        handle = self._handles.get(key_label)
        if handle is not None:
            self.hsm.destroy_key(handle)        # raises if it is not destroyed
            self._handles.pop(key_label)
        return self.store.delete(key_label)

    def wipe_device_keys(self, device_id: str) -> int:
        """Emergency wipe: destroy every key bound to a device (identity +
        any of its session keys) from the HSM and the metadata store.

        Used by the AI-defense ResponseEngine on a CRITICAL / FAULT attack to
        close the zero-trust loop (detector -> response -> HSM key wipe). Returns
        the number of keys wiped.
        """
        identity_label = f"device-identity-{device_id}"
        session_label = self.session_label(device_id)
        wiped = 0
        for info in self.store.list_all():
            # R1: was ``startswith(f"session-{device_id}")``, which also matched
            # every device whose id merely STARTS with this one (dev-1 wiped
            # dev-10's keys). Exact label, or the label plus a ':' suffix.
            if info.label in (identity_label, session_label) or                     info.label.startswith(session_label + ":"):
                if self.delete_key(info.label):
                    wiped += 1
        logger.critical(f"Emergency key wipe: {device_id} ({wiped} keys destroyed)")
        return wiped

    # ------------------------------------------------------- per-device session
    @staticmethod
    def session_label(device_id: str) -> str:
        return f"session-{device_id}"

    def provision_session_key(self, device_id: str) -> str:
        """Generate the device's AES-256 session key on the token; its handle."""
        self.generate_session_key(device_id)
        return self._handles[self.session_label(device_id)]

    def rotate_session_key(self, device_id: str) -> tuple[str, str]:
        """Destroy the device's session key and generate a new one.

        Returns (old_handle, new_handle). Raises if the device has no session
        key or the old one could not be destroyed.
        """
        label = self.session_label(device_id)
        old = self.get_key(label)
        return old, self.rotate_key(label)

    def export_public_key(self, key_label: str) -> bytes:
        return self.hsm.export_public_key(self.get_key(key_label))

    def import_public_key(self, pem: bytes, label: str) -> str:
        handle = self.hsm.import_public_key(pem, label)
        info = self.hsm.list_keys()
        key_type = next((k["type"] for k in info if k["handle"] == handle), "EC-P256")
        self._record(label, key_type, handle)
        return handle

    def list_device_keys(self) -> list[KeyInfo]:
        return self.store.list_all()

    # -------------------------------------------------------------- rotation
    def needs_rotation(self, key_label: str) -> bool:
        info = self.store.get_by_label(key_label)
        if info is None:
            return False
        return info.expires_at is not None and time.time() >= info.expires_at

    def run_rotation_cycle(self) -> list[str]:
        """Rotate every key whose expiry has passed. Returns rotated labels."""
        rotated: list[str] = []
        for info in self.store.list_all():
            if self.needs_rotation(info.label) and info.label in self._handles:
                self.rotate_key(info.label)
                rotated.append(info.label)
        return rotated

    def start_rotation_scheduler(self, check_period_s: float = 3600.0) -> None:
        if self._scheduler and self._scheduler.is_alive():
            return
        self._stop.clear()

        def _loop() -> None:
            while not self._stop.wait(check_period_s):
                try:
                    self.run_rotation_cycle()
                except Exception as exc:                   # noqa: BLE001
                    logger.error(f"rotation cycle error: {exc}")

        self._scheduler = threading.Thread(target=_loop, daemon=True,
                                           name="key-rotation-scheduler")
        self._scheduler.start()
        logger.info(f"Key rotation scheduler started (every {check_period_s}s)")

    def stop_rotation_scheduler(self) -> None:
        self._stop.set()
        if self._scheduler:
            self._scheduler.join(timeout=2.0)
            self._scheduler = None

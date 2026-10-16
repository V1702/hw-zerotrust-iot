"""Durable state for PUF enrolment and the SCHR verifier (R2).

Four tables, one authority each:

    puf_enrolments   device_id -> commitment, key labels, status
    schr_configs     (device_id, config_digest) -> registered   (the calibration
                     the verifier will accept for that serial)
    schr_state       device_id -> last accepted counter / window / digest
    schr_audit       every verification outcome WITH its reason code. Reason
                     codes are written here and nowhere a device can read.

PostgreSQL is the production backend; SQLite exists so the unit suite runs
without a server. There is NO silent fallback: a DSN that cannot be reached
raises. ``backend`` says which one this is, and the R2 verifier asserts it.

The counter is the replay/rollback defence, so :meth:`cas_counter` is a single
conditional UPDATE (``WHERE last_counter < new``): the database, not Python,
decides which of two concurrent submissions of one record wins.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager

DDL = (
    """CREATE TABLE IF NOT EXISTS puf_enrolments (
        device_id TEXT PRIMARY KEY,
        commitment TEXT NOT NULL,
        key_labels TEXT NOT NULL,
        status TEXT NOT NULL,
        enrolled_at DOUBLE PRECISION NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS schr_configs (
        device_id TEXT NOT NULL,
        config_digest TEXT NOT NULL,
        registered_at DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (device_id, config_digest))""",
    """CREATE TABLE IF NOT EXISTS schr_state (
        device_id TEXT PRIMARY KEY,
        last_counter BIGINT NOT NULL,
        last_window_seq BIGINT NOT NULL,
        last_config_digest TEXT,
        last_accept_wall DOUBLE PRECISION)""",
    """CREATE TABLE IF NOT EXISTS schr_audit (
        id {serial},
        ts DOUBLE PRECISION NOT NULL,
        device_id TEXT,
        kind TEXT NOT NULL,
        outcome TEXT NOT NULL,
        reason TEXT NOT NULL,
        counter BIGINT)""",
)

INT63 = (1 << 63) - 1


class StoreUnavailable(RuntimeError):
    """The database cannot be reached. Callers fail closed."""


class R2Store:
    def __init__(self, dsn: str | None = None, sqlite_path: str = ":memory:"):
        self._lock = threading.Lock()
        if dsn:
            try:
                import psycopg2
                from psycopg2 import pool as pgpool
                self._pool = pgpool.ThreadedConnectionPool(1, 16, dsn)
                # The AUDIT log is not security state: a crash may lose the last
                # few hundred milliseconds of it. It therefore commits WITHOUT
                # waiting for the WAL flush (measured: a flushed INSERT is ~5 ms,
                # as much as the counter's own compare-and-set, which stays
                # fully durable on the other pool).
                self._audit_pool = pgpool.ThreadedConnectionPool(
                    1, 8, dsn, options="-c synchronous_commit=off")
                self._pg = psycopg2
            except Exception as exc:                          # noqa: BLE001
                raise StoreUnavailable(f"PostgreSQL unreachable: {exc}") from exc
            self.backend, self._ph = "postgresql", "%s"
            self._sqlite = None
        else:
            self._sqlite = sqlite3.connect(sqlite_path, check_same_thread=False,
                                           isolation_level=None)
            # Rollback journal: FULL never dir-syncs the journal UNLINK (the commit
            # point), so a commit can roll back after a power cut. EXTRA does.
            self._sqlite.execute("PRAGMA synchronous=EXTRA")
            self.backend, self._ph = "sqlite", "?"
            self._pool = self._audit_pool = self._pg = None
        serial = ("SERIAL PRIMARY KEY" if self.backend == "postgresql"
                  else "INTEGER PRIMARY KEY AUTOINCREMENT")
        with self._cursor() as cur:
            for stmt in DDL:
                cur.execute(stmt.format(serial=serial))
            # A-R3-1: per-device SCHR version pinning. Rows enrolled before R3 are
            # emulated R2 devices and keep v1 only (the column default).
            cur.execute("SELECT * FROM puf_enrolments WHERE 1=0")
            if "schr_versions" not in [c[0] for c in cur.description]:
                cur.execute("ALTER TABLE puf_enrolments ADD COLUMN schr_versions TEXT "
                            "NOT NULL DEFAULT '[1]'")

    # ------------------------------------------------------------ plumbing
    @contextmanager
    def _cursor(self, audit: bool = False):
        if self._sqlite is not None:
            with self._lock:
                cur = self._sqlite.cursor()
                try:
                    yield cur
                finally:
                    cur.close()
            return
        pool = self._audit_pool if audit else self._pool
        try:
            conn = pool.getconn()
        except Exception as exc:                              # noqa: BLE001
            raise StoreUnavailable(f"PostgreSQL pool: {exc}") from exc
        try:
            conn.autocommit = True
            cur = conn.cursor()
            try:
                yield cur
            except (self._pg.OperationalError, self._pg.InterfaceError) as exc:
                raise StoreUnavailable(f"PostgreSQL: {exc}") from exc
            finally:
                cur.close()
        finally:
            pool.putconn(conn)

    def _q(self, sql: str) -> str:
        return sql.replace("%s", self._ph)

    def close(self) -> None:
        if self._sqlite is not None:
            self._sqlite.close()
        else:
            self._pool.closeall()
            self._audit_pool.closeall()

    # ----------------------------------------------------------- enrolments
    def put_enrolment(self, device_id: str, commitment_hex: str, key_labels: dict,
                      schr_versions: tuple = (1,)) -> None:
        sql = self._q("INSERT INTO puf_enrolments (device_id, commitment, key_labels, "
                      "status, enrolled_at, schr_versions) VALUES (%s,%s,%s,'active',%s,%s)")
        with self._cursor() as cur:
            cur.execute(sql, (device_id, commitment_hex, json.dumps(key_labels),
                              time.time(), json.dumps(sorted(int(v) for v in schr_versions))))
            cur.execute(self._q(
                "INSERT INTO schr_state (device_id,last_counter,last_window_seq) "
                "VALUES (%s,-1,-1)"), (device_id,))

    def get_enrolment(self, device_id: str) -> dict | None:
        with self._cursor() as cur:
            cur.execute(self._q("SELECT commitment,key_labels,status,enrolled_at,"
                                "schr_versions FROM puf_enrolments WHERE device_id=%s"),
                        (device_id,))
            row = cur.fetchone()
        if row is None:
            return None
        return {"device_id": device_id, "commitment": row[0],
                "key_labels": json.loads(row[1]), "status": row[2],
                "enrolled_at": row[3], "schr_versions": tuple(json.loads(row[4]))}

    def set_enrolment_status(self, device_id: str, status: str) -> bool:
        with self._cursor() as cur:
            cur.execute(self._q("UPDATE puf_enrolments SET status=%s WHERE device_id=%s"),
                        (status, device_id))
            return cur.rowcount == 1

    def delete_enrolment(self, device_id: str) -> None:
        with self._cursor() as cur:
            for t in ("puf_enrolments", "schr_state", "schr_configs"):
                cur.execute(self._q(f"DELETE FROM {t} WHERE device_id=%s"), (device_id,))

    def enrolled_devices(self) -> list[str]:
        with self._cursor() as cur:
            cur.execute("SELECT device_id FROM puf_enrolments WHERE status='active'")
            return [r[0] for r in cur.fetchall()]

    # -------------------------------------------------------------- configs
    def register_config(self, device_id: str, digest_hex: str) -> None:
        sql = ("INSERT INTO schr_configs (device_id,config_digest,registered_at) "
               "VALUES (%s,%s,%s) ON CONFLICT (device_id,config_digest) DO NOTHING")
        with self._cursor() as cur:
            cur.execute(self._q(sql), (device_id, digest_hex, time.time()))

    def config_registered(self, device_id: str, digest_hex: str) -> bool:
        with self._cursor() as cur:
            cur.execute(self._q("SELECT 1 FROM schr_configs WHERE device_id=%s "
                                "AND config_digest=%s"), (device_id, digest_hex))
            return cur.fetchone() is not None

    # ------------------------------------------------------------- counters
    def last_counter(self, device_id: str) -> int | None:
        """The last ACCEPTED counter (-1 before the first), None if unknown."""
        with self._cursor() as cur:
            cur.execute(self._q("SELECT last_counter FROM schr_state WHERE device_id=%s"),
                        (device_id,))
            row = cur.fetchone()
        return None if row is None else int(row[0])

    def state_row(self, device_id: str) -> tuple | None:
        with self._cursor() as cur:
            cur.execute(self._q("SELECT last_counter,last_window_seq,last_config_digest "
                                "FROM schr_state WHERE device_id=%s"), (device_id,))
            row = cur.fetchone()
        return None if row is None else tuple(row)

    def cas_counter(self, device_id: str, counter: int, window_seq: int,
                    config_digest_hex: str) -> bool:
        """Advance the device's counter iff ``counter`` is strictly greater than
        the stored one. ONE conditional UPDATE: atomic in PostgreSQL (row lock)
        and in SQLite. Returns True iff this call won."""
        if not 0 <= counter <= INT63 or not 0 <= window_seq <= INT63:
            return False
        with self._cursor() as cur:
            cur.execute(self._q(
                "UPDATE schr_state SET last_counter=%s, last_window_seq=%s, "
                "last_config_digest=%s, last_accept_wall=%s "
                "WHERE device_id=%s AND last_counter < %s"),
                (counter, window_seq, config_digest_hex, time.time(), device_id, counter))
            return cur.rowcount == 1

    # ---------------------------------------------------------------- audit
    def audit(self, device_id: str | None, kind: str, outcome: str, reason: str,
              counter: int | None = None) -> None:
        with self._cursor(audit=True) as cur:
            cur.execute(self._q("INSERT INTO schr_audit (ts,device_id,kind,outcome,"
                                "reason,counter) VALUES (%s,%s,%s,%s,%s,%s)"),
                        (time.time(), device_id, kind, outcome, reason, counter))

    def audit_rows(self, device_id: str | None = None, limit: int = 100,
                   since_id: int = 0) -> list[dict]:
        sql = ("SELECT id,ts,device_id,kind,outcome,reason,counter FROM schr_audit "
               "WHERE id > %s")
        args: list = [since_id]
        if device_id is not None:
            sql += " AND device_id=%s"
            args.append(device_id)
        sql += f" ORDER BY id DESC LIMIT {int(limit)}"
        with self._cursor() as cur:
            cur.execute(self._q(sql), args)
            rows = cur.fetchall()
        return [dict(zip(("id", "ts", "device_id", "kind", "outcome", "reason",
                          "counter"), r)) for r in rows]

    def max_audit_id(self) -> int:
        with self._cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(id),0) FROM schr_audit")
            return int(cur.fetchone()[0])

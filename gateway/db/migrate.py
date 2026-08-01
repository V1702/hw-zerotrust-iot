"""Database migration runner (Task 10.6).

Production uses Alembic (gateway/db/migrations). On this dev host SQLAlchemy is
broken on the Python 3.13 Windows-Store build (the same TypingOnly assertion
documented in Phase 2), so Alembic cannot import here. This runner applies the
identical schema via psycopg2 (PostgreSQL) and falls back to a local SQLite
mirror when no PostgreSQL is reachable — so schema creation is always runnable
and verifiable without depending on the broken SQLAlchemy stack.
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")

TABLES = ["devices", "certificates", "auth_events",
          "attack_incidents", "policy_violations",
          # FUTURE_WORK §4 T3; empty unless ZT_TRIAGE_BAND is set
          "quarantine_queue"]


def _pg_dsn() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "host=localhost port=5432 dbname=zerotrust_iot "
        "user=ztiot_user password=" + os.environ.get("DB_PASSWORD", ""),
    )


def apply_postgres() -> bool:
    """Apply schema.sql to PostgreSQL. Returns True on success."""
    try:
        import psycopg2
    except ImportError:
        return False
    try:
        conn = psycopg2.connect(_pg_dsn())
    except Exception:
        return False
    try:
        with conn, conn.cursor() as cur:
            cur.execute(SCHEMA.read_text())
        return True
    finally:
        conn.close()


def _sqlite_translate(ddl: str) -> str:
    """Translate the Postgres DDL to a SQLite-compatible dialect (fallback)."""
    ddl = re.sub(r"BIGSERIAL\s+PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT", ddl)
    ddl = ddl.replace("TIMESTAMPTZ", "TEXT")
    ddl = ddl.replace("DOUBLE PRECISION", "REAL")
    ddl = ddl.replace("BIGINT", "INTEGER")
    ddl = ddl.replace("now()", "CURRENT_TIMESTAMP")
    ddl = ddl.replace("BOOLEAN", "INTEGER")
    return ddl


def apply_sqlite(db_path: str = "gateway/db/ztiot_dev.sqlite") -> bool:
    """Apply the schema to a local SQLite DB (always works)."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_sqlite_translate(SCHEMA.read_text()))
        conn.commit()
        return True
    finally:
        conn.close()


def migrate() -> dict:
    """Run migrations, preferring PostgreSQL, falling back to SQLite."""
    if apply_postgres():
        return {"backend": "postgresql", "tables": TABLES, "applied": True}
    ok = apply_sqlite()
    return {"backend": "sqlite", "tables": TABLES, "applied": ok,
            "note": "PostgreSQL unreachable — applied SQLite dev mirror"}


if __name__ == "__main__":
    import json
    print(json.dumps(migrate(), indent=2))

"""R2 Step 3a: every SQLite connection on the revoke path commits with
synchronous=EXTRA (rollback journal: FULL leaves the journal unlink, the commit
point, un-synced; deployment/r2/powerloss/validate_shim.py case full.db)."""
from __future__ import annotations

from core.hsm.key_manager import _MetadataStore
from core.zerotrust.identity_manager import _CertStore
from core.zerotrust.r2_store import R2Store

EXTRA = 3


def test_r2_store_file_db_is_extra(tmp_path):
    s = R2Store(sqlite_path=str(tmp_path / "r2.db"))
    assert s._sqlite.execute("PRAGMA synchronous").fetchone()[0] == EXTRA
    assert s._sqlite.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert s._sqlite.execute("PRAGMA mmap_size").fetchone()[0] == 0


def test_cert_store_file_db_is_extra(tmp_path):
    s = _CertStore(None, str(tmp_path / "certs.db"))
    assert s._conn.execute("PRAGMA synchronous").fetchone()[0] == EXTRA


def test_key_manager_file_db_is_extra(tmp_path):
    s = _MetadataStore(None, str(tmp_path / "keys.db"))
    assert s._conn.execute("PRAGMA synchronous").fetchone()[0] == EXTRA

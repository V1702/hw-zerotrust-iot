"""FUTURE_WORK §4 T3 — quarantine queue persistence.

The gate is a round trip: a quarantined prediction goes in, comes back out with
its FEATURES intact (§4.4 — without them the queue is an audit log, not a
labelled data source), and a human verdict attaches to it afterwards.
"""
from __future__ import annotations

import json

import pytest

from gateway.db import migrate as migrate_mod
from gateway.db import quarantine_queue as q


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A throwaway DB with the real schema applied — never the dev sqlite."""
    path = tmp_path / "queue_test.sqlite"
    assert migrate_mod.apply_sqlite(str(path)) is True
    monkeypatch.setenv("ZT_QUEUE_DB", str(path))
    monkeypatch.delenv("ZT_BOARD_SERIAL", raising=False)
    return str(path)


def _prediction(**over):
    from core.ai_defense.inference_engine import Prediction
    base = dict(class_id=2, class_name="DPA", confidence=0.45, margin=0.01,
                decision="quarantine", is_attack=False,
                all_probs={"NO_ATTACK": 0.44, "DPA": 0.45})
    base.update(over)
    return Prediction(**base)


# --------------------------------------------------------------------------- #
# Migration
# --------------------------------------------------------------------------- #
def test_migration_creates_the_table(db):
    import sqlite3
    conn = sqlite3.connect(db)
    try:
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    assert "quarantine_queue" in names


def test_migration_is_idempotent(db):
    assert migrate_mod.apply_sqlite(db) is True
    assert migrate_mod.apply_sqlite(db) is True


def test_the_table_is_listed_by_the_runner():
    assert "quarantine_queue" in migrate_mod.TABLES


def test_the_alembic_migration_is_reversible():
    """Not executed (SQLAlchemy does not import on this host); the contract is
    that a downgrade exists and drops what upgrade created."""
    import ast
    from pathlib import Path

    src = Path("gateway/db/migrations/versions/0002_quarantine_queue.py").read_text()
    tree = ast.parse(src)
    funcs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert {"upgrade", "downgrade"} <= funcs
    assert "drop_table" in src and "quarantine_queue" in src


# --------------------------------------------------------------------------- #
# Round trip
# --------------------------------------------------------------------------- #
def test_round_trip_preserves_the_features(db):
    features = [round(0.01 * i, 4) for i in range(88)]
    item_id = q.enqueue(_prediction(), device_id="dev_a", features=features,
                        window_id="w-1")
    got = q.get(item_id)
    assert got["features"] == features          # §4.4: this is the data source
    assert got["device_id"] == "dev_a"
    assert got["window_id"] == "w-1"
    assert got["predicted_class"] == "DPA"
    assert got["confidence"] == pytest.approx(0.45)
    assert got["margin"] == pytest.approx(0.01)
    assert got["probs"] == {"NO_ATTACK": 0.44, "DPA": 0.45}


def test_a_new_row_is_unadjudicated(db):
    item_id = q.enqueue(_prediction(), device_id="dev_a")
    got = q.get(item_id)
    assert got["verdict"] is None
    assert got["adjudicator"] is None
    assert got["verdict_at"] is None


def test_it_records_the_serving_model_and_band(db, monkeypatch):
    monkeypatch.setenv("ZT_MODEL_VERSION", "v6")
    monkeypatch.setenv("ZT_TRIAGE_BAND", "0.0:0.2")
    got = q.get(q.enqueue(_prediction(), device_id="dev_a"))
    assert got["model_version"] == "v6"
    assert got["triage_band"] == "0.0:0.2"


def test_board_serial_comes_from_the_environment_when_not_passed(db, monkeypatch):
    monkeypatch.setenv("ZT_BOARD_SERIAL", "210292B578F2A")
    got = q.get(q.enqueue(_prediction(), device_id="dev_a"))
    assert got["board_serial"] == "210292B578F2A"


def test_get_of_a_missing_row_is_none(db):
    assert q.get(999999) is None


# --------------------------------------------------------------------------- #
# Listing
# --------------------------------------------------------------------------- #
def test_list_is_newest_first_and_filterable(db):
    ids = [q.enqueue(_prediction(), device_id="dev_a") for _ in range(3)]
    ids.append(q.enqueue(_prediction(), device_id="dev_b"))
    assert [i["id"] for i in q.list_items()][0] == ids[-1]
    assert {i["device_id"] for i in q.list_items(device_id="dev_b")} == {"dev_b"}


def test_list_omits_features_but_detail_keeps_them(db):
    item_id = q.enqueue(_prediction(), device_id="dev_a", features=[1.0] * 88)
    assert "features" not in q.list_items()[0]
    assert q.get(item_id)["features"] == [1.0] * 88


def test_pending_only_excludes_adjudicated_rows(db):
    a = q.enqueue(_prediction(), device_id="dev_a")
    q.enqueue(_prediction(), device_id="dev_a")
    q.adjudicate(a, "benign", "operator@example")
    pending = q.list_items(pending_only=True)
    assert a not in [i["id"] for i in pending]
    assert len(pending) == 1


# --------------------------------------------------------------------------- #
# Adjudication
# --------------------------------------------------------------------------- #
def test_adjudication_attaches_a_verdict(db):
    item_id = q.enqueue(_prediction(), device_id="dev_a")
    updated = q.adjudicate(item_id, "attack", "operator@example", note="looks real")
    assert updated["verdict"] == "attack"
    assert updated["adjudicator"] == "operator@example"
    assert updated["verdict_note"] == "looks real"
    assert updated["verdict_at"] is not None


def test_unclear_is_a_permitted_verdict(db):
    """Forcing a binary call on an ambiguous trace is how a labelled data source
    acquires wrong labels."""
    item_id = q.enqueue(_prediction(), device_id="dev_a")
    assert q.adjudicate(item_id, "unclear", "op")["verdict"] == "unclear"


def test_an_unknown_verdict_is_rejected(db):
    item_id = q.enqueue(_prediction(), device_id="dev_a")
    with pytest.raises(ValueError):
        q.adjudicate(item_id, "probably-fine", "op")


def test_adjudicating_a_missing_row_returns_none(db):
    assert q.adjudicate(999999, "benign", "op") is None


# --------------------------------------------------------------------------- #
# Stats
# --------------------------------------------------------------------------- #
def test_stats_track_queue_depth(db):
    assert q.stats() == {"total": 0, "pending": 0, "adjudicated": 0,
                         "by_verdict": {}}
    a = q.enqueue(_prediction(), device_id="dev_a")
    q.enqueue(_prediction(), device_id="dev_a")
    q.adjudicate(a, "benign", "op")
    s = q.stats()
    assert s["total"] == 2 and s["pending"] == 1 and s["adjudicated"] == 1
    assert s["by_verdict"] == {"benign": 1}

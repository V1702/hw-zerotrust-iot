"""Quarantine queue repository (FUTURE_WORK §4 T3).

Persistence for the uncertain band: one row per quarantined window, held for
asynchronous human adjudication while the device keeps being served. Backed by
the same PostgreSQL-preferred / SQLite-fallback arrangement as
``gateway/db/migrate.py``, for the same reason — SQLAlchemy does not import on
this host's Python 3.13 build, so the dev path must not depend on it.

**Storing the features is the point** (§4.4). A queue that persists the trace
alongside the human verdict is a labelled real-silicon data source, and real
captures — six, one board — are the binding constraint on both research goals
in §3. Persist only the decision and this is an audit log; persist the features
and it is training data.

Inert unless ``ZT_TRIAGE_BAND`` is set: nothing is ever quarantined with the
flag unset, so nothing is ever written.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Iterable

DEFAULT_SQLITE = "gateway/db/ztiot_dev.sqlite"

#: The only verdicts an adjudicator may record. `unclear` is deliberately
#: available: forcing a binary call on a genuinely ambiguous trace is how a
#: labelled data source acquires wrong labels.
VERDICTS = ("benign", "attack", "unclear")

_COLUMNS = (
    "id", "device_id", "board_serial", "window_id", "model_version",
    "triage_band", "predicted_class", "confidence", "margin", "probs",
    "features", "quarantined_at", "verdict", "adjudicator", "verdict_note",
    "verdict_at",
)


def _db_path() -> str:
    return os.environ.get("ZT_QUEUE_DB", DEFAULT_SQLITE)


def _connect(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or _db_path()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _row_to_dict(row: sqlite3.Row) -> dict:
    item = {k: row[k] for k in row.keys()}
    for key in ("probs", "features"):
        if item.get(key):
            try:
                item[key] = json.loads(item[key])
            except (TypeError, ValueError):
                pass  # leave the raw text rather than lose the row
    return item


def enqueue(prediction: Any, *, device_id: str, features: Iterable[float] | None = None,
            window_id: str | None = None, board_serial: str | None = None,
            db_path: str | None = None) -> int:
    """Persist one quarantined prediction. Returns its row id.

    ``prediction`` is an ``InferenceEngine.Prediction`` (or any mapping with the
    same keys). Callers are expected to have checked ``decision ==
    "quarantine"``; this function does not re-derive the decision, so the band
    logic lives in exactly one place.
    """
    from core.model_registry import active_version
    from core.ai_defense.triage_band import ENV_VAR

    probs = prediction.get("all_probs") if hasattr(prediction, "get") else None
    row = (
        device_id,
        board_serial or os.environ.get("ZT_BOARD_SERIAL"),
        window_id,
        active_version(),
        (os.environ.get(ENV_VAR) or "").strip(),
        prediction.get("class_name", ""),
        float(prediction.get("confidence", 0.0)),
        float(prediction.get("margin", 0.0)),
        json.dumps(probs) if probs else None,
        json.dumps([float(f) for f in features]) if features is not None else None,
    )
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO quarantine_queue (device_id, board_serial, window_id, "
            "model_version, triage_band, predicted_class, confidence, margin, "
            "probs, features) VALUES (?,?,?,?,?,?,?,?,?,?)", row)
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def get(item_id: int, db_path: str | None = None) -> dict | None:
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM quarantine_queue WHERE id = ?", (item_id,)).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def list_items(*, pending_only: bool = False, device_id: str | None = None,
               limit: int = 100, offset: int = 0,
               db_path: str | None = None) -> list[dict]:
    """Newest first. ``features`` is omitted from the list view — it is ~88
    floats per row and the list is rendered in a browser; fetch the detail
    view for it."""
    sql = ["SELECT " + ", ".join(c for c in _COLUMNS if c != "features")
           + " FROM quarantine_queue"]
    where, params = [], []
    if pending_only:
        where.append("verdict IS NULL")
    if device_id:
        where.append("device_id = ?")
        params.append(device_id)
    if where:
        sql.append("WHERE " + " AND ".join(where))
    sql.append("ORDER BY quarantined_at DESC, id DESC LIMIT ? OFFSET ?")
    params += [int(limit), int(offset)]

    conn = _connect(db_path)
    try:
        rows = conn.execute(" ".join(sql), params).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def adjudicate(item_id: int, verdict: str, adjudicator: str,
               note: str | None = None, db_path: str | None = None) -> dict | None:
    """Record a human verdict. Returns the updated row, or None if absent.

    Rejects unknown verdicts rather than storing free text: this column is the
    label of a training set (§4.4), and an unconstrained label column is not a
    label column.
    """
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}, got {verdict!r}")
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            "UPDATE quarantine_queue SET verdict = ?, adjudicator = ?, "
            "verdict_note = ?, verdict_at = CURRENT_TIMESTAMP WHERE id = ?",
            (verdict, adjudicator, note, item_id))
        conn.commit()
        if cur.rowcount == 0:
            return None
    finally:
        conn.close()
    return get(item_id, db_path)


def stats(db_path: str | None = None) -> dict:
    """Queue depth and adjudication progress, for the dashboard."""
    conn = _connect(db_path)
    try:
        total = conn.execute("SELECT COUNT(*) FROM quarantine_queue").fetchone()[0]
        pending = conn.execute(
            "SELECT COUNT(*) FROM quarantine_queue WHERE verdict IS NULL"
        ).fetchone()[0]
        by_verdict = {
            row["verdict"]: row["n"] for row in conn.execute(
                "SELECT verdict, COUNT(*) AS n FROM quarantine_queue "
                "WHERE verdict IS NOT NULL GROUP BY verdict")}
    finally:
        conn.close()
    return {"total": int(total), "pending": int(pending),
            "adjudicated": int(total) - int(pending), "by_verdict": by_verdict}

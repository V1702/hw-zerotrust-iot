"""FUTURE_WORK §4.8 L1 — the quarantine queue's PRODUCER (ZT_TRIAGE_PERSIST).

The defect this closes: `quarantine_queue.enqueue()` had no production caller,
so arming `ZT_TRIAGE_BAND` quarantined traces in the *decision* and wrote
nothing. A live board run would have shown an empty dashboard, which reads as
"the band never fired on real silicon" when nothing writes rows at all.

Two load-bearing properties, in order of importance:

1. **Both flags unset changes nothing** — no producer, exactly as before.
2. **Armed, a quarantine decision reaches the queue WITH its features** — §4.4
   is the whole point: decision only is an audit log; decision + the 88 dims +
   a human verdict is a labelled real-silicon data source.

Everything else is the audit-path contract: a DB failure costs the row, never
the serving loop.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from core.ai_defense.triage_persist import (
    ENV_VAR, default_triage_persist, parse_triage_persist,
    triage_persist_status,
)
from gateway.db import migrate as migrate_mod
from gateway.db import quarantine_queue as q

BAND_VAR = "ZT_TRIAGE_BAND"


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A throwaway DB with the real schema applied — never the dev sqlite."""
    path = tmp_path / "persist_test.sqlite"
    assert migrate_mod.apply_sqlite(str(path)) is True
    monkeypatch.setenv("ZT_QUEUE_DB", str(path))
    monkeypatch.delenv("ZT_BOARD_SERIAL", raising=False)
    return str(path)


def _prediction(decision="quarantine", **over):
    from core.ai_defense.inference_engine import Prediction
    base = dict(class_id=0, class_name="NO_ATTACK", confidence=0.51,
                risk_level="LOW", inference_time_ms=1.0, timestamp=1.0,
                margin=0.01, decision=decision, is_attack=False,
                all_probs={"NO_ATTACK": 0.51, "DPA": 0.50})
    base.update(over)
    return Prediction(**base)


def _pipeline(prediction, features, **kw):
    """A pipeline over a stub engine that returns exactly `prediction`."""
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline

    engine = MagicMock()
    engine.predict.return_value = prediction
    fe = MagicMock()
    fe.extract.return_value = features
    return MonitoringPipeline(engine, fe, **kw)


def _trace(device_id="dev_q"):
    return SimpleNamespace(device_id=device_id,
                           samples=np.zeros(2000, np.float32))


# --------------------------------------------------------------------------- #
# 1. Unset = no producer, exactly as before this flag existed
# --------------------------------------------------------------------------- #
def test_unset_resolves_to_off(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert default_triage_persist() is False


def test_empty_string_is_also_off(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "   ")
    assert default_triage_persist() is False


def test_nothing_is_written_when_the_flag_is_unset(db, monkeypatch):
    """The rollback property: a quarantine decision with the flag off is a
    decision and nothing more."""
    monkeypatch.delenv(ENV_VAR, raising=False)
    pipe = _pipeline(_prediction(), np.zeros(88, np.float32))
    pipe.process_trace(_trace())
    assert q.list_items() == []
    # the decision still happened — we suppressed the WRITE, not the routing
    assert pipe.get_device_stats("dev_q")["quarantined"] == 1


def test_nothing_is_written_for_allow_or_block(db, monkeypatch):
    """Only `quarantine` is persisted. A block is a detection and belongs in the
    alert path; an allow is ordinary traffic."""
    monkeypatch.setenv(ENV_VAR, "1")
    for decision in ("allow", "block"):
        pipe = _pipeline(_prediction(decision=decision), np.zeros(88, np.float32))
        pipe.process_trace(_trace())
    assert q.list_items() == []


def test_the_band_being_unset_means_nothing_to_persist(db, monkeypatch):
    """Persistence armed but the band unset: the engine never produces a
    `quarantine` decision, so the producer is reachable and idle. Pinned
    because 'armed but silent' is the failure mode this project keeps hitting."""
    monkeypatch.setenv(ENV_VAR, "1")
    monkeypatch.delenv(BAND_VAR, raising=False)
    from core.ai_defense.triage_band import decide, default_triage_band

    assert default_triage_band() is None
    assert decide(False, 0.51, 0.01, None) == "allow"
    pipe = _pipeline(_prediction(decision="allow"), np.zeros(88, np.float32))
    pipe.process_trace(_trace())
    assert q.list_items() == []


# --------------------------------------------------------------------------- #
# 2. Armed: the decision reaches the queue, with its features
# --------------------------------------------------------------------------- #
def test_a_quarantined_prediction_is_persisted_with_its_features(db, monkeypatch):
    monkeypatch.setenv(ENV_VAR, "1")
    monkeypatch.setenv(BAND_VAR, "0.0:0.20")
    features = np.arange(88, dtype=np.float32) / 100.0
    pipe = _pipeline(_prediction(), features)
    pipe.process_trace(_trace())

    items = q.list_items()
    assert len(items) == 1
    row = items[0]
    assert row["device_id"] == "dev_q"
    assert row["predicted_class"] == "NO_ATTACK"
    assert row["margin"] == pytest.approx(0.01)
    assert row["triage_band"] == "0.0:0.20"
    assert row["verdict"] is None          # awaiting adjudication

    stored = q.get(row["id"])["features"]
    assert isinstance(stored, list)
    assert len(stored) == len(features)    # never hardcoded (invariant I9)
    assert stored == pytest.approx(features.tolist())


def test_the_window_id_identifies_which_inference_produced_the_row(db, monkeypatch):
    """L4 reconstructs cadence from the queue; a row that cannot be placed in
    the run is not a measurement."""
    monkeypatch.setenv(ENV_VAR, "1")
    pipe = _pipeline(_prediction(), np.zeros(88, np.float32))
    for _ in range(3):
        pipe.process_trace(_trace("dev_w"))
    ids = [r["window_id"] for r in q.list_items()]
    assert sorted(ids) == ["dev_w:1", "dev_w:2", "dev_w:3"]


def test_explicit_opt_in_overrides_the_environment(db, monkeypatch):
    """Mirrors the window_alert / raw_frontend contract: a caller may resolve
    the setting itself rather than through the env."""
    monkeypatch.delenv(ENV_VAR, raising=False)
    pipe = _pipeline(_prediction(), np.zeros(88, np.float32), triage_persist=True)
    pipe.process_trace(_trace())
    assert len(q.list_items()) == 1


def test_explicit_opt_out_overrides_the_environment(db, monkeypatch):
    monkeypatch.setenv(ENV_VAR, "1")
    pipe = _pipeline(_prediction(), np.zeros(88, np.float32), triage_persist=False)
    pipe.process_trace(_trace())
    assert q.list_items() == []


def test_board_serial_is_recorded_when_set(db, monkeypatch):
    """One board today, and the fleet claim depends on knowing which."""
    monkeypatch.setenv(ENV_VAR, "1")
    monkeypatch.setenv("ZT_BOARD_SERIAL", "nexys-a7-50t-lab1")
    pipe = _pipeline(_prediction(), np.zeros(88, np.float32))
    pipe.process_trace(_trace())
    assert q.list_items()[0]["board_serial"] == "nexys-a7-50t-lab1"


# --------------------------------------------------------------------------- #
# 3. Audit path, not decision path — a DB failure costs the row, not serving
# --------------------------------------------------------------------------- #
def test_a_persistence_failure_does_not_break_serving(db, monkeypatch):
    monkeypatch.setenv(ENV_VAR, "1")

    def boom(*a, **kw):
        raise RuntimeError("database is on fire")

    monkeypatch.setattr(q, "enqueue", boom)
    pipe = _pipeline(_prediction(), np.zeros(88, np.float32))
    pipe.process_trace(_trace())          # must not raise
    assert pipe.get_device_stats("dev_q")["processed"] == 1
    assert pipe.get_device_stats("dev_q")["quarantined"] == 1


def test_the_counter_counts_decisions_not_writes(db, monkeypatch):
    """`quarantined` is a routing statistic. Queue depth is the queue's number —
    conflating them would hide exactly the failure above."""
    monkeypatch.setenv(ENV_VAR, "1")
    monkeypatch.setattr(q, "enqueue", lambda *a, **kw: (_ for _ in ()).throw(
        RuntimeError("nope")))
    pipe = _pipeline(_prediction(), np.zeros(88, np.float32))
    pipe.process_trace(_trace())
    assert pipe.get_device_stats("dev_q")["quarantined"] == 1
    assert q.list_items() == []


# --------------------------------------------------------------------------- #
# 4. Parsing — a broken retention flag must raise, never silently discard
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("value,expected", [
    ("1", True), ("true", True), ("TRUE", True), ("yes", True), ("on", True),
    ("0", False), ("false", False), ("no", False), ("off", False),
])
def test_accepted_spellings(value, expected):
    assert parse_triage_persist(value) is expected


@pytest.mark.parametrize("value", ["2", "maybe", "1.0", "enabled", "-1"])
def test_malformed_values_raise(value):
    with pytest.raises(ValueError):
        parse_triage_persist(value)


def test_a_malformed_value_is_a_readiness_failure_not_a_silent_off(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "maybe")
    status = triage_persist_status()
    assert status["triage_persist_active"] is False
    assert "ValueError" in status["triage_persist_error"]


# --------------------------------------------------------------------------- #
# 5. An operator must be able to SEE it
# --------------------------------------------------------------------------- #
def test_status_when_unset_is_inert(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert triage_persist_status() == {
        "triage_persist": None, "triage_persist_active": False,
        "triage_persist_inert": False, "triage_persist_error": None}


def test_describe_reports_persistence_as_inactive_when_unset(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    from core.model_registry import describe
    config = describe()
    assert config["triage_persist"] is None
    assert config["triage_persist_active"] is False
    assert config["triage_persist_inert"] is False
    assert config["triage_persist_error"] is None


def test_armed_without_a_band_is_reported_as_inert(monkeypatch):
    """Armed but unreachable is surfaced, not raised — the two flags are
    independent by design and either arming order is legal."""
    monkeypatch.setenv(ENV_VAR, "1")
    monkeypatch.delenv(BAND_VAR, raising=False)
    status = triage_persist_status()
    assert status["triage_persist_active"] is True
    assert status["triage_persist_inert"] is True


def test_armed_with_a_band_is_not_inert(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "1")
    monkeypatch.setenv(BAND_VAR, "0.0:0.20")
    status = triage_persist_status()
    assert status["triage_persist_active"] is True
    assert status["triage_persist_inert"] is False


def test_the_workstream_d_baseline_covers_the_new_keys():
    """verify_workstream_d.py check 4 compares describe() against a pinned
    baseline; a new key that is not in it would fail the run rather than be
    checked. Pinned so the two cannot drift."""
    import verify_workstream_d as vwd
    for key in ("triage_persist", "triage_persist_active",
                "triage_persist_inert", "triage_persist_error"):
        assert key in vwd.DESCRIBE_BASELINE
    assert "ZT_TRIAGE_PERSIST" in vwd.D_FLAGS

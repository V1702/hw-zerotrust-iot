"""Unit tests — ZT_WINDOW_ALERT, campaign-level alerting in the live path (C2.1).

Three properties, matching the Workstream C gate list:
  1. the flag parses (and rejects malformed values loudly);
  2. UNSET is byte-identical to the pre-C2.1 behaviour — single-trace only;
  3. ``10:3`` in the live pipeline reproduces the offline campaign harnesses
     (``evaluate_robustness.py:318``, ``evaluate_ood.py:145``) on a fixed seed.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from core.ai_defense.window_alert import (ENV_VAR, HARNESS_THRESHOLD,
                                          HARNESS_WINDOW_SIZE,
                                          default_window_alert,
                                          parse_window_alert,
                                          window_alert_status)

TFLITE = "models/trained/zerotrust_ai_v1.tflite"


def _pipeline(engine, window_alert=None):
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline
    fe = MagicMock()
    fe.extract.return_value = np.zeros(80, dtype=np.float32)
    return MonitoringPipeline(engine, fe, window_alert=window_alert,
                              alert_policy="any")  # P4.8 (a): pinned, not inherited


# --------------------------------------------------------------------------- #
# 1. parsing
# --------------------------------------------------------------------------- #
def test_parses_a_well_formed_value():
    assert parse_window_alert("10:3") == (10, 3)
    assert parse_window_alert("  10:3  ") == (10, 3)
    assert parse_window_alert("1:1") == (1, 1)


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_unset_parses_to_none(blank):
    assert parse_window_alert(blank) is None


@pytest.mark.parametrize("bad", [
    "10", "10:3:2", "ten:three", "10:", ":3", "0:0", "10:0", "-5:2",
    "3:10",          # threshold > size: an alert that could never fire
])
def test_malformed_values_raise_rather_than_silently_disabling(bad):
    """A mistyped guardrail must NOT degrade quietly to single-trace mode."""
    with pytest.raises(ValueError):
        parse_window_alert(bad)


def test_default_reads_the_env(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert default_window_alert() is None
    monkeypatch.setenv(ENV_VAR, f"{HARNESS_WINDOW_SIZE}:{HARNESS_THRESHOLD}")
    assert default_window_alert() == (HARNESS_WINDOW_SIZE, HARNESS_THRESHOLD)


# --------------------------------------------------------------------------- #
# 2. operator visibility — describe() must show all three flags
# --------------------------------------------------------------------------- #
def test_status_off_by_default(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    s = window_alert_status()
    assert s == {"window_alert": None, "window_alert_active": False,
                 "window_alert_error": None}


def test_status_on(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "10:3")
    s = window_alert_status()
    assert s["window_alert"] == "10:3"
    assert s["window_alert_active"] is True
    assert s["window_alert_error"] is None
    assert (s["window_alert_size"], s["window_alert_threshold"]) == (10, 3)


def test_status_never_raises_on_a_broken_value(monkeypatch):
    """Configured-but-broken is a readiness failure, not an exception."""
    monkeypatch.setenv(ENV_VAR, "not-a-window")
    s = window_alert_status()
    assert s["window_alert_active"] is False
    assert "ValueError" in s["window_alert_error"]


def test_describe_surfaces_the_third_flag(monkeypatch):
    import core.model_registry as mr
    monkeypatch.setenv(ENV_VAR, "10:3")
    d = mr.describe()
    # all three deployment flags visible side by side
    assert d["window_alert"] == "10:3" and d["window_alert_active"] is True
    assert "raw_frontend" in d and "model_version" in d


def test_broken_window_flag_fails_readiness(monkeypatch):
    from gateway.startup import check_ai_model
    monkeypatch.setenv(ENV_VAR, "10:99")
    report = check_ai_model()
    assert report["ok"] is False
    assert "10:99" in report["detail"]


# --------------------------------------------------------------------------- #
# 3. live-path wiring
# --------------------------------------------------------------------------- #
def test_unset_leaves_the_pipeline_single_trace(monkeypatch):
    """The pre-C2.1 behaviour, exactly: enable_sliding_window is never called."""
    monkeypatch.delenv(ENV_VAR, raising=False)
    engine = MagicMock()
    pipe = _pipeline(engine)
    engine.enable_sliding_window.assert_not_called()
    assert pipe._window_alert is None


def test_flag_arms_the_engine(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "10:3")
    engine = MagicMock()
    pipe = _pipeline(engine)
    engine.enable_sliding_window.assert_called_once_with(10, 3)
    assert pipe._window_alert == (10, 3)


def test_explicit_false_opts_out_even_when_the_env_is_set(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "10:3")
    engine = MagicMock()
    pipe = _pipeline(engine, window_alert=False)
    engine.enable_sliding_window.assert_not_called()
    assert pipe._window_alert is None


def test_engine_without_the_capability_is_reported_not_fatal(monkeypatch):
    """A monitoring stack must not fail to start over an unarmable guardrail —
    but it must not pretend the guardrail is on either."""
    monkeypatch.setenv(ENV_VAR, "10:3")
    engine = SimpleNamespace(predict=lambda f: None)   # no enable_sliding_window
    pipe = _pipeline(engine)
    assert pipe._window_alert is None


def test_window_alert_raises_an_alert_in_process_trace(monkeypatch):
    """`window_alert` alone (is_attack False) must still alert — the campaign
    signal is the whole point of the flag."""
    from core.ai_defense.inference_engine import Prediction
    monkeypatch.setenv(ENV_VAR, "10:3")
    engine = MagicMock()
    engine.predict.return_value = Prediction(
        class_id=0, class_name="NO_ATTACK", confidence=0.6, risk_level="LOW",
        inference_time_ms=1.0, timestamp=1.0, is_attack=False,
        window_alert=True, all_probs={})
    pipe = _pipeline(engine)
    trace = SimpleNamespace(device_id="devW", samples=np.zeros(2000, np.float32))
    assert pipe.process_trace(trace) is not None


# --------------------------------------------------------------------------- #
# 4. the flag reproduces the offline harness, on a fixed seed
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not Path(TFLITE).exists(), reason="trained model missing")
def test_10_3_reproduces_the_offline_campaign_behaviour(monkeypatch):
    """`ZT_WINDOW_ALERT=10:3` through MonitoringPipeline must produce the SAME
    per-inference alert sequence as `enable_sliding_window(10, 3)` called
    directly, which is what evaluate_robustness.py / evaluate_ood.py do."""
    pytest.importorskip("tensorflow")
    from core.ai_defense.inference_engine import InferenceEngine
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline

    def fresh():
        e = InferenceEngine(TFLITE, use_tflite=True)
        e.load_model()
        return e

    ref = fresh()
    # feature width is model-driven, never hardcoded (Workstream invariant 11)
    rng = np.random.default_rng(20260726)
    seq = rng.normal(size=(40, ref.feature_dim)).astype(np.float32)

    # (a) the offline harness pattern
    ref.enable_sliding_window(HARNESS_WINDOW_SIZE, HARNESS_THRESHOLD)
    expected = [bool(ref.predict(v).window_alert) for v in seq]

    # (b) the live path, armed only by the env flag
    monkeypatch.setenv(ENV_VAR, f"{HARNESS_WINDOW_SIZE}:{HARNESS_THRESHOLD}")
    live_engine = fresh()
    fe = MagicMock()
    pipe = MonitoringPipeline(live_engine, fe, alert_policy="any")
    got = []
    for v in seq:
        fe.extract.return_value = v
        trace = SimpleNamespace(device_id="devC", samples=np.zeros(2000, np.float32))
        pipe.process_trace(trace)
        got.append(pipe.get_device_stats("devC")["last_window_alert"])

    assert got == expected

    # and the same sequence with the flag UNSET is all-False (single-trace)
    monkeypatch.delenv(ENV_VAR, raising=False)
    off_engine = fresh()
    off_pipe = MonitoringPipeline(off_engine, fe, alert_policy="any")
    off = []
    for v in seq:
        fe.extract.return_value = v
        trace = SimpleNamespace(device_id="devO", samples=np.zeros(2000, np.float32))
        off_pipe.process_trace(trace)
        off.append(off_pipe.get_device_stats("devO")["last_window_alert"])
    assert not any(off)

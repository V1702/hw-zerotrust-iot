"""Workstream D1 — ``start_monitoring()`` must actually construct a pipeline.

The regression under test: ``gateway/startup.py`` called ``MonitoringPipeline()``
with zero arguments while its signature requires ``inference_engine`` and
``feature_extractor``. Every invocation raised ``TypeError``, a bare
``except Exception`` swallowed it, and the function returned
``{"pipeline": False}``. The live monitoring pipeline had never constructed.

A mock that happens to accept ``()`` does not prove this fixed, so these tests
reach into the constructed object and assert its collaborators are real.
"""
import numpy as np
import pytest

from core.ai_defense.inference_engine import InferenceEngine
from core.ai_defense.monitoring_pipeline import MonitoringPipeline
from core.sidechannel.feature_extractor import FeatureExtractor
from core.model_registry import active_feature_version
from gateway.api import dependencies as deps
from gateway import startup


@pytest.fixture(autouse=True)
def _clear_singletons():
    """`@lru_cache` providers memoise across tests — a known trap on this
    project. Clear before and after so no phantom state leaks either way."""
    for provider in (deps.get_inference_engine, deps.get_feature_extractor,
                     deps.get_device_registry, deps.get_alerter):
        provider.cache_clear()
    yield
    for provider in (deps.get_inference_engine, deps.get_feature_extractor,
                     deps.get_device_registry, deps.get_alerter):
        provider.cache_clear()


# --------------------------------------------------------------------------- #
# The providers themselves
# --------------------------------------------------------------------------- #
def test_inference_engine_provider_returns_a_real_engine():
    engine = deps.get_inference_engine()
    assert isinstance(engine, InferenceEngine)
    assert engine.confidence_threshold == 0.5


def test_inference_engine_provider_is_memoised():
    assert deps.get_inference_engine() is deps.get_inference_engine()


def test_feature_extractor_provider_resolves_width_from_the_registry():
    """Invariant 7: never hardcode the feature width."""
    fe = deps.get_feature_extractor()
    assert isinstance(fe, FeatureExtractor)
    assert fe.feature_version == active_feature_version()


def test_feature_extractor_provider_is_memoised():
    assert deps.get_feature_extractor() is deps.get_feature_extractor()


def test_feature_extractor_provider_does_not_force_the_raw_frontend():
    """ZT_RAW_FRONTEND is unset on this host and must stay resolved from env,
    not pinned by the provider."""
    import os
    fe = deps.get_feature_extractor()
    if not os.environ.get("ZT_RAW_FRONTEND", "").strip():
        assert fe.raw_frontend is None


# --------------------------------------------------------------------------- #
# start_monitoring()
# --------------------------------------------------------------------------- #
def test_start_monitoring_reports_pipeline_true():
    result = startup.start_monitoring(devices=[])
    assert result["pipeline"] is True, result
    assert "error_type" not in result


def test_start_monitoring_constructs_a_real_pipeline_with_real_collaborators():
    """The headline D1 gate: a real MonitoringPipeline with non-None _engine
    and _fe. This is what `MonitoringPipeline()` could never produce."""
    startup.start_monitoring(devices=[])
    pipeline = startup.get_monitoring_pipeline()

    assert isinstance(pipeline, MonitoringPipeline)
    assert pipeline._engine is not None
    assert pipeline._fe is not None
    assert isinstance(pipeline._engine, InferenceEngine)
    assert isinstance(pipeline._fe, FeatureExtractor)


def test_the_constructed_pipeline_can_actually_process_a_trace():
    """Constructing is necessary but not sufficient — prove the wiring runs."""
    startup.start_monitoring(devices=[])
    pipeline = startup.get_monitoring_pipeline()

    rng = np.random.default_rng(20260729)
    trace = type("T", (), {"device_id": "d-d1",
                           "samples": rng.normal(1.6, 0.18, 2000).astype(np.float32)})()
    pipeline.process_trace(trace)

    stats = pipeline.get_device_stats("d-d1")
    assert stats["processed"] == 1
    assert stats["last_class"] is not None


def test_start_monitoring_returns_the_requested_device_ids():
    result = startup.start_monitoring(devices=["dev-a", "dev-b"])
    assert result["started"] == ["dev-a", "dev-b"]


def test_start_monitoring_leaves_window_alert_to_the_environment():
    """window_alert=None must be passed through so ZT_WINDOW_ALERT still
    resolves from env (monitoring_pipeline.py:65). On this host the flag is
    promoted to 10:3, so the live pipeline must come up armed."""
    from core.ai_defense.window_alert import default_window_alert
    startup.start_monitoring(devices=[])
    pipeline = startup.get_monitoring_pipeline()
    assert pipeline._window_alert == default_window_alert()


# --------------------------------------------------------------------------- #
# The failure path must stay non-fatal AND loud
# --------------------------------------------------------------------------- #
def test_failure_is_non_fatal_and_names_the_exception_type(monkeypatch):
    """The bare swallow is what hid the original TypeError for the life of the
    project. A failure must still not crash the gateway, but it must report
    the exception type."""
    def _boom():
        raise RuntimeError("simulated model load failure")

    monkeypatch.setattr(deps, "get_inference_engine", _boom)
    result = startup.start_monitoring(devices=[])

    assert result["pipeline"] is False
    assert result["error_type"] == "RuntimeError"
    assert "simulated model load failure" in result["detail"]
    assert startup.get_monitoring_pipeline() is None


def test_get_monitoring_pipeline_never_constructs_as_a_side_effect(monkeypatch):
    monkeypatch.setattr(startup, "_MONITORING_PIPELINE", None)
    assert startup.get_monitoring_pipeline() is None

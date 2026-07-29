"""Workstream D5 — the /metrics route.

Read-only by contract: it reports the counters ``MonitoringPipeline`` already
keeps plus the resolved model configuration, and it must never construct a
pipeline or otherwise change what it is measuring.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from gateway.api.dependencies import get_identity_manager
from gateway.api.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def bearer():
    identity = get_identity_manager()
    device_id = "dev_metrics_d5"
    cert_pem, _ = identity.issue_device_cert(device_id)
    with TestClient(app) as c:
        r = c.post("/api/v1/auth/device", json={
            "device_id": device_id, "cert_pem": cert_pem.decode(),
            "puf_response": "01" * 32})
        assert r.status_code == 200, r.text
        token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}", "X-Device-ID": device_id}


@pytest.fixture(autouse=True)
def _reset_pipeline():
    """/metrics reads module state; leave it as we found it."""
    import gateway.startup as startup
    before = startup._MONITORING_PIPELINE
    yield
    startup._MONITORING_PIPELINE = before


# --------------------------------------------------------------------------- #
# Access control
# --------------------------------------------------------------------------- #
def test_metrics_requires_a_bearer_token(client):
    """Device ids and per-device attack counts are reconnaissance; /metrics is
    deliberately NOT in PUBLIC_PREFIXES alongside /health and /ready."""
    assert client.get("/metrics").status_code == 401


def test_metrics_is_not_public():
    from gateway.api.main import PUBLIC_PREFIXES
    assert not any(p.startswith("/metrics") for p in PUBLIC_PREFIXES)


# --------------------------------------------------------------------------- #
# Payload
# --------------------------------------------------------------------------- #
def test_metrics_reports_the_resolved_model_config(client, bearer):
    body = client.get("/metrics", headers=bearer).json()
    from core.model_registry import describe
    assert body["config"] == describe()
    assert body["config"]["model_version"]
    assert body["config"]["feature_dim"]


def test_metrics_says_so_when_monitoring_was_never_armed(client, bearer):
    import gateway.startup as startup
    startup._MONITORING_PIPELINE = None
    body = client.get("/metrics", headers=bearer).json()
    assert body["monitoring"]["armed"] is False
    assert "start_monitoring" in body["monitoring"]["detail"]


def test_metrics_does_not_construct_a_pipeline_as_a_side_effect(client, bearer):
    """A metrics endpoint that changes what it measures is not a metrics
    endpoint."""
    import gateway.startup as startup
    startup._MONITORING_PIPELINE = None
    client.get("/metrics", headers=bearer)
    assert startup._MONITORING_PIPELINE is None


def test_metrics_reports_live_counters_after_monitoring_is_armed(client, bearer):
    import gateway.startup as startup
    from gateway.api.dependencies import (
        get_feature_extractor, get_inference_engine)

    result = startup.start_monitoring(devices=[])
    assert result["pipeline"] is True, result

    body = client.get("/metrics", headers=bearer).json()
    assert body["monitoring"]["armed"] is True
    for key in ("total_processed", "total_attacks", "devices_seen"):
        assert key in body["monitoring"], body["monitoring"]


def test_counters_actually_move_when_a_trace_is_processed(client, bearer):
    """Not just present -- live. Processes a real trace through the pipeline
    and re-reads the endpoint."""
    import gateway.startup as startup

    startup.start_monitoring(devices=[])
    pipeline = startup.get_monitoring_pipeline()
    assert pipeline is not None

    before = client.get("/metrics", headers=bearer).json()["monitoring"]
    rng = np.random.default_rng(7)
    trace = SimpleNamespace(device_id="dev_metrics_probe",
                            samples=rng.normal(size=5000).astype(np.float32))
    pipeline.process_trace(trace)
    after = client.get("/metrics", headers=bearer).json()

    assert after["monitoring"]["total_processed"] == before["total_processed"] + 1
    assert "dev_metrics_probe" in after["devices"]
    stats = after["devices"]["dev_metrics_probe"]
    assert stats["processed"] == 1
    assert "last_class" in stats and "window_alerts" in stats

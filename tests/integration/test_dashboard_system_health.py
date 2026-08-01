"""FUTURE_WORK §4 task T0 — /system_health must track ZT_MODEL_VERSION.

Until 2026-08-01 ``gateway/api/routes/dashboard.py`` hardcoded v1's metadata
file and published its 0.9981 whatever model was serving. The regression these
tests exist to prevent is precisely that: a model number pinned to a *path*
rather than resolved from the flag, so a half-applied cutover looks healthy.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from gateway.api.dependencies import get_identity_manager
from gateway.api.main import app

HEALTH = "/api/v1/dashboard/system_health"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def bearer():
    identity = get_identity_manager()
    device_id = "dev_dashboard_t0"
    cert_pem, _ = identity.issue_device_cert(device_id)
    with TestClient(app) as c:
        r = c.post("/api/v1/auth/device", json={
            "device_id": device_id, "cert_pem": cert_pem.decode(),
            "puf_response": "01" * 32})
        assert r.status_code == 200, r.text
        token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}", "X-Device-ID": device_id}


def _health(client, bearer, monkeypatch, version: str) -> dict:
    monkeypatch.setenv("ZT_MODEL_VERSION", version)
    r = client.get(HEALTH, headers=bearer)
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------------------- #
# Access control (unchanged contract)
# --------------------------------------------------------------------------- #
def test_system_health_requires_a_bearer_token(client):
    assert client.get(HEALTH).status_code == 401


def test_system_health_keeps_its_operational_fields(client, bearer):
    body = client.get(HEALTH, headers=bearer).json()
    for key in ("devices_enrolled", "devices_online", "devices_isolated",
                "attacks_detected_24h", "attack_breakdown", "response_times",
                "sla_compliance_pct", "model_accuracy", "generated_at"):
        assert key in body, key


# --------------------------------------------------------------------------- #
# T0 gate: the endpoint tracks the flag, not a path
# --------------------------------------------------------------------------- #
def test_reports_v6_numbers_when_v6_is_selected(client, bearer, monkeypatch):
    body = _health(client, bearer, monkeypatch, "v6")
    assert body["model_version"] == "v6"
    assert body["feature_dim"] == 88
    assert body["n_classes"] == 9
    assert body["open_set"] is True
    assert body["model_accuracy"] == pytest.approx(0.9969)
    assert body["model_accuracy_source"] == "metrics.single_trace_accuracy"
    assert body["model_metadata_file"].endswith("model_metadata_v6.json")


def test_reports_v1_numbers_when_rolled_back(client, bearer, monkeypatch):
    body = _health(client, bearer, monkeypatch, "v1")
    assert body["model_version"] == "v1"
    assert body["feature_dim"] == 80
    assert body["n_classes"] == 8
    assert body["open_set"] is False
    assert body["model_accuracy"] == pytest.approx(0.998125)
    assert body["model_accuracy_source"] == "test_accuracy"
    assert body["model_metadata_file"].endswith("model_metadata.json")


def test_the_published_accuracy_actually_differs_between_the_two(
        client, bearer, monkeypatch):
    """The bug was invisible because both answers were the same number."""
    v6 = _health(client, bearer, monkeypatch, "v6")
    v1 = _health(client, bearer, monkeypatch, "v1")
    assert v6["model_accuracy"] != v1["model_accuracy"]
    assert v6["model_metadata_file"] != v1["model_metadata_file"]


def test_agrees_with_the_model_registry(client, bearer, monkeypatch):
    """No second source of truth: the endpoint must not diverge from
    describe(), which /metrics and the readiness check already publish."""
    from core.model_registry import describe

    body = _health(client, bearer, monkeypatch, "v6")
    config = describe()
    for key in ("model_version", "model_path", "backend", "feature_dim",
                "n_classes", "open_set", "rollback"):
        assert body[key] == config[key], key


def test_surfaces_the_armed_guardrails(client, bearer, monkeypatch):
    from core.model_registry import describe

    monkeypatch.setenv("ZT_WINDOW_ALERT", "10:3")
    body = _health(client, bearer, monkeypatch, "v6")
    guardrails = body["guardrails"]
    assert guardrails["window_alert_active"] is True
    assert guardrails["window_alert"] == "10:3"
    assert guardrails["raw_frontend_active"] == describe()["raw_frontend_active"]


def test_missing_accuracy_is_null_not_a_borrowed_number(
        client, bearer, monkeypatch):
    """v2/v4/v5 metadata publish no accuracy. Reporting None is honest;
    reporting 0.0 reads as a broken detector, and reporting v1's is the bug."""
    body = _health(client, bearer, monkeypatch, "v5")
    assert body["model_version"] == "v5"
    assert body["model_accuracy"] is None
    assert body["model_accuracy_source"] is None

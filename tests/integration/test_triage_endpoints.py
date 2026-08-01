"""FUTURE_WORK §4 T4 — triage queue endpoints.

Auth is the first gate: queued rows carry device ids, feature vectors and
predicted classes, which is exactly the reconnaissance /metrics was kept behind
a token for. The second gate is §4.6 — the dashboard must ABSORB D5's /metrics,
not grow a second copy of it.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from gateway.api.dependencies import get_identity_manager
from gateway.api.main import app
from gateway.db import migrate as migrate_mod
from gateway.db import quarantine_queue as q

BASE = "/api/v1/dashboard"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def bearer():
    identity = get_identity_manager()
    device_id = "dev_triage_t4"
    cert_pem, _ = identity.issue_device_cert(device_id)
    with TestClient(app) as c:
        r = c.post("/api/v1/auth/device", json={
            "device_id": device_id, "cert_pem": cert_pem.decode(),
            "puf_response": "01" * 32})
        assert r.status_code == 200, r.text
        token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}", "X-Device-ID": device_id}


@pytest.fixture()
def seeded(tmp_path, monkeypatch):
    """A seeded throwaway queue DB — never the dev sqlite."""
    from core.ai_defense.inference_engine import Prediction

    path = tmp_path / "queue_api.sqlite"
    assert migrate_mod.apply_sqlite(str(path)) is True
    monkeypatch.setenv("ZT_QUEUE_DB", str(path))

    pred = Prediction(class_id=2, class_name="DPA", confidence=0.45,
                      margin=0.01, decision="quarantine", is_attack=False,
                      all_probs={"NO_ATTACK": 0.44, "DPA": 0.45})
    ids = [q.enqueue(pred, device_id="dev_a", features=[0.5] * 88,
                     window_id=f"w-{i}") for i in range(3)]
    return ids


# --------------------------------------------------------------------------- #
# Access control
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", [
    "/triage", "/triage/queue", "/triage/queue/1", "/metrics"])
def test_triage_routes_require_a_bearer_token(client, path):
    assert client.get(BASE + path).status_code == 401


def test_adjudication_requires_a_bearer_token(client):
    r = client.post(BASE + "/triage/queue/1/adjudicate",
                    json={"verdict": "benign", "adjudicator": "op"})
    assert r.status_code == 401


def test_the_dashboard_prefix_is_not_public():
    from gateway.api.main import PUBLIC_PREFIXES
    assert not any(p.startswith("/api/v1/dashboard") for p in PUBLIC_PREFIXES)


# --------------------------------------------------------------------------- #
# Overview
# --------------------------------------------------------------------------- #
def test_overview_reports_the_band_and_the_queue(client, bearer, seeded):
    body = client.get(BASE + "/triage", headers=bearer).json()
    assert "triage_band_active" in body
    assert body["queue"]["total"] == 3
    assert body["queue"]["pending"] == 3


def test_overview_states_the_amcpa_exclusion(client, bearer, seeded):
    """§1.2 / plan design point 5: the UI must not imply the queue is a safety
    net for low-depth AM-CPA. It catches 0.000 of it."""
    body = client.get(BASE + "/triage", headers=bearer).json()
    assert "AM-CPA" in body["not_covered"]
    assert "0.000" in body["not_covered"]
    assert "UNKNOWN head" in body["not_covered"]


def test_overview_says_quarantine_is_not_block(client, bearer, seeded):
    body = client.get(BASE + "/triage", headers=bearer).json()
    assert "still being served" in body["quarantine_is_not_block"]


def test_overview_survives_an_unmigrated_database(client, bearer, tmp_path,
                                                  monkeypatch):
    """An operator opening the dashboard before migrating must get a readable
    error, not a 500."""
    monkeypatch.setenv("ZT_QUEUE_DB", str(tmp_path / "empty.sqlite"))
    r = client.get(BASE + "/triage", headers=bearer)
    assert r.status_code == 200
    assert "error" in r.json()["queue"]


# --------------------------------------------------------------------------- #
# List / detail / adjudicate
# --------------------------------------------------------------------------- #
def test_queue_lists_newest_first(client, bearer, seeded):
    body = client.get(BASE + "/triage/queue", headers=bearer).json()
    assert body["count"] == 3
    assert body["items"][0]["id"] == seeded[-1]
    assert "features" not in body["items"][0]


def test_detail_returns_the_persisted_features(client, bearer, seeded):
    body = client.get(f"{BASE}/triage/queue/{seeded[0]}", headers=bearer).json()
    assert body["features"] == [0.5] * 88
    assert body["probs"] == {"NO_ATTACK": 0.44, "DPA": 0.45}


def test_detail_404s_on_a_missing_item(client, bearer, seeded):
    assert client.get(BASE + "/triage/queue/999999",
                      headers=bearer).status_code == 404


def test_adjudication_records_the_verdict(client, bearer, seeded):
    r = client.post(f"{BASE}/triage/queue/{seeded[0]}/adjudicate",
                    headers=bearer,
                    json={"verdict": "benign", "adjudicator": "op@example",
                          "note": "supply ripple"})
    assert r.status_code == 200, r.text
    assert r.json()["verdict"] == "benign"
    assert r.json()["adjudicator"] == "op@example"

    pending = client.get(BASE + "/triage/queue?pending_only=true",
                         headers=bearer).json()
    assert pending["count"] == 2


def test_an_unknown_verdict_is_rejected(client, bearer, seeded):
    r = client.post(f"{BASE}/triage/queue/{seeded[0]}/adjudicate",
                    headers=bearer,
                    json={"verdict": "probably-fine", "adjudicator": "op"})
    assert r.status_code == 422


def test_adjudicating_a_missing_item_404s(client, bearer, seeded):
    r = client.post(BASE + "/triage/queue/999999/adjudicate", headers=bearer,
                    json={"verdict": "benign", "adjudicator": "op"})
    assert r.status_code == 404


# --------------------------------------------------------------------------- #
# §4.6 — absorb /metrics, do not duplicate it
# --------------------------------------------------------------------------- #
def test_dashboard_metrics_reexports_d5_rather_than_reimplementing_it(
        client, bearer, seeded):
    d5 = client.get("/metrics", headers=bearer).json()
    dash = client.get(BASE + "/metrics", headers=bearer).json()
    assert dash["config"] == d5["config"]
    assert dash["monitoring"]["armed"] == d5["monitoring"]["armed"]
    assert dash["triage"]["queue"]["total"] == 3


def test_the_d5_route_still_exists_unchanged(client, bearer):
    """Absorbed, not replaced: /metrics keeps working for anything scraping it."""
    assert client.get("/metrics", headers=bearer).status_code == 200

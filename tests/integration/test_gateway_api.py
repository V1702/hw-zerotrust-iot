"""Gateway API integration tests (Phase 10).

Drives the FastAPI app through the in-process Starlette TestClient: the full
enroll → authenticate → verify → refresh → manage → monitor lifecycle, plus the
cross-cutting middleware (JWT auth, per-device rate limiting, request-id).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from gateway.api.main import app
from tests.r2_support import device_token
from gateway.api.dependencies import get_identity_manager


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def bearer():
    """Authenticate a CA-certified device and return an Authorization header."""
    device_id = "dev_gw_boot"
    token = device_token(device_id)
    return {"Authorization": f"Bearer {token}", "X-Device-ID": device_id}


# --------------------------------------------------------------------------- #
# Liveness / readiness
# --------------------------------------------------------------------------- #
def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert "X-Request-ID" in r.headers


def test_ready(client):
    r = client.get("/ready")
    assert r.status_code in (200, 503)        # 503 if datastores down (dev)
    body = r.json()
    assert "core" in body and "services" in body


# --------------------------------------------------------------------------- #
# Auth lifecycle
# --------------------------------------------------------------------------- #
def test_device_auth_and_verify(client, stack):
    from tests.r2_support import http_login
    device_id = "dev_gw_auth"
    rd = stack.provision(device_id)
    r = http_login(client, stack, rd)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["trust_level"] == "hardware"
    token = body["access_token"]

    v = client.get("/api/v1/auth/verify",
                   headers={"Authorization": f"Bearer {token}"})
    assert v.status_code == 200
    assert v.json()["device_id"] == device_id
    assert v.json()["schr_counter"] >= 1 and len(v.json()["config_digest"]) == 64

    # a refresh needs an SCHR NEWER than the token (R2)
    assert client.post("/api/v1/auth/refresh", json={"token": token}).status_code == 401
    assert stack.submit(rd).accepted
    rr = client.post("/api/v1/auth/refresh", json={"token": token})
    assert rr.status_code == 200
    assert rr.json()["access_token"] != token


def test_device_auth_without_a_puf_proof_is_refused(client, stack):
    rd = stack.provision("dev_gw_noproof")
    for puf in ("", "01" * 16, "ab" * 32):
        r = client.post("/api/v1/auth/device", json={
            "device_id": rd.device_id, "cert_pem": rd.cert_pem.decode(),
            "puf_nonce": "00" * 16, "puf_response": puf})
        assert r.status_code == 401, r.text


def test_challenge_does_not_reveal_who_is_enrolled(client, stack):
    rd = stack.provision("dev_gw_enum")
    real = client.post("/api/v1/auth/challenge", json={"device_id": rd.device_id})
    decoy = client.post("/api/v1/auth/challenge", json={"device_id": "nobody-enrolled"})
    assert real.status_code == decoy.status_code == 200
    assert len(real.json()["nonce"]) == len(decoy.json()["nonce"]) == 32


def test_protected_route_requires_token(client):
    r = client.get("/api/v1/devices", headers={"X-Device-ID": "noauth-probe"})
    assert r.status_code == 401


def test_invalid_token_rejected(client):
    r = client.get("/api/v1/devices",
                   headers={"Authorization": "Bearer not.a.jwt",
                            "X-Device-ID": "badtoken-probe"})
    assert r.status_code == 401


# --------------------------------------------------------------------------- #
# Device management lifecycle
# --------------------------------------------------------------------------- #
def test_device_lifecycle(client, bearer, stack):
    from tests.r2_support import admin_token, http_enrol
    device_id = "dev_gw_lifecycle"
    admin = {"Authorization": f"Bearer {admin_token(stack.auth)}"}
    # enrolment is ADMIN-only: a device token is refused
    denied = client.post("/api/v1/devices/enroll", headers=bearer,
                         json={"device_id": device_id, "puf_fingerprint": "00" * 32,
                               "keys": {}})
    assert denied.status_code == 403
    rd, body = http_enrol(client, admin, device_id, device_class="esp32_v2",
                          firmware_hash="ab" * 32)
    assert body["status"] == "certificate_issued" and "cert_pem" in body
    assert "private_key_pem" not in body                  # the device keeps its key
    assert len(body["puf_commitment"]) == 64

    lst = client.get("/api/v1/devices", headers=bearer)
    assert lst.status_code == 200
    assert any(d["device_id"] == device_id for d in lst.json()["devices"])

    info = client.get(f"/api/v1/devices/{device_id}", headers=bearer)
    assert info.status_code == 200
    assert info.json()["device_class"] == "esp32_v2"

    iso = client.put(f"/api/v1/devices/{device_id}/isolate",
                     headers=bearer, json={"reason": "integration-test"})
    assert iso.status_code == 200
    assert iso.json()["status"] == "isolated"

    res = client.put(f"/api/v1/devices/{device_id}/restore", headers=bearer)
    assert res.status_code == 200
    assert res.json()["status"] == "restored"

    hist = client.get(f"/api/v1/devices/{device_id}/history", headers=bearer)
    assert hist.status_code == 200
    assert hist.json()["total"] >= 2          # isolate + restore recorded


def test_device_not_found(client, bearer):
    r = client.get("/api/v1/devices/does-not-exist", headers=bearer)
    assert r.status_code == 404


# --------------------------------------------------------------------------- #
# Monitoring
# --------------------------------------------------------------------------- #
def test_monitoring_endpoints(client, bearer):
    a = client.get("/api/v1/monitoring/alerts", headers=bearer)
    assert a.status_code == 200
    assert "alerts" in a.json()

    s = client.get("/api/v1/monitoring/stats", headers=bearer)
    assert s.status_code == 200
    assert "devices" in s.json() and "sla" in s.json()

    sla = client.get("/api/v1/monitoring/sla", headers=bearer)
    assert sla.status_code == 200
    assert "report" in sla.json()


def test_websocket_requires_token(client):
    # No token → handshake accepted then closed by the app (4401).
    with pytest.raises(Exception):
        with client.websocket_connect("/api/v1/monitoring/live/dev_gw_boot") as ws:
            ws.receive_json()


def test_websocket_live_stream(client, bearer):
    token = bearer["Authorization"].split(" ", 1)[1]
    with client.websocket_connect(
            f"/api/v1/monitoring/live/dev_gw_boot?token={token}") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        ws.send_text("ping")
        ack = ws.receive_json()
        assert ack["type"] == "ack" and ack["echo"] == "ping"


# --------------------------------------------------------------------------- #
# Rate limiting (1000 req/min per identity)
# --------------------------------------------------------------------------- #
def test_rate_limit_enforced(client):
    # A-R2-6: the per-identity bucket is keyed on the AUTHENTICATED identity
    # (sub:<device>); a claimed X-Device-ID no longer selects a bucket. Same
    # production limit, same assertions, now through the device's own bearer.
    from tests.r2_support import device_token
    headers = {"Authorization": f"Bearer {device_token('ratelimit-probe')}"}
    statuses = [client.get("/health", headers=headers).status_code
                for _ in range(1005)]
    assert 429 in statuses
    assert statuses.count(200) <= 1000

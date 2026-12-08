"""C-20 step 5: the gateway honours the binding at EVERY point that accepts a bearer.

The in-process TestClient has no socket, so the handshake certificate is put in the scope
the way ``gateway.api.peer_cert`` does (``with_peer_cert``); that proves the app logic. The
transport hook itself is proven against a real TLS handshake in
``tests/security/test_c20_peer_cert_transport.py``.

Every refusal is paired with an accepts-good case; each wiring site has its OWN mutation
(its ``peer_cert_der`` is replaced by "the victim's certificate") showing the stolen token
getting through when only that site is unguarded.

Evidence tier: SW-MEASURED (unit tests on the real gateway app). Deployment: L-17.
"""
from __future__ import annotations

import itertools
import ssl
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from core.zerotrust import cert_binding as cb
from gateway.api import main as gw_main
from gateway.api.main import app
from gateway.api.peer_cert import PEER_CERT_KEY, with_peer_cert
from gateway.api.routes import auth as auth_routes
from gateway.api.routes import monitoring as monitoring_routes
from gateway.api.routes import schr as schr_routes
from tests.r2_support import gateway_stack, http_login

PROTECTED = "/api/v1/devices"          # a route behind the bearer middleware
REPO = Path(__file__).resolve().parents[2]
_N = itertools.count()                  # device ids are capped at 32 bytes


def der_of(pem: bytes) -> bytes:
    return ssl.PEM_cert_to_DER_cert(pem.decode())


def at(der: bytes | None) -> TestClient:
    """The gateway app as seen from a connection whose handshake certificate is ``der``."""
    return TestClient(with_peer_cert(app, der), raise_server_exceptions=False)


def bearer(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(cb.FLAG, "1")


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(cb.FLAG, raising=False)


class Victim:
    """A provisioned device, logged in over its own certificate."""

    def __init__(self, name: str):
        self.stack = gateway_stack()
        self.rd = self.stack.provision(f"c20-gw-{name}")
        self.der = der_of(self.rd.cert_pem)
        self.thief_der = der_of(self.stack.provision(f"c20-gw-{name}-thief").cert_pem)
        r = http_login(at(self.der), self.stack, self.rd)
        assert r.status_code == 200, r.text
        self.token = r.json()["access_token"]

    @property
    def id(self):
        return self.rd.device_id


@pytest.fixture
def victim(flag_on):
    return Victim(str(next(_N)))


# ================================== login ==============================================
def test_login_over_the_devices_own_certificate_is_bound(victim):
    from jose import jwt
    assert jwt.get_unverified_claims(victim.token)["cnf"] == {"x5t#S256": cb.x5t_s256(victim.der)}


def test_login_without_or_over_the_wrong_certificate_is_401(flag_on):
    stack = gateway_stack()
    rd = stack.provision("c20-gw-login-refusals")
    der = der_of(rd.cert_pem)
    other = der_of(stack.provision("c20-gw-login-refusals-b").cert_pem)
    assert http_login(at(None), stack, rd).status_code == 401
    assert http_login(at(other), stack, rd).status_code == 401
    assert http_login(at(der), stack, rd).status_code == 200      # paired accepts-good


def test_flag_off_the_gateway_behaves_as_before(flag_off):
    from jose import jwt
    stack = gateway_stack()
    rd = stack.provision("c20-gw-flag-off")
    r = http_login(at(None), stack, rd)                            # no cert at all
    assert r.status_code == 200
    tok = r.json()["access_token"]
    assert "cnf" not in jwt.get_unverified_claims(tok)
    assert at(None).get(PROTECTED, headers=bearer(tok)).status_code == 200


# ============================= the middleware and the routes ===========================
def test_a_bound_token_works_only_on_its_certificate(victim):
    assert at(victim.der).get(PROTECTED, headers=bearer(victim.token)).status_code == 200
    assert at(victim.thief_der).get(PROTECTED, headers=bearer(victim.token)).status_code == 401
    assert at(None).get(PROTECTED, headers=bearer(victim.token)).status_code == 401


def test_a_cnf_token_is_enforced_with_the_flag_off_too(victim, monkeypatch):
    monkeypatch.delenv(cb.FLAG, raising=False)
    assert at(victim.der).get(PROTECTED, headers=bearer(victim.token)).status_code == 200
    assert at(victim.thief_der).get(PROTECTED, headers=bearer(victim.token)).status_code == 401


def test_verify_revoke_and_refresh_need_the_bound_certificate(victim):
    h = bearer(victim.token)
    assert at(victim.thief_der).get("/api/v1/auth/verify", headers=h).status_code == 401
    assert at(victim.der).get("/api/v1/auth/verify", headers=h).status_code == 200

    assert victim.stack.submit(victim.rd).accepted            # an SCHR newer than the token
    body = {"token": victim.token}
    assert at(victim.thief_der).post("/api/v1/auth/refresh", json=body).status_code == 401
    ok = at(victim.der).post("/api/v1/auth/refresh", json=body)
    assert ok.status_code == 200
    from jose import jwt
    assert jwt.get_unverified_claims(ok.json()["access_token"])["cnf"] == {
        "x5t#S256": cb.x5t_s256(victim.der)}                   # carried forward

    assert at(victim.thief_der).delete("/api/v1/auth/revoke", headers=h).status_code == 400
    assert at(victim.der).get("/api/v1/auth/verify", headers=h).status_code == 200   # not revoked
    assert at(victim.der).delete("/api/v1/auth/revoke", headers=h).status_code == 200


def test_schr_channel_is_the_device_only_over_its_certificate(victim):
    body = {"device_id": victim.id}
    h = bearer(victim.token)
    assert at(victim.thief_der).post("/api/v1/schr/challenge", json=body, headers=h).status_code == 403
    assert at(victim.der).post("/api/v1/schr/challenge", json=body, headers=h).status_code == 200


def _schr_frame(victim) -> str:
    """A valid SCHR frame on a nonce drawn from the bearer-authenticated pool."""
    r = at(victim.der).post("/api/v1/schr/challenge", json={"device_id": victim.id},
                            headers=bearer(victim.token))
    assert r.status_code == 200
    return victim.stack.frame(victim.rd, nonce=bytes.fromhex(r.json()["nonce"])).hex()


def test_schr_submit_is_authenticated_only_over_the_bound_certificate(victim):
    h = bearer(victim.token)
    # a thief holding the bearer is not the device: the frame is judged on the per-source
    # pool, where the device's nonce is not, so it is refused ...
    assert at(victim.thief_der).post("/api/v1/schr", json={"frame": _schr_frame(victim)},
                                     headers=h).status_code == 400
    # ... and the same request over the device's certificate is accepted (paired)
    assert at(victim.der).post("/api/v1/schr", json={"frame": _schr_frame(victim)},
                               headers=h).status_code == 200


def test_the_live_websocket_needs_the_bound_certificate(victim):
    from starlette.websockets import WebSocketDisconnect
    path = f"/api/v1/monitoring/live/{victim.id}?token={victim.token}"
    with pytest.raises(WebSocketDisconnect) as exc:
        with at(victim.thief_der).websocket_connect(path):
            pass
    assert exc.value.code == 4401
    with at(victim.der).websocket_connect(path) as ws:
        assert ws.receive_json()["type"] == "snapshot"


# =========================== rate limiting and the login pool ==========================
def test_a_stolen_token_does_not_spend_the_victims_rate_bucket(victim):
    key = f"sub:{victim.id}"
    before = len(gw_main._rate_buckets.get(key, ()))
    for _ in range(5):
        assert at(victim.thief_der).get(PROTECTED, headers=bearer(victim.token)).status_code == 401
    assert len(gw_main._rate_buckets.get(key, ())) == before
    assert at(victim.der).get(PROTECTED, headers=bearer(victim.token)).status_code == 200
    assert len(gw_main._rate_buckets.get(key, ())) == before + 1   # the owner's own request counts


def request_with(der: bytes | None, headers=()) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": b"",
                    "headers": list(headers), "client": ("203.0.113.5", 4444),
                    PEER_CERT_KEY: der})


def test_a_stolen_token_does_not_open_the_victims_login_pool(victim):
    h = "Bearer " + victim.token
    assert auth_routes._login_scope(request_with(victim.der), h, victim.id) == ""
    assert auth_routes._login_scope(request_with(victim.thief_der), h, victim.id) == "203.0.113.5"
    assert auth_routes._login_scope(request_with(None), h, victim.id) == "203.0.113.5"


# ================================ identity for logs ====================================
def test_the_logged_identity_is_the_handshake_cn_never_the_header(victim):
    forged = [(b"x-client-cert-cn", b"someone-else")]
    ident = gw_main._client_identity(request_with(victim.der, forged))
    assert ident == victim.id                                 # the certificate's CN
    assert gw_main._client_identity(request_with(None, forged)) == "203.0.113.5"   # not the header
    assert gw_main._client_identity(
        request_with(None, [(b"x-device-id", b"claimed")])) == "claimed"        # a logged claim


# ===================== /ui still works with the flag on (subprocess: import-time flag) =
def test_the_dashboard_shell_is_still_reachable_with_the_flag_on():
    """ZT_TRIAGE_UI is read at import, so this runs a fresh interpreter. The shell is
    public and needs no certificate; the data API behind it still wants a bearer."""
    code = (
        "from fastapi.testclient import TestClient\n"
        "from gateway.api.main import app\n"
        "c = TestClient(app)\n"
        "print(c.get('/ui/triage').status_code, c.get('/api/v1/devices').status_code)\n")
    import os
    env = {**os.environ, "ZT_TRIAGE_UI": "1", cb.FLAG: "1"}
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.stdout.split()[-2:] == ["200", "401"], out.stdout + out.stderr[-500:]


# ===================== mutation controls: ONE wiring site unguarded at a time ==========
def _as_victim(der):
    return lambda conn: der


def test_mutation__middleware_unguarded(victim, monkeypatch):
    assert at(victim.thief_der).get(PROTECTED, headers=bearer(victim.token)).status_code == 401
    monkeypatch.setattr(gw_main, "peer_cert_der", _as_victim(victim.der))
    assert at(victim.thief_der).get(PROTECTED, headers=bearer(victim.token)).status_code == 200


def test_mutation__verify_route_unguarded_while_the_middleware_is_off(victim, monkeypatch):
    """/auth/verify is a public path: the route itself is the guard."""
    h = bearer(victim.token)
    assert at(victim.thief_der).get("/api/v1/auth/verify", headers=h).status_code == 401
    monkeypatch.setattr(auth_routes, "peer_cert_der", _as_victim(victim.der))
    assert at(victim.thief_der).get("/api/v1/auth/verify", headers=h).status_code == 200


def test_mutation__revoke_route_unguarded(victim, monkeypatch):
    h = bearer(victim.token)
    monkeypatch.setattr(auth_routes, "peer_cert_der", _as_victim(victim.der))
    assert at(victim.thief_der).delete("/api/v1/auth/revoke", headers=h).status_code == 200


def test_mutation__schr_channel_unguarded(victim, monkeypatch):
    monkeypatch.setattr(schr_routes, "peer_cert_der", _as_victim(victim.der))
    r = at(victim.thief_der).post("/api/v1/schr/challenge", json={"device_id": victim.id},
                                  headers=bearer(victim.token))
    assert r.status_code == 200


def test_mutation__schr_submit_unguarded(victim, monkeypatch):
    monkeypatch.setattr(schr_routes, "peer_cert_der", _as_victim(victim.der))
    r = at(victim.thief_der).post("/api/v1/schr", json={"frame": _schr_frame(victim)},
                                  headers=bearer(victim.token))
    assert r.status_code == 200


def test_mutation__websocket_unguarded(victim, monkeypatch):
    monkeypatch.setattr(monitoring_routes, "peer_cert_der", _as_victim(victim.der))
    path = f"/api/v1/monitoring/live/{victim.id}?token={victim.token}"
    with at(victim.thief_der).websocket_connect(path) as ws:
        assert ws.receive_json()["type"] == "snapshot"


def test_mutation__login_pool_unguarded(victim, monkeypatch):
    monkeypatch.setattr(auth_routes, "peer_cert_der", _as_victim(victim.der))
    assert auth_routes._login_scope(request_with(victim.thief_der),
                                    "Bearer " + victim.token, victim.id) == ""

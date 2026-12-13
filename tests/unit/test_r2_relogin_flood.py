"""R2 FU2: a device whose token EXPIRES during a login + nonce flood must log in
again and never go stale.

X holds a bearer that has just expired (it can no longer report SCHRs: /schr/challenge
answers 403). While X re-logs in, an attacker floods every lever on the login path
-- /auth/challenge for X, garbage /auth/device attempts for X, /schr/challenge for X,
and plain traffic -- from:

* ``anon``     an unauthenticated client on ANOTHER source address;
* ``device``   a different, validly authenticated device (its own bearer) on another
               source address;
* ``same_src`` an unauthenticated client on X's OWN source address (shared NAT,
               the same host, a co-located process) -- see docs/r2_followups.md
               "same-source attacker". It does NOT hold X's token or PUF.

X must get a new token on its first attempt, report an SCHR, and stay TRUSTED.

Mutation controls (the tests must be able to fail):
* ``shared_login_pool``: unauthenticated login traffic is put in the DEVICE's own
  buckets (nonce pool, attempt counter, global limiter) -- the anon / device flood
  must then lock X out;
* ``no_relogin_channel``: X's expired-but-genuine bearer opens nothing -- the
  same-source flood must then lock X out.
"""
from __future__ import annotations

import time

import pytest

from core.zerotrust.trust_state import TrustState

X_HOST = "198.51.100.20"
ATTACKER_HOST = "203.0.113.9"
OTHER_DEVICE_HOST = "203.0.113.10"


def _from_host(host: str):
    from fastapi.testclient import TestClient
    from gateway.api.main import app

    async def asgi(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "client": (host, 4000)}
        await app(scope, receive, send)
    return TestClient(asgi)


@pytest.fixture
def small_limits(monkeypatch):
    """Limits small enough that the flood below exhausts any bucket it can reach."""
    from gateway.api import main as gw
    monkeypatch.setattr(gw, "RATE_LIMIT_PER_MIN", 30)
    monkeypatch.setattr(gw, "HOST_RATE_LIMIT_PER_MIN", 60)
    gw._rate_buckets.clear()
    yield gw
    gw._rate_buckets.clear()


def _expired_token(stack, device_id: str) -> str:
    """A GENUINE bearer for ``device_id`` (same claims a login mints) whose exp has
    passed: minted with the auth engine's clock 20 minutes in the past."""
    from core.zerotrust import auth_engine as ae
    auth = stack.auth
    real = time.time
    try:
        ae.time.time = lambda: real() - 20 * 60
        tok = auth._generate_jwt(device_id, {"trust_level": "hardware"})
    finally:
        ae.time.time = real
    assert auth.validate_token(tok) is None                    # expired: not a bearer any more
    return tok


def _flood(client, victim: str, headers: dict, rounds: int) -> dict:
    """Every lever on the login path, ``rounds`` times. Returns status counts."""
    seen: dict[int, int] = {}
    garbage = {"device_id": victim, "cert_pem": "x", "puf_nonce": "00" * 16,
               "puf_response": "00" * 16}
    for _ in range(rounds):
        for r in (client.post("/api/v1/auth/challenge", json={"device_id": victim},
                              headers=headers),
                  client.post("/api/v1/auth/device", json=garbage, headers=headers),
                  client.post("/api/v1/schr/challenge", json={"device_id": victim},
                              headers=headers),
                  client.get("/health", headers={**headers, "X-Device-ID": victim})):
            seen[r.status_code] = seen.get(r.status_code, 0) + 1
    return seen


def _relogin_under_flood(kind: str, victim: str, rounds: int = 40) -> dict:
    """The scenario. Returns what X saw and X's trust state afterwards."""
    from tests.r2_support import device_token, gateway_stack
    stack = gateway_stack()
    rd = stack.provision(victim)
    assert stack.submit(rd).accepted                            # X is TRUSTED, reporting
    expired = _expired_token(stack, victim)
    xauth = {"Authorization": f"Bearer {expired}"}
    if kind == "device":
        other = f"{victim}-other"
        att_headers = {"Authorization": f"Bearer {device_token(other)}"}
        att_host = OTHER_DEVICE_HOST
    elif kind == "anon":
        att_headers, att_host = {}, ATTACKER_HOST
    else:                                                       # same_src
        att_headers, att_host = {}, X_HOST
    out: dict = {"kind": kind}
    with _from_host(att_host) as attacker, _from_host(X_HOST) as x:
        # X notices: its bearer no longer opens /schr/challenge (before the flood, so
        # the answer is the expiry and not the flood's 429)
        out["x_schr_with_expired"] = x.post("/api/v1/schr/challenge",
                                            json={"device_id": victim},
                                            headers=xauth).status_code
        out["flood_before"] = _flood(attacker, victim, att_headers, rounds)
        # X logs in again -- while the flood continues between its two steps
        ch = x.post("/api/v1/auth/challenge", json={"device_id": victim}, headers=xauth)
        out["x_challenge"] = ch.status_code
        out["flood_between"] = _flood(attacker, victim, att_headers, rounds // 4)
        if ch.status_code == 200:
            nonce = bytes.fromhex(ch.json()["nonce"])
            lg = x.post("/api/v1/auth/device", headers=xauth, json={
                "device_id": victim, "cert_pem": rd.cert_pem.decode(),
                "puf_nonce": nonce.hex(),
                "puf_response": rd.device.puf_proof(rd.cert_pem, nonce).hex()})
            out["x_login"] = lg.status_code
            if lg.status_code == 200:
                auth = {"Authorization": f"Bearer {lg.json()['access_token']}"}
                r = x.post("/api/v1/schr/challenge", json={"device_id": victim}, headers=auth)
                out["x_schr_challenge"] = r.status_code
                if r.status_code == 200:
                    frame = rd.device.schr_frame(bytes.fromhex(r.json()["nonce"]),
                                                 rd.config_digest, rd.windows)
                    out["x_report"] = x.post("/api/v1/schr", json={"frame": frame.hex()},
                                             headers=auth).json()
    out["x_state"] = stack.trust.state(victim).value
    out["x_reported"] = out.get("x_report") == {"accepted": True}
    out["swept"] = stack.service.sweep()
    out["x_state_after_sweep"] = stack.trust.state(victim).value
    return out


def _assert_x_recovers(out: dict) -> None:
    assert out["x_schr_with_expired"] == 403, out             # the expiry is real
    assert out["x_challenge"] == 200, out
    assert out.get("x_login") == 200, out
    assert out["x_reported"], out
    assert out["x_state_after_sweep"] == TrustState.TRUSTED.value, out


@pytest.mark.parametrize("kind", ["anon", "device", "same_src"])
def test_X_relogs_in_and_never_goes_stale_through_a_login_and_nonce_flood(small_limits, kind):
    out = _relogin_under_flood(kind, f"relog-{kind}")
    assert sum(out["flood_before"].values()) > 0
    _assert_x_recovers(out)


# ----------------------------------------------------------------- mutations
def _shared_login_pool(monkeypatch):
    """MUTATION: unauthenticated login traffic lands in the DEVICE's own buckets."""
    from gateway.api import main as gw
    from gateway.api.routes import auth as auth_route
    monkeypatch.setattr(auth_route, "_source", lambda request: "")
    monkeypatch.setattr(auth_route, "_login_scope", lambda request, authorization, device_id: "",
                        raising=False)
    real = gw._rate_keys

    def keys(request, claims, relogin=None):
        claimed = request.headers.get("X-Device-ID") or ""
        if not claims and request.url.path.startswith("/api/v1/auth/"):
            return [(f"sub:{claimed}", gw.RATE_LIMIT_PER_MIN)]
        return real(request, claims, relogin)
    monkeypatch.setattr(gw, "_rate_keys", keys)


@pytest.mark.parametrize("kind", ["anon", "device"])
def test_mutation__a_login_pool_shared_with_the_device_locks_X_out(small_limits, monkeypatch,
                                                                     kind):
    _shared_login_pool(monkeypatch)
    out = _relogin_under_flood(kind, f"relog-mut-{kind}")
    with pytest.raises(AssertionError):
        _assert_x_recovers(out)


def test_mutation__without_the_relogin_channel_a_same_source_flood_locks_X_out(
        small_limits, monkeypatch):
    from core.zerotrust import auth_engine as ae
    monkeypatch.setattr(ae.AuthEngine, "relogin_claims", lambda self, token, **kw: None,
                        raising=False)
    out = _relogin_under_flood("same_src", "relog-mut-samesrc")
    with pytest.raises(AssertionError):
        _assert_x_recovers(out)

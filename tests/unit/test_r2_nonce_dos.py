"""R2 follow-up 2: nonce issuance must not be a lever against a device.

Who can request a nonce for device X?  ANYONE can ask -- the routes are public --
but a request is answered from a pool chosen by the CHANNEL:

    channel proven to be X (valid bearer, sub == X)  -> pool ``schr``      (X's own)
    anything else                                     -> pool ``schr@<src>`` (the caller's)

so an attacker can only fill pools it already owns. These tests flood the attacker's
pool with every request it can make and show X still reports, never goes stale and is
never quarantined; the CONTROL shows the same flood does evict when both share a pool,
so the test is capable of failing.
"""
from __future__ import annotations

import pytest

from core.zerotrust.nonce_store import NonceRateLimited
from core.zerotrust.trust_state import TrustState

ATTACKER = "203.0.113.66"


def _flood(rig, device_id: str, source: str, n: int = 200) -> tuple[int, int]:
    """Request ``n`` challenges for ``device_id`` from ``source``. Returns
    (issued, rate_limited)."""
    ok = limited = 0
    for _ in range(n):
        try:
            rig.service.challenge(device_id, source)
            ok += 1
        except NonceRateLimited:
            limited += 1
    return ok, limited


def test_flooding_the_attackers_pool_cannot_evict_the_victims_nonce(rig):
    rd = rig.provision("dos-1")
    victim_nonce = rig.service.challenge("dos-1")                 # X's authenticated pool
    ok, limited = _flood(rig, "dos-1", ATTACKER)
    assert ok > 0 and limited > 0                                  # the limiter engaged
    assert rig.nonces.check("dos-1", "schr", victim_nonce) == "ok"
    frame = rd.device.schr_frame(victim_nonce, rd.config_digest, rd.windows)
    assert rig.service.submit(frame, authenticated_device="dos-1").accepted


def test_control__the_same_flood_into_the_SAME_pool_does_evict(rig):
    """If the attacker could reach the victim's pool the lever would be real -- this
    is what the test above would catch on the old code."""
    rd = rig.provision("dos-2")
    victim_nonce = rig.service.challenge("dos-2")
    for _ in range(rig.cfg.nonce_max_outstanding + 1):
        rig.service.challenge("dos-2")                             # same (authenticated) pool
    assert rig.nonces.check("dos-2", "schr", victim_nonce) == "unknown"
    frame = rd.device.schr_frame(victim_nonce, rd.config_digest, rd.windows)
    assert not rig.service.submit(frame, authenticated_device="dos-2").accepted


def test_an_attacker_flooding_for_X_cannot_make_X_stale(rig):
    """The whole attack, on the manual clock: X reports once a second for a minute
    (4 x T_fresh... 12 x T_stale) while the attacker floods every second. X stays
    TRUSTED, no degrade, no quarantine, every record accepted."""
    rd = rig.provision("dos-3")
    for second in range(60):
        _flood(rig, "dos-3", ATTACKER, n=50)
        res = rig.submit(rd, authenticated=True)                   # X: own pool
        assert res.accepted, (second, res.reason)
        rig.clock.advance(1.0)
        assert rig.service.sweep() == []
    assert rig.trust.state("dos-3") is TrustState.TRUSTED
    assert rig.actions == []


def test_a_forged_frame_over_the_attackers_pool_cannot_quarantine_X(rig):
    """The attacker's own channel is unauthenticated: even a record that fails every
    check changes nothing about X."""
    rd = rig.provision("dos-4")
    assert rig.submit(rd).accepted
    junk = rd.device.schr_frame(rig.service.challenge("dos-4", ATTACKER),
                                rd.config_digest, rd.windows)
    forged = junk[:-1] + bytes([junk[-1] ^ 1])
    res = rig.service.submit(forged, authenticated_device=None, source=ATTACKER)
    assert not res.accepted and res.reason == "bad_mac"
    assert rig.trust.state("dos-4") is TrustState.TRUSTED and rig.actions == []


def test_a_nonce_from_one_pool_does_not_satisfy_another_channel(rig):
    rd = rig.provision("dos-5")
    n = rig.service.challenge("dos-5", ATTACKER)
    frame = rd.device.schr_frame(n, rd.config_digest, rd.windows)
    assert rig.service.submit(frame, authenticated_device="dos-5").reason == "nonce_unknown"
    assert rig.service.submit(frame, source="198.51.100.9").reason == "nonce_unknown"
    assert rig.service.submit(frame, source=ATTACKER).accepted     # its own pool


def test_the_issue_rate_limit_is_per_bucket_and_recovers(rig):
    rig.provision("dos-6")
    ok, limited = _flood(rig, "dos-6", ATTACKER, n=100)
    assert ok == 20 and limited == 80
    rig.service.challenge("dos-6")                                  # X's own bucket is untouched
    rig.clock.advance(11.0)
    rig.service.challenge("dos-6", ATTACKER)                        # the window rolled over


@pytest.mark.parametrize("path", ["/api/v1/schr/challenge", "/api/v1/auth/challenge"])
def test_http__flood_for_X_from_an_unauthenticated_client_is_rate_limited(path):
    from fastapi.testclient import TestClient
    from gateway.api.main import app
    from tests.r2_support import gateway_stack
    gateway_stack().provision("dos-http-1")
    with TestClient(app) as c:
        codes = [c.post(path, json={"device_id": "dos-http-1"}).status_code
                 for _ in range(60)]
    assert 429 in codes and codes[0] == 200


def test_http__X_with_a_bearer_reports_through_an_unauthenticated_flood():
    from fastapi.testclient import TestClient
    from gateway.api.main import app
    from tests.r2_support import device_token, gateway_stack
    token = device_token("dos-http-2")
    rd = gateway_stack().devices["dos-http-2"]
    auth = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as c:
        for _ in range(5):
            for _ in range(40):                                     # same source address as X
                c.post("/api/v1/schr/challenge", json={"device_id": "dos-http-2"})
            r = c.post("/api/v1/schr/challenge", json={"device_id": "dos-http-2"}, headers=auth)
            assert r.status_code == 200
            frame = rd.device.schr_frame(bytes.fromhex(r.json()["nonce"]), rd.config_digest,
                                         rd.windows)
            ok = c.post("/api/v1/schr", json={"frame": frame.hex()}, headers=auth)
            assert ok.json() == {"accepted": True}


def test_http__a_forged_X_cn_header_is_not_an_identity():
    """The only 'mTLS identity' the gateway sees is a request header any client can
    set (CERT_OPTIONAL). It must not select the authenticated pool."""
    from fastapi.testclient import TestClient
    from gateway.api.main import app
    from tests.r2_support import gateway_stack
    svc = gateway_stack().service
    gateway_stack().provision("dos-http-3")
    with TestClient(app) as c:
        victim = svc.challenge("dos-http-3")                        # X's authenticated pool
        for _ in range(100):
            c.post("/api/v1/schr/challenge", json={"device_id": "dos-http-3"},
                   headers={"X-Client-Cert-CN": "dos-http-3", "X-Device-ID": "dos-http-3"})
    assert svc.verifier._reg.nonces.check("dos-http-3", "schr", victim) == "ok"

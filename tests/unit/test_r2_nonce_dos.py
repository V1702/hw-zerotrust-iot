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


def test_http__auth_challenge_flood_from_an_unauthenticated_client_is_rate_limited():
    """/auth/challenge is the login step: it cannot require a bearer. It is per-source
    pooled and rate limited per bucket."""
    from fastapi.testclient import TestClient
    from gateway.api.main import app
    from tests.r2_support import gateway_stack
    gateway_stack().provision("dos-http-1")
    with TestClient(app) as c:
        codes = [c.post("/api/v1/auth/challenge", json={"device_id": "dos-http-1"}).status_code
                 for _ in range(60)]
    assert 429 in codes and codes[0] == 200


def test_http__schr_challenge_for_X_is_REFUSED_to_anyone_not_proven_to_be_X():
    """No bearer, a bearer for ANOTHER device, a garbage bearer, a forged CN header:
    every one is refused (403) and not one nonce is issued into any pool."""
    from fastapi.testclient import TestClient
    from gateway.api.main import app
    from tests.r2_support import device_token, gateway_stack
    stack = gateway_stack()
    stack.provision("dos-http-1b")
    other = {"Authorization": f"Bearer {device_token('dos-http-1c')}"}
    cases = [{}, other, {"Authorization": "Bearer not.a.token"},
             {"X-Client-Cert-CN": "dos-http-1b", "X-Device-ID": "dos-http-1b"}]
    before = dict(stack.registry.nonces._live)
    with TestClient(app) as c:
        for hdr in cases:
            for _ in range(30):
                r = c.post("/api/v1/schr/challenge", json={"device_id": "dos-http-1b"},
                           headers=hdr)
                assert r.status_code == 403, (hdr, r.status_code)
    assert not [k for k in stack.registry.nonces._live
                if k[0] == "dos-http-1b" and k[1].startswith("schr") and k not in before]
    assert not [k for k in stack.registry.nonces._issued
                if k[0] == "dos-http-1b" and k[1].startswith("schr")]


def test_a_refused_flood_never_reaches_the_HSM_RNG(rig):
    """The rate limit sits BEFORE the HSM RNG call: 1000 requests past the limit cost
    the HSM exactly ``rate_max`` calls."""
    calls = []
    real = rig.nonces._rng
    rig.nonces._rng = lambda n: (calls.append(n), real(n))[1]
    rig.provision("dos-rng")
    base = len(calls)
    _flood(rig, "dos-rng", ATTACKER, n=1000)
    assert len(calls) - base == rig.nonces._rate_max


def test_http__a_DEGRADED_device_with_an_old_token_recovers_by_logging_in_again():
    """The price of refusing foreign requests: a device whose bearer no longer
    validates cannot ask for an SCHR nonce. It must still be able to get back."""
    from fastapi.testclient import TestClient
    from gateway.api.main import app
    from tests.r2_support import gateway_stack, http_login
    stack = gateway_stack()
    rd = stack.provision("dos-http-4")
    with TestClient(app) as c:
        assert c.post("/api/v1/schr/challenge", json={"device_id": "dos-http-4"},
                      headers={"Authorization": "Bearer expired.or.garbage"}).status_code == 403
        login = http_login(c, stack, rd)                     # login needs no bearer
        assert login.status_code == 200
        auth = {"Authorization": f"Bearer {login.json()['access_token']}"}
        r = c.post("/api/v1/schr/challenge", json={"device_id": "dos-http-4"}, headers=auth)
        assert r.status_code == 200
        frame = rd.device.schr_frame(bytes.fromhex(r.json()["nonce"]), rd.config_digest,
                                     rd.windows)
        assert c.post("/api/v1/schr", json={"frame": frame.hex()}, headers=auth).json() ==             {"accepted": True}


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


# ---------------------------------------------------------------------------
# the gateway's GLOBAL rate limiter keyed on a header the caller chooses
# (found by the live flood campaign, deployment/r2/nonce_flood_e2e.py: forged
# ``X-Device-ID: <victim>`` from two other hosts spent the victim's 1000/min bucket;
# the victim got 429 on every request and was quarantined)
# ---------------------------------------------------------------------------
def _from_host(host: str):
    """A TestClient whose requests arrive from ``host`` (this Starlette has no
    ``client=`` argument): the ASGI scope's ``client`` is set by a thin wrapper."""
    from fastapi.testclient import TestClient
    from gateway.api.main import app

    async def asgi(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "client": (host, 4000)}
        await app(scope, receive, send)
    return TestClient(asgi)


def _header_only_keys(request, claims, relogin=None):
    """The OLD key: whatever identity header the caller sent, else its host."""
    from gateway.api import main as gw
    return [(gw._client_identity(request), gw.RATE_LIMIT_PER_MIN)]


def _flood_scenario(victim: str, *, n: int = 15):
    """A forged-header flood from another host while the victim, holding a bearer and
    sending its normal ``X-Device-ID``, keeps asking. Returns (flood 429s, victim statuses)."""
    from tests.r2_support import device_token
    token = device_token(victim)
    forged = {"X-Device-ID": victim, "X-Client-Cert-CN": victim}
    mine = {"Authorization": f"Bearer {token}", "X-Device-ID": victim}
    flood_429, victim_codes = 0, []
    with _from_host("203.0.113.9") as attacker, _from_host("198.51.100.20") as device:
        for _ in range(n):                    # the victim stays inside its own 20/min ...
            for _ in range(15):               # ... the attacker sends 15x that, from another
                                              # host: 225 > its source pool's 200 (A-R2-6)
                flood_429 += attacker.get("/health", headers=forged).status_code == 429
            victim_codes.append(device.get("/api/v1/devices", headers=mine).status_code)
    return flood_429, victim_codes


@pytest.fixture
def small_limits(monkeypatch):
    from gateway.api import main as gw
    monkeypatch.setattr(gw, "RATE_LIMIT_PER_MIN", 20)
    monkeypatch.setattr(gw, "HOST_RATE_LIMIT_PER_MIN", 200)
    gw._rate_buckets.clear()
    yield gw
    gw._rate_buckets.clear()


def test_http__a_forged_identity_header_from_another_host_cannot_spend_a_devices_budget(small_limits):
    flood_429, victim = _flood_scenario("dos-rl-1")
    assert flood_429 > 0                                  # the flood itself is limited ...
    assert 429 not in victim and set(victim) == {200}     # ... and the victim never is


def test_http__control__with_the_old_header_only_key_the_same_flood_starves_the_device(
        small_limits, monkeypatch):
    """Mutation control: put the old key back and the SAME scenario must hurt the victim,
    otherwise the test above could not have failed."""
    monkeypatch.setattr(small_limits, "_rate_keys", _header_only_keys)
    _, victim = _flood_scenario("dos-rl-2")
    assert 429 in victim


def test_http__rotating_the_claimed_id_buys_nothing_and_cannot_grow_the_table(small_limits):
    with _from_host("203.0.113.77") as c:
        codes = [c.get("/health", headers={"X-Device-ID": f"rot-{i}"}).status_code
                 for i in range(1000)]
    assert codes.count(200) == small_limits.HOST_RATE_LIMIT_PER_MIN     # the per-host cap
    assert codes.count(429) == 1000 - small_limits.HOST_RATE_LIMIT_PER_MIN
    mine = [k for k in small_limits._rate_buckets if "203.0.113.77" in k]
    assert len(mine) <= small_limits.HOST_RATE_LIMIT_PER_MIN + 1        # bounded, not 1000


def test_http__a_refused_request_spends_nobody_elses_budget(small_limits):
    """A-R2-6: an unauthenticated source has ONE pool, whatever identity it claims
    (the claimed id no longer opens a second one -- it was a key the caller chose).
    Once it is full, the source is refused, the refusals are not counted, and nobody
    else -- another source, or a device with a bearer on the SAME source -- loses
    anything."""
    from tests.r2_support import device_token
    bearer = {"Authorization": f"Bearer {device_token('dos-rl-refused')}"}
    gw = small_limits
    with _from_host("203.0.113.88") as c, _from_host("203.0.113.89") as other:
        for _ in range(gw.HOST_RATE_LIMIT_PER_MIN):
            assert c.get("/health", headers={"X-Device-ID": "a"}).status_code == 200
        assert c.get("/health", headers={"X-Device-ID": "a"}).status_code == 429
        assert c.get("/health", headers={"X-Device-ID": "b"}).status_code == 429  # no 2nd pool
        assert len(gw._rate_buckets["unauth:203.0.113.88"]) == gw.HOST_RATE_LIMIT_PER_MIN
        assert other.get("/health", headers={"X-Device-ID": "a"}).status_code == 200
        assert c.get("/api/v1/devices", headers=bearer).status_code == 200      # same host

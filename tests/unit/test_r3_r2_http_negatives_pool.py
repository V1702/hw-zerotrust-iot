"""R3 step 3b: the R2 HTTP-leg negatives, re-run on the CORRECT nonce pool.

The wrong-nonce-pool bug (fixed for g_latency in 1e76974): an unauthenticated
POST /api/v1/schr draws its nonce from the pool of its source address
(``schr@testclient`` under TestClient), but the R2 harness built every frame with
a nonce from the authenticated pool ``schr``. The HTTP leg of each negative
(``run_schr_case`` -> ``ctx.http_submit``) only asserted ``400 {"accepted": false}``
-- which the body is for EVERY reason -- so any negative whose real check sits
AFTER the nonce step (verifier order: parse, enrolled, MAC, nonce, config, digest,
counter) was rejected on the HTTP leg as ``nonce_unknown``, never by its own check.

Exposed (HTTP leg could not reach its check): N01 nonce_reused, N04
feature_digest_mismatch, N05 nonce_expired, N06 nonce_reused, N07
counter_rollback, N11 config_unregistered.  Not exposed (rejected before the
nonce step, same reason in either pool): N02/N03/N09 bad_mac, N08/N10
unknown_device, N13/N13b/N14/N15 parse; g_trust's anonymous MAC-flip post;
test_r2_schr's anonymous parse-failure posts.  g_hsm_unavailable's HTTP leg is
re-run here too (its reason was never asserted).

Each case is re-run over HTTP with the nonce issued into the HTTP source's pool and
the SPECIFIC audit-log reason asserted. The control re-runs the exposed cases on
the old (wrong) pool and shows they come back ``nonce_unknown`` -- the bug the
original HTTP leg could not see.
"""
from __future__ import annotations

import types

import pytest
from fastapi.testclient import TestClient

from deployment.r2 import r2_cases as RC

HTTP_POOL = "testclient"            # TestClient's request.client.host
EXPOSED = {"N01", "N04", "N05", "N06", "N07", "N11"}


class _Svc:
    """The SchrService, with challenge/submit defaulting to ``pool``."""

    def __init__(self, svc, pool):
        self._svc, self._pool, self.cfg = svc, pool, svc.cfg

    def challenge(self, device_id, source=None):
        return self._svc.challenge(device_id, self._pool if source is None else source)

    def submit(self, frame, authenticated_device=None, source=None):
        return self._svc.submit(frame, authenticated_device,
                                self._pool if source is None else source)


class _Ctx:
    """What the r2_cases builders read from the harness Ctx, on the gateway
    singletons (sim HSM, SQLite) instead of the R2 container."""

    def __init__(self, stack, pool, tag):
        self.stack, self.tag, self.cfg = stack, tag, stack.cfg
        self.svc = _Svc(stack.service, pool)
        self.gw = types.SimpleNamespace(puf=stack.registry, r2store=stack.store)

    def device(self, device_id, *, track=False):
        rd = self.stack.provision(device_id)
        if not track:
            self.stack.service.untrack(device_id)
        return rd

    def frame(self, rd, **kw):
        if kw.get("nonce") is None:              # not setdefault: issuing prunes expired nonces
            kw["nonce"] = self.svc.challenge(rd.device_id)
        return self.stack.frame(rd, **kw)


@pytest.fixture(scope="module")
def http():
    from gateway.api.main import app
    from tests.r2_support import gateway_stack
    stack = gateway_stack()
    with TestClient(app) as c:
        yield stack, c


def _post_reason(stack, client, frame, device_id):
    last = stack.store.audit_rows(None, limit=1)
    since = last[0]["id"] if last else 0
    r = client.post("/api/v1/schr", json={"frame": frame.hex()})
    rows = stack.store.audit_rows(None, limit=5, since_id=since)
    assert r.status_code == 400 and r.json() == {"accepted": False}
    assert len(rows) == 1, rows                     # exactly the row this POST wrote
    return rows[0]["reason"]


@pytest.mark.parametrize("case", RC.SCHR_CASES, ids=lambda c: c.id)
def test_http_leg_rejects_for_its_own_reason_on_the_correct_pool(http, case):
    stack, client = http
    frame, dev = case.build(_Ctx(stack, HTTP_POOL, f"r3pool-{case.id.lower()}"))
    assert _post_reason(stack, client, frame, dev) == case.expect_reason


@pytest.mark.parametrize("case", [c for c in RC.SCHR_CASES if c.id in EXPOSED],
                         ids=lambda c: c.id)
def test_control__on_the_old_pool_the_http_leg_says_nonce_unknown(http, case):
    stack, client = http
    frame, dev = case.build(_Ctx(stack, "", f"r3old-{case.id.lower()}"))
    assert _post_reason(stack, client, frame, dev) == "nonce_unknown"


def test_anonymous_mac_flip_is_bad_mac_and_does_not_quarantine(http):
    """g_trust's anonymous post, with its reason asserted."""
    stack, client = http
    ctx = _Ctx(stack, HTTP_POOL, "r3pool-authch")
    rd = ctx.device("r3pool-authch")
    bad = bytearray(ctx.frame(rd)); bad[-1] ^= 1
    assert _post_reason(stack, client, bytes(bad), rd.device_id) == "bad_mac"


def test_hsm_down_http_leg_is_hsm_unavailable(http):
    """g_hsm_unavailable's HTTP post, valid frame on the correct pool."""
    from gateway.api.dependencies import get_key_manager
    stack, client = http
    ctx = _Ctx(stack, HTTP_POOL, "r3pool-hsm")
    rd = ctx.device("r3pool-hsm")
    frame = ctx.frame(rd)
    hsm = get_key_manager().hsm
    hsm.disconnect()
    try:
        reason = _post_reason(stack, client, frame, rd.device_id)
    finally:
        hsm.connect()
    assert reason == "hsm_unavailable"

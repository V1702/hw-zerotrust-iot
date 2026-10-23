"""The R3 hw harness paces nonce issuance to the PRODUCTION limit (20 per 10 s) instead of lifting
it: 200 back-to-back issues through Verifier.issue never trip NonceRateLimited (fake time)."""
import types

from core.zerotrust.nonce_store import ISSUE_RATE_MAX, NonceRateLimited, NonceStore
from vlsi.r3.host import sim_verify


def test_paced_issue_never_hits_the_production_limit(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(sim_verify.time, "monotonic", lambda: t[0])
    monkeypatch.setattr(sim_verify.time, "sleep", lambda d: t.__setitem__(0, t[0] + max(0.0, d)))
    store = NonceStore(lambda n: b"\0" * n, 60.0, clock=lambda: t[0])
    v = types.SimpleNamespace(device_id="d", verifier=types.SimpleNamespace(
        issue_nonce=lambda d: store.issue(d, "schr")))
    for _ in range(200):
        sim_verify.Verifier.issue(v)
        t[0] += 0.001
    assert t[0] - 1000.0 > 80                   # it waited: ~2 issues per second


def test_the_limit_itself_is_unchanged():
    t = [0.0]
    store = NonceStore(lambda n: b"\0" * n, 60.0, clock=lambda: t[0])
    for _ in range(ISSUE_RATE_MAX):
        store.issue("d", "schr")
    try:
        store.issue("d", "schr")
    except NonceRateLimited:
        return
    raise AssertionError("the 21st issue inside the window was not refused")

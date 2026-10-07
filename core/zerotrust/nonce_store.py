"""Single-use, per-device, expiring challenges (R2).

A challenge is 128 random bits drawn from the HSM's RNG, issued to ONE device
for ONE purpose, usable once, and dead after a TTL measured on the VERIFIER'S
monotonic clock. A device-supplied timestamp is never read: it would let a
device -- or whoever holds its key -- choose how fresh it looks.

Purposes keep a challenge issued for an SCHR from satisfying an authentication
and vice versa (the MACs are domain-separated as well; this is the second lock).

Bounded: at most ``max_outstanding`` live challenges per device, oldest evicted,
so a client that asks for nonces and never answers cannot grow memory.
In memory ON PURPOSE: a gateway restart forgets every nonce, and an unknown
nonce is rejected -- the failure is closed, and devices simply ask again.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict

from core.zerotrust.key_hierarchy import NONCE_LEN

PURPOSES = ("auth", "schr", "enrol")

# A purpose may carry a SCOPE: ``"schr"`` is the pool a channel authenticated as the
# device draws from; ``"schr@<source>"`` is a pool private to one unauthenticated
# source. Pools are separate buckets, so nobody can evict a nonce from a pool they
# cannot reach (the nonce-issuance DoS lever, R2 follow-up 2).
SCOPE_SEP = "@"

# Issuance rate limit PER BUCKET (device, purpose, scope). Not in the frozen
# config/r2_schema.yaml: it changes no wire format and no verifier verdict.
ISSUE_RATE_MAX = 20
ISSUE_RATE_WINDOW_S = 10.0
_MAX_BUCKETS = 4096


class NonceRateLimited(Exception):
    """Too many nonce requests for one bucket inside the window."""


def scoped(purpose: str, source: str | None) -> str:
    """``purpose`` for an authenticated channel (``source`` None / empty is only
    valid there); ``purpose@source`` for an unauthenticated one."""
    return purpose if not source else f"{purpose}{SCOPE_SEP}{source}"


class NonceStore:
    def __init__(self, rng, ttl_s: float, max_outstanding: int = 4,
                 clock=time.monotonic, rate_max: int = ISSUE_RATE_MAX,
                 rate_window_s: float = ISSUE_RATE_WINDOW_S):
        """``rng`` is a callable ``n -> bytes`` (``HSMInterface.get_random``)."""
        self._rng = rng
        self.ttl_s = float(ttl_s)
        self.max_outstanding = int(max_outstanding)
        self._clock = clock
        self._rate_max = int(rate_max)
        self._rate_window_s = float(rate_window_s)
        self._lock = threading.Lock()
        # (device_id, purpose[@scope]) -> OrderedDict[nonce -> issued_at_monotonic]
        self._live: dict[tuple[str, str], OrderedDict[bytes, float]] = {}
        # (device_id, purpose[@scope]) -> recent issue times, for the rate limit
        self._issued: dict[tuple[str, str], list[float]] = {}
        # recently CONSUMED nonces, bounded: only so a rejection can say
        # "reused" rather than "unknown" in the audit log
        self._used: OrderedDict[tuple[str, str, bytes], None] = OrderedDict()
        self._used_max = 8192

    def issue(self, device_id: str, purpose: str) -> bytes:
        if purpose.split(SCOPE_SEP, 1)[0] not in PURPOSES:
            raise ValueError(f"unknown nonce purpose {purpose!r}")
        now = self._clock()
        key = (device_id, purpose)
        # the rate limit comes BEFORE the HSM RNG call: a refused request must cost
        # the HSM nothing, or a flood still queues behind (and slows) honest requests
        with self._lock:
            recent = [t for t in self._issued.get(key, ()) if now - t <= self._rate_window_s]
            if len(recent) >= self._rate_max:
                self._issued[key] = recent
                raise NonceRateLimited(f"{device_id}/{purpose}")
            recent.append(now)
            self._issued[key] = recent
            if len(self._live) + len(self._issued) > 2 * _MAX_BUCKETS:
                self._prune(now)
        nonce = self._rng(NONCE_LEN)
        if len(nonce) != NONCE_LEN:
            raise RuntimeError("RNG returned the wrong number of bytes")
        with self._lock:
            bucket = self._live.setdefault(key, OrderedDict())
            for n in [n for n, t in bucket.items() if now - t > self.ttl_s]:
                del bucket[n]
            bucket[nonce] = now
            while len(bucket) > self.max_outstanding:
                bucket.popitem(last=False)
        return nonce

    def _prune(self, now: float) -> None:
        """Forget buckets that hold nothing live and no recent issue (lock held)."""
        for k in [k for k, b in self._live.items()
                  if not any(now - t <= self.ttl_s for t in b.values())]:
            del self._live[k]
        for k in [k for k, ts in self._issued.items()
                  if not ts or now - ts[-1] > self._rate_window_s]:
            del self._issued[k]

    def check(self, device_id: str, purpose: str, nonce: bytes) -> str:
        """``"ok"`` | ``"unknown"`` (never issued to this device / purpose, or
        forgotten) | ``"used"`` (consumed) | ``"expired"``. Does NOT consume."""
        with self._lock:
            return self._check(device_id, purpose, nonce)

    def _check(self, device_id: str, purpose: str, nonce: bytes) -> str:
        issued = self._live.get((device_id, purpose), {}).get(nonce)
        if issued is None:
            return "used" if (device_id, purpose, nonce) in self._used else "unknown"
        return "ok" if self._clock() - issued <= self.ttl_s else "expired"

    def consume(self, device_id: str, purpose: str, nonce: bytes) -> bool:
        """Atomically mark the nonce used. True iff it was live and unexpired."""
        with self._lock:
            if self._check(device_id, purpose, nonce) != "ok":
                return False
            del self._live[(device_id, purpose)][nonce]
            self._used[(device_id, purpose, nonce)] = None
            while len(self._used) > self._used_max:
                self._used.popitem(last=False)
            return True

    def outstanding(self, device_id: str, purpose: str) -> int:
        with self._lock:
            return len(self._live.get((device_id, purpose), {}))

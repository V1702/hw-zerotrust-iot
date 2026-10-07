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


class NonceStore:
    def __init__(self, rng, ttl_s: float, max_outstanding: int = 4,
                 clock=time.monotonic):
        """``rng`` is a callable ``n -> bytes`` (``HSMInterface.get_random``)."""
        self._rng = rng
        self.ttl_s = float(ttl_s)
        self.max_outstanding = int(max_outstanding)
        self._clock = clock
        self._lock = threading.Lock()
        # (device_id, purpose) -> OrderedDict[nonce -> issued_at_monotonic]
        self._live: dict[tuple[str, str], OrderedDict[bytes, float]] = {}
        # recently CONSUMED nonces, bounded: only so a rejection can say
        # "reused" rather than "unknown" in the audit log
        self._used: OrderedDict[tuple[str, str, bytes], None] = OrderedDict()
        self._used_max = 8192

    def issue(self, device_id: str, purpose: str) -> bytes:
        if purpose not in PURPOSES:
            raise ValueError(f"unknown nonce purpose {purpose!r}")
        nonce = self._rng(NONCE_LEN)
        if len(nonce) != NONCE_LEN:
            raise RuntimeError("RNG returned the wrong number of bytes")
        now = self._clock()
        with self._lock:
            bucket = self._live.setdefault((device_id, purpose), OrderedDict())
            for n in [n for n, t in bucket.items() if now - t > self.ttl_s]:
                del bucket[n]
            bucket[nonce] = now
            while len(bucket) > self.max_outstanding:
                bucket.popitem(last=False)
        return nonce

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

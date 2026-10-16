"""The R2 verifier, in-process, for R3 frames: the SAME SchrVerifier code path (parse -> device/
key + version pin -> CMAC -> nonce -> config_digest -> feature_digest -> atomic counter CAS).

Backends are recorded with every result: the HSM is the `sim` (software PKCS#11-shaped) backend
and the store is SQLite unless a PostgreSQL DSN is given (the R2 container's real token +
PostgreSQL are not reachable from the Windows host where the board is attached). The verifier
LOGIC is the production code; only the key store and the database engine differ.
"""
from __future__ import annotations

import time

from core.hsm.hsm_interface import HSMInterface
from core.zerotrust import schr, schr_v2
from core.zerotrust.nonce_store import NonceStore
from core.zerotrust.puf_registry import PufRegistry
from core.zerotrust.r2_store import R2Store
from vlsi.r3.host import r3_ref, sim_profile


class OffsetClock:
    """time.monotonic() + an offset the stale-nonce test advances (the verifier's own clock)."""

    def __init__(self):
        self.offset = 0.0

    def __call__(self) -> float:
        return time.monotonic() + self.offset


class Verifier:
    def __init__(self, device_id: str = sim_profile.DEVICE_ID, response: bytes | None = None,
                 dsn: str | None = None):
        self.cfg = schr.load_config()
        self.clock = OffsetClock()
        self.hsm = HSMInterface("", "r3-verifier", "1234", backend="sim")
        self.hsm.connect()
        self.store = R2Store(dsn=dsn)
        self.nonces = NonceStore(self.hsm.get_random, self.cfg.nonce_ttl_s,
                                 self.cfg.nonce_max_outstanding, clock=self.clock)
        self.registry = PufRegistry(self.hsm, self.store, self.nonces)
        self.verifier = schr.SchrVerifier(self.cfg, self.registry, self.store, clock=self.clock)
        self.device_id = device_id
        self.response = response if response is not None else sim_profile.response()
        self.keys = r3_ref.derive(self.response, device_id)
        self.registry.enrol_hardware(device_id, r3_ref.fingerprint(self.response, device_id),
                                     {"schr_v2": self.keys["schr_v2"], "r3_ctl": self.keys["r3_ctl"]})
        self.backends = {"hsm": self.hsm.backend, "store": self.store.backend}

    def issue(self) -> bytes:
        return self.verifier.issue_nonce(self.device_id)

    def register(self, config_digest: bytes) -> None:
        self.store.register_config(self.device_id, config_digest.hex())

    def verify(self, frame: bytes) -> schr.SchrResult:
        return self.verifier.verify(frame)

    # ------------------------------------------------------------------ sim stage
    def check_sim(self, result: dict) -> dict:
        """The sim's three frames: each accepted; then every rejection case on copies."""
        self.register(bytes.fromhex(result["calib"]["config_digest"]))
        frames = [bytes.fromhex(f) for f in result["frames"]]
        acc = [self.verify(f) for f in frames]
        out = {"backends": self.backends,
               "accepted": [r.reason for r in acc],
               "fields": [{"counter": r.record.counter, "det": r.record.detection_state,
                           "ctl": r.record.controller_state,
                           "bins": schr_v2.decode_features(self.verifier.cfg_v2, r.record.stats_raw)}
                          if r.record else None for r in acc]}
        neg = {}
        neg["replay"] = self.verify(frames[0]).reason
        b = bytearray(frames[2]); b[-1] ^= 1
        neg["bad_mac"] = self.verify(bytes(b)).reason
        b = bytearray(frames[2]); b[30] ^= 1
        neg["payload_flip"] = self.verify(bytes(b)).reason
        neg["as_v1"] = self.verify(b"\x01" + frames[2][1:]).reason
        neg["truncated"] = self.verify(frames[2][:-1]).reason
        out["negatives"] = neg
        ok = all(r.accepted for r in acc) and not any(v == "accepted" for v in neg.values())
        out["summary"] = {"accepted": sum(r.accepted for r in acc), "of": len(acc),
                          "negatives_rejected": sum(v != "accepted" for v in neg.values()),
                          "negatives": len(neg)}
        out["pass"] = bool(ok and len(acc) == 3)
        return out

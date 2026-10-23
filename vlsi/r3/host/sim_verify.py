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
from core.zerotrust.nonce_store import ISSUE_RATE_MAX, ISSUE_RATE_WINDOW_S, NonceStore
from core.zerotrust.puf_registry import PufRegistry
from core.zerotrust.r2_store import R2Store
from vlsi.r3.host import r3_ref, sim_profile


class OffsetClock:
    """time.monotonic() + an offset the stale-nonce test advances (the verifier's own clock)."""

    def __init__(self):
        self.offset = 0.0

    def __call__(self) -> float:
        return time.monotonic() + self.offset


class VirtualClock:
    """RTL-SIM ONLY. The verifier's clock = time.monotonic() when the nonces were issued + the
    SIMULATED device time of the frame being checked (`device_s`), so a frame is judged at the
    moment the device produced it, not after the simulator's wall-clock runtime. Functional
    freshness only; real-time freshness is MEASURED-HW. Never built by core/ or gateway/
    (guard + mutation control: tests/unit/test_r3_virtual_clock.py)."""

    def __init__(self):
        self.anchor = time.monotonic()
        self.device_s = 0.0

    def __call__(self) -> float:
        return self.anchor + self.device_s


class Verifier:
    def __init__(self, device_id: str = sim_profile.DEVICE_ID, response: bytes | None = None,
                 dsn: str | None = None, clock=None):
        self.cfg = schr.load_config()
        self.clock = clock if clock is not None else OffsetClock()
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
                                     {k: self.keys[k] for k in ("schr_v3_mac", "schr_v3_enc", "r3_ctl")})
        self.backends = {"hsm": self.hsm.backend, "store": self.store.backend}

    def issue(self) -> bytes:
        # the harness PACES itself to the production issuance limit (20 per 10 s): it waits, the
        # limit is never lifted. Wall clock: the RTL-SIM VirtualClock does not advance in a sleep.
        now = time.monotonic()
        self._issued = [t for t in getattr(self, "_issued", []) if now - t < ISSUE_RATE_WINDOW_S + 0.1]
        if len(self._issued) >= ISSUE_RATE_MAX:
            time.sleep(self._issued[0] + ISSUE_RATE_WINDOW_S + 0.1 - now)
            self._issued = self._issued[1:]
        self._issued.append(time.monotonic())
        return self.verifier.issue_nonce(self.device_id)

    def register(self, config_digest: bytes) -> None:
        self.store.register_config(self.device_id, config_digest.hex())

    def verify(self, frame: bytes) -> schr.SchrResult:
        return self.verifier.verify(frame)

    def _as_v2_reason(self, f: bytes) -> str:
        """A v3 frame relabelled v2: the v2 codec reads det/sev from ciphertext bytes 112..113,
        so it is bad_enum unless the keystream happens to give valid values; then the v3 pin."""
        det, sev = f[4 + f[3] + 8 + 16 + 32 + 10 + 112:][:2]
        ok = det in self.cfg.detection_states and sev in self.cfg.severities
        return "version_not_allowed" if ok else "bad_enum"

    # ------------------------------------------------------------------ sim stage
    def check_sim(self, result: dict) -> dict:
        """The sim's three frames: each accepted; then every rejection case on copies."""
        self.register(bytes.fromhex(result["calib"]["config_digest"]))
        frames = [bytes.fromhex(f) for f in result["frames"]]
        virt = isinstance(self.clock, VirtualClock)
        t_s = [t * 1e-9 for t in result.get("frame_t_ns", [])] if virt else []
        if virt and len(t_s) != len(frames):
            raise ValueError("virtual clock needs one frame_t_ns per frame")
        late = None
        if virt:    # negative control FIRST (an expired check does not consume the nonce)
            self.clock.device_s = t_s[0] + self.cfg.nonce_ttl_s + 1.0
            late = self.verify(frames[0]).reason
        acc = []
        for i, f in enumerate(frames):
            if virt:
                self.clock.device_s = t_s[i]
            acc.append(self.verify(f))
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
        b = bytearray(frames[2]); b[4 + len(self.device_id) + 8 + 16 + 32 + 10 + 5] ^= 1
        neg["ciphertext_flip"] = self.verify(bytes(b)).reason
        as_v2 = b"\x02" + frames[2][1:]
        neg["as_v2"] = self.verify(as_v2).reason
        neg["as_v1"] = self.verify(b"\x01" + frames[2][1:]).reason
        neg["truncated"] = self.verify(frames[2][:-1]).reason
        out["negatives"] = neg
        # each bad copy must be rejected for ITS reason, not just rejected
        want = {"replay": "nonce_reused", "bad_mac": "bad_mac", "payload_flip": "bad_mac",
                "ciphertext_flip": "bad_mac", "as_v2": self._as_v2_reason(as_v2),
                "as_v1": "length_mismatch", "truncated": "length_mismatch"}
        ok = all(r.accepted for r in acc) and neg == want
        if virt:
            out["late_frame"] = late          # simulated delay > TTL
            ok = ok and late == "nonce_expired"
        out["summary"] = {"accepted": sum(r.accepted for r in acc), "of": len(acc),
                          "negatives_rejected": sum(v != "accepted" for v in neg.values()),
                          "negatives_specific": sum(neg.get(k) == v for k, v in want.items()),
                          "negatives": len(neg), "late_frame": late,
                          "clock": "virtual (RTL-SIM functional freshness)" if virt else "real"}
        out["pass"] = bool(ok and len(acc) == 3)
        return out

"""PUF (Physically Unclonable Function) enrollment and verification simulator."""
from __future__ import annotations
import hmac
import hashlib
import secrets
import numpy as np
from loguru import logger


class PUFEngine:
    """
    Simulates an SRAM PUF for device fingerprinting.
    Challenge-response pairs are derived from device-unique seed +
    Gaussian noise model (hamming distance ~10% between devices).
    """

    CHALLENGE_SIZE = 128
    RESPONSE_SIZE = 256
    ENROLLMENT_ROUNDS = 10
    HAMMING_THRESHOLD = 0.10

    def __init__(self, device_id: str, device_seed: bytes | None = None):
        self.device_id = device_id
        self._seed = device_seed or hashlib.sha256(device_id.encode()).digest()
        self._crp_db: dict[bytes, bytes] = {}

    def _generate_response(self, challenge: bytes) -> bytes:
        """Deterministic response with bounded noise (models SRAM startup pattern)."""
        rng = np.random.default_rng(
            seed=int.from_bytes(hmac.new(self._seed, challenge, "sha256").digest(), "big") % (2**32)
        )
        bits = rng.integers(0, 2, size=self.RESPONSE_SIZE, dtype=np.uint8)
        # Pack bits into bytes
        response = np.packbits(bits).tobytes()
        return response

    def enroll(self, num_challenges: int | None = None) -> dict[str, int]:
        rounds = num_challenges or self.ENROLLMENT_ROUNDS
        for _ in range(rounds):
            challenge = secrets.token_bytes(self.CHALLENGE_SIZE // 8)
            responses = [self._generate_response(challenge) for _ in range(3)]
            # Majority vote across 3 readings for reliability
            majority = bytes(
                max(set(b), key=lambda x: [r[i] for r in responses].count(x))
                for i, b in enumerate(responses[0])
            )
            self._crp_db[challenge] = majority
        logger.info(f"PUF enrolled {rounds} CRPs for device {self.device_id}")
        return {"device_id": self.device_id, "crp_count": len(self._crp_db)}

    def verify(self, challenge: bytes, response: bytes) -> bool:
        enrolled = self._crp_db.get(challenge)
        if enrolled is None:
            logger.warning(f"Unknown challenge for device {self.device_id}")
            return False
        hd = self._hamming_distance(enrolled, response)
        ok = hd <= self.HAMMING_THRESHOLD
        if not ok:
            logger.warning(f"PUF verify FAIL: device={self.device_id} hd={hd:.3f}")
        return ok

    @staticmethod
    def _hamming_distance(a: bytes, b: bytes) -> float:
        if len(a) != len(b):
            return 1.0
        diffs = sum(bin(x ^ y).count("1") for x, y in zip(a, b))
        return diffs / (len(a) * 8)

    def get_fresh_challenge(self) -> bytes:
        return secrets.choice(list(self._crp_db.keys())) if self._crp_db else secrets.token_bytes(16)

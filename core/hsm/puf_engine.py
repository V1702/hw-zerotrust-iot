"""Physical Unclonable Function (PUF) engine — SRAM-startup simulation.

**MEASUREMENT MODEL ONLY. NOT the authentication path (R2).** This engine exists to
reproduce the Phase-2 quality metrics (uniqueness / reliability / uniformity). Its
default silicon seed is DERIVED FROM THE DEVICE ID (``SHA-256("ZTIOT-PUF::" + id)``),
so anyone who knows an id can compute every response -- fine for a metrics model,
fatal for authentication. Device authentication and attestation use
``hw_sim/sram_puf.py`` (a random per-chip seed that never leaves the chip) and
``core/zerotrust/puf_registry.py`` (AES-CMAC proofs under HKDF keys held in the HSM
token). Nothing in ``core/zerotrust`` or ``gateway`` imports this module.

Models an SRAM PUF used for device fingerprinting and challenge-response
authentication. Each device has a unique, deterministic "golden" response per
challenge (derived from a device-unique seed). Physical reads add Gaussian
startup noise (~a few % bit flips); a fuzzy extractor (secure-sketch + privacy
amplification) recovers a stable key from the noisy bits.

Quality targets (see verify_phase2.py):
  * Uniqueness  > 49%  (inter-device Hamming distance)
  * Reliability > 95%  (intra-device repeatability)
  * Uniformity  ~ 50%  (bit balance)
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

import numpy as np
from loguru import logger


class PUFEngine:
    CHALLENGE_SIZE = 128         # bits
    RESPONSE_SIZE = 256          # bits
    FINGERPRINT_BITS = 256
    ENROLLMENT_ROUNDS = 10
    NOISE_BIT_FLIP_PROB = 0.04   # intra-device SRAM noise (~4% bit flips)
    HAMMING_THRESHOLD = 0.10     # legacy raw-response acceptance tolerance
    MAX_CORRECTABLE = 0.20       # fuzzy-extractor error-correction capacity

    def __init__(self, device_id: str, challenge_size: int = 128,
                 device_seed: bytes | None = None):
        self.device_id = device_id
        self.challenge_size = challenge_size
        # Device-unique, unclonable seed (in silicon: process variation).
        self._seed = device_seed or hashlib.sha256(
            ("ZTIOT-PUF::" + device_id).encode()).digest()
        self._crp_db: dict[bytes, bytes] = {}      # challenge -> helper data
        self._noise = np.random.default_rng()      # non-deterministic noise

    # ----------------------------------------------------------- internals
    def _golden_response(self, challenge: bytes) -> bytes:
        """Deterministic, noise-free response for a challenge (32 bytes)."""
        return hmac.new(self._seed, b"resp::" + challenge, hashlib.sha256).digest()

    def _generate_sram_response(self, challenge: bytes) -> bytes:
        """Simulate a noisy SRAM read: golden response + random bit flips."""
        golden = np.unpackbits(np.frombuffer(self._golden_response(challenge),
                                             dtype=np.uint8))
        flips = (self._noise.random(golden.size) < self.NOISE_BIT_FLIP_PROB)
        noisy = np.bitwise_xor(golden, flips.astype(np.uint8))
        return np.packbits(noisy).tobytes()

    def _apply_fuzzy_extractor(self, noisy_bits: bytes, helper_data: bytes) -> bytes:
        """Recover a stable key from noisy bits using public helper data.

        Secure-sketch step: if the noisy read is within the correction
        capacity of the enrolled codeword (helper_data) it is corrected back
        to that codeword. Privacy-amplification step: hash to the final key.
        """
        nb = np.unpackbits(np.frombuffer(noisy_bits, dtype=np.uint8))
        hb = np.unpackbits(np.frombuffer(helper_data, dtype=np.uint8))
        hd = np.count_nonzero(nb != hb) / nb.size
        corrected = hb if hd <= self.MAX_CORRECTABLE else nb
        return hashlib.sha256(np.packbits(corrected).tobytes()).digest()

    # -------------------------------------------------------------- enroll
    def enroll(self, num_rounds: int | None = None,
               num_challenges: int | None = None) -> dict:
        """Generate challenge-response pairs and helper data.

        ``num_challenges`` is accepted as a legacy alias for ``num_rounds``.
        Returns enrollment data including a ``sample_challenge`` for testing.
        """
        rounds = num_rounds or num_challenges or self.ENROLLMENT_ROUNDS
        sample_challenge: bytes | None = None
        for _ in range(rounds):
            challenge = secrets.token_bytes(self.challenge_size // 8)
            # Majority vote over several startup reads stabilises the codeword.
            reads = [np.unpackbits(np.frombuffer(
                self._generate_sram_response(challenge), dtype=np.uint8))
                for _ in range(5)]
            majority = (np.sum(reads, axis=0) >= 3).astype(np.uint8)
            helper = np.packbits(majority).tobytes()
            self._crp_db[challenge] = helper
            if sample_challenge is None:
                sample_challenge = challenge
        logger.info(f"PUF enrolled {rounds} CRPs for device {self.device_id}")
        return {
            "device_id": self.device_id,
            "crp_count": len(self._crp_db),
            "num_rounds": rounds,
            "sample_challenge": sample_challenge,
            "helper_data": self._crp_db[sample_challenge].hex(),
            "fingerprint": self.get_device_fingerprint().hex(),
        }

    # --------------------------------------------------------- authenticate
    def authenticate(self, challenge: bytes) -> bytes:
        """Return a stable 256-bit response for a challenge (fuzzy-extracted)."""
        helper = self._crp_db.get(challenge) or self._golden_response(challenge)
        noisy = self._generate_sram_response(challenge)
        return self._apply_fuzzy_extractor(noisy, helper)

    def verify_response(self, challenge: bytes, response: bytes) -> bool:
        """Verify a fuzzy-extracted response against a fresh authentication."""
        expected = self.authenticate(challenge)
        return hmac.compare_digest(expected, response)

    def get_device_fingerprint(self) -> bytes:
        """Stable 256-bit device fingerprint derived from the PUF seed."""
        return hashlib.sha256(b"FINGERPRINT::" + self._seed).digest()

    # ------------------------------------------------------------- health
    def check_puf_health(self, num_samples: int = 20, num_peers: int = 8) -> dict:
        """Compute uniqueness, reliability and uniformity quality metrics (%)."""
        challenge = secrets.token_bytes(self.challenge_size // 8)
        golden = np.unpackbits(np.frombuffer(self._golden_response(challenge),
                                             dtype=np.uint8))
        agreements = []
        for _ in range(num_samples):
            r = np.unpackbits(np.frombuffer(
                self._generate_sram_response(challenge), dtype=np.uint8))
            agreements.append(1 - np.count_nonzero(r != golden) / golden.size)
        reliability = float(np.mean(agreements)) * 100

        fp_bits = np.unpackbits(np.frombuffer(self.get_device_fingerprint(),
                                              dtype=np.uint8))
        uniformity = float(np.mean(fp_bits)) * 100

        peer_hds = []
        for i in range(num_peers):
            peer = PUFEngine(f"{self.device_id}::peer::{i}")
            pb = np.unpackbits(np.frombuffer(peer.get_device_fingerprint(),
                                             dtype=np.uint8))
            peer_hds.append(np.count_nonzero(fp_bits != pb) / fp_bits.size)
        uniqueness = float(np.mean(peer_hds)) * 100 if peer_hds else 0.0

        return {"uniqueness": round(uniqueness, 2),
                "reliability": round(reliability, 2),
                "uniformity": round(uniformity, 2)}

    # ----------------------------------------------- legacy compatibility API
    def _generate_response(self, challenge: bytes) -> bytes:
        """Legacy: deterministic golden response (no noise)."""
        return self._golden_response(challenge)

    def verify(self, challenge: bytes, response: bytes) -> bool:
        """Legacy: raw-response acceptance via Hamming distance threshold."""
        golden = self._crp_db.get(challenge)
        reference = golden or self._golden_response(challenge)
        return self._hamming_distance(reference, response) <= self.HAMMING_THRESHOLD

    def get_fresh_challenge(self) -> bytes:
        if self._crp_db:
            return secrets.choice(list(self._crp_db.keys()))
        return secrets.token_bytes(self.challenge_size // 8)

    @staticmethod
    def _hamming_distance(a: bytes, b: bytes) -> float:
        if len(a) != len(b):
            return 1.0
        return sum(bin(x ^ y).count("1") for x, y in zip(a, b)) / (len(a) * 8)

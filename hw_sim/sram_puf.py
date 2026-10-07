"""SIMULATED SRAM PUF + code-offset fuzzy extractor (SW-SYNTHETIC).

What is real here: the construction. What is simulated: the physics -- the
"silicon" is a random per-device seed, the start-up pattern is that seed
expanded, and a read flips each cell independently with probability
``flip_p``. There is no claim about real SRAM entropy, bias or aging.

Construction (code-offset secure sketch, repetition code):

    enrol   secret s (32 random bytes) -> codeword c = rep_N(s)      (256*N bits)
            golden = the cell pattern;  helper = golden XOR c         (PUBLIC)
            check  = HMAC(KDF(s), "check")[:8]                        (PUBLIC)
    recover noisy = read();  c' = noisy XOR helper;  s' = majority_N(c')
            accept only if HMAC(KDF(s'), "check")[:8] == check

``N = 21``: at ``flip_p = 0.04`` the per-bit error probability is
P(Bin(21, .04) >= 11) ~ 1e-10, so a 256-bit secret fails to reconstruct with
probability ~ 3e-8. A failed reconstruction is DETECTED by the check value and
raises :class:`PufReconstructionError`; the device never runs on a wrong key.

The silicon seed exists only inside this object ("the chip"). Nothing outside
can compute a read, a response or a key from a device_id, a nonce, or helper
data alone -- which is the property the pre-R2 ``SHA-256(nonce)`` challenge
lacked.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

import numpy as np

REPETITION = 21
SECRET_BYTES = 32
CELLS = SECRET_BYTES * 8 * REPETITION            # 5376 SRAM cells
DEFAULT_FLIP_P = 0.04


class PufReconstructionError(RuntimeError):
    """The noisy read was too far from the enrolled pattern to decode."""


@dataclass(frozen=True)
class HelperData:
    """PUBLIC enrolment output. Safe to store anywhere; useless without the chip."""

    xor_mask: bytes          # CELLS/8 bytes
    check: bytes             # 8 bytes

    def to_dict(self) -> dict:
        return {"xor_mask": self.xor_mask.hex(), "check": self.check.hex()}

    @staticmethod
    def from_dict(d: dict) -> "HelperData":
        return HelperData(bytes.fromhex(d["xor_mask"]), bytes.fromhex(d["check"]))


def _check(secret: bytes) -> bytes:
    return hmac.new(hashlib.sha256(b"ZTIOT-PUF-CHECK" + secret).digest(),
                    b"check", hashlib.sha256).digest()[:8]


def _bits(b: bytes) -> np.ndarray:
    return np.unpackbits(np.frombuffer(b, dtype=np.uint8))


class SimSramPuf:
    """One simulated chip. ``silicon_seed`` is its physical identity."""

    def __init__(self, silicon_seed: bytes | None = None,
                 flip_p: float = DEFAULT_FLIP_P, rng: np.random.Generator | None = None):
        self._seed = silicon_seed if silicon_seed is not None else secrets.token_bytes(32)
        self.flip_p = flip_p
        self._rng = rng if rng is not None else np.random.default_rng()
        self._golden = self._expand()

    def _expand(self) -> np.ndarray:
        out, ctr = b"", 0
        while len(out) < CELLS // 8:
            out += hashlib.sha256(self._seed + ctr.to_bytes(4, "big")).digest()
            ctr += 1
        return _bits(out[:CELLS // 8])

    @property
    def silicon_seed(self) -> bytes:
        """EMULATOR persistence hook: lets a harness stop and restart the same
        simulated chip (a real PUF has no such accessor -- its identity is the
        physics)."""
        return self._seed

    def read(self) -> np.ndarray:
        """One power-up read: the golden pattern with i.i.d. cell flips."""
        flips = self._rng.random(CELLS) < self.flip_p
        return self._golden ^ flips.astype(np.uint8)

    # ----------------------------------------------------------- fuzzy extractor
    def enrol(self) -> tuple[bytes, HelperData]:
        """Pick the root secret, return ``(secret, helper)``. The secret is
        handed to the (trusted) enrolment channel once and is not kept."""
        secret = secrets.token_bytes(SECRET_BYTES)
        codeword = np.repeat(_bits(secret), REPETITION)
        mask = np.packbits(self._golden ^ codeword).tobytes()
        return secret, HelperData(mask, _check(secret))

    def recover(self, helper: HelperData) -> bytes:
        noisy = self.read()
        codeword = noisy ^ _bits(helper.xor_mask)[:CELLS]
        votes = codeword.reshape(-1, REPETITION).sum(axis=1)
        secret = np.packbits((votes > REPETITION // 2).astype(np.uint8)).tobytes()
        if not hmac.compare_digest(_check(secret), helper.check):
            raise PufReconstructionError("PUF read could not be decoded")
        return secret

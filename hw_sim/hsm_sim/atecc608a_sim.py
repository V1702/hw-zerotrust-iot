"""
ATECC608A HSM Simulator with PKCS#11-compatible interface.
Instruments all crypto ops to emit simulated power and timing traces
for side-channel analysis.
"""

import os
import time
import hmac
import json
import struct
import hashlib
import secrets
import threading
from dataclasses import dataclass, field
from typing import Optional
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.backends import default_backend


@dataclass
class TracePoint:
    timestamp_ns: int
    power_mw: float
    operation: str
    byte_index: int = 0


@dataclass
class CryptoSlot:
    slot_id: int
    key_type: str        # "aes128", "ecc_p256", "hmac"
    key_data: bytes
    label: str
    locked: bool = False


class ATECC608ASim:
    """
    Simulates Microchip ATECC608A secure element with:
    - 16 key slots (AES-128, ECC P-256, HMAC-SHA256)
    - Power trace emission at 1 MHz sampling
    - Timing jitter ±50 ns (normal) or ±0 ns (constant-time emulation)
    """

    SAMPLING_HZ = 1_000_000
    IDLE_POWER_MW = 1.2
    ACTIVE_POWER_MW = 12.0
    CRYPTO_POWER_MW = 18.5
    NOISE_STD_MW = 0.3

    def __init__(self, token_label: str = "ztiot_token", pin: str = "123456"):
        self.token_label = token_label
        self._pin = hashlib.sha256(pin.encode()).digest()
        self._authenticated = False
        self._slots: dict[int, CryptoSlot] = {}
        self._traces: list[TracePoint] = []
        self._lock = threading.Lock()
        self._t0_ns = time.perf_counter_ns()
        self._initialized = False
        self._init_token()

    def _now_ns(self) -> int:
        return time.perf_counter_ns() - self._t0_ns

    def _emit(self, power_mw: float, op: str, byte_idx: int = 0):
        self._traces.append(TracePoint(self._now_ns(), power_mw, op, byte_idx))

    def _noise(self) -> float:
        import random
        return random.gauss(0, self.NOISE_STD_MW)

    def _init_token(self):
        # Pre-provision device attestation key in slot 0
        priv = ec.generate_private_key(ec.SECP256R1(), default_backend())
        key_bytes = priv.private_bytes(
            serialization.Encoding.DER,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()
        )
        self._slots[0] = CryptoSlot(0, "ecc_p256", key_bytes, "device_attest", locked=True)
        self._initialized = True

    def login(self, pin: str) -> bool:
        pin_hash = hashlib.sha256(pin.encode()).digest()
        self._authenticated = hmac.compare_digest(pin_hash, self._pin)
        return self._authenticated

    def generate_key(self, slot_id: int, key_type: str, label: str) -> bool:
        if not self._authenticated:
            raise PermissionError("HSM not authenticated")
        if slot_id in self._slots and self._slots[slot_id].locked:
            raise ValueError(f"Slot {slot_id} is locked")

        self._emit(self.CRYPTO_POWER_MW + self._noise(), "key_gen")
        if key_type == "aes128":
            key_data = secrets.token_bytes(16)
        elif key_type == "ecc_p256":
            priv = ec.generate_private_key(ec.SECP256R1(), default_backend())
            key_data = priv.private_bytes(
                serialization.Encoding.DER,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption()
            )
        elif key_type == "hmac":
            key_data = secrets.token_bytes(32)
        else:
            raise ValueError(f"Unknown key type: {key_type}")

        self._slots[slot_id] = CryptoSlot(slot_id, key_type, key_data, label)
        self._emit(self.IDLE_POWER_MW + self._noise(), "key_gen_done")
        return True

    def aes_encrypt(self, slot_id: int, plaintext: bytes) -> bytes:
        """AES-128-ECB encrypt — emits Hamming-weight correlated power trace."""
        if not self._authenticated:
            raise PermissionError("HSM not authenticated")
        slot = self._slots.get(slot_id)
        if not slot or slot.key_type != "aes128":
            raise ValueError(f"No AES key in slot {slot_id}")

        key = slot.key_data[:16]
        self._emit(self.ACTIVE_POWER_MW + self._noise(), "aes_enc_start")

        # Emit per-byte power correlated with Hamming weight (leakage model)
        sbox_out = []
        for i, b in enumerate(plaintext[:16]):
            xored = b ^ key[i]
            hw = bin(xored).count("1")
            pwr = self.IDLE_POWER_MW + (hw / 8.0) * (self.CRYPTO_POWER_MW - self.IDLE_POWER_MW)
            self._emit(pwr + self._noise(), "aes_subbytes", i)
            sbox_out.append(xored)

        cipher = Cipher(algorithms.AES(key), modes.ECB(), backend=default_backend())
        enc = cipher.encryptor()
        ct = enc.update(plaintext) + enc.finalize()
        self._emit(self.IDLE_POWER_MW + self._noise(), "aes_enc_done")
        return ct

    def ecdsa_sign(self, slot_id: int, data: bytes) -> bytes:
        """ECDSA P-256 sign — emits timing and power traces."""
        if not self._authenticated:
            raise PermissionError("HSM not authenticated")
        slot = self._slots.get(slot_id)
        if not slot or slot.key_type != "ecc_p256":
            raise ValueError(f"No ECC key in slot {slot_id}")

        self._emit(self.ACTIVE_POWER_MW + self._noise(), "ecdsa_sign_start")
        t_start = self._now_ns()

        priv = serialization.load_der_private_key(slot.key_data, None, default_backend())
        sig = priv.sign(data, ec.ECDSA(hashes.SHA256()))

        t_elapsed = self._now_ns() - t_start
        self._emit(self.CRYPTO_POWER_MW + self._noise(), "ecdsa_sign_done")
        return sig

    def get_attestation_cert(self) -> bytes:
        """Return DER-encoded public key from device attestation slot."""
        slot = self._slots.get(0)
        if not slot:
            raise RuntimeError("Attestation key not provisioned")
        priv = serialization.load_der_private_key(slot.key_data, None, default_backend())
        return priv.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo
        )

    def get_traces(self, clear: bool = True) -> list[dict]:
        with self._lock:
            out = [{"ts_ns": t.timestamp_ns, "power_mw": t.power_mw,
                    "op": t.operation, "byte": t.byte_index}
                   for t in self._traces]
            if clear:
                self._traces.clear()
        return out

    def show_slots(self) -> str:
        lines = [f"Token: {self.token_label}", "=" * 40]
        for sid, slot in self._slots.items():
            lock = " [LOCKED]" if slot.locked else ""
            lines.append(f"  Slot {sid}: {slot.key_type:12s}  label={slot.label}{lock}")
        if not self._slots:
            lines.append("  (no keys)")
        return "\n".join(lines)


if __name__ == "__main__":
    hsm = ATECC608ASim(pin="123456")
    print(f"HSM initialized: token={hsm.token_label}")
    hsm.login("123456")
    hsm.generate_key(1, "aes128", "session_key")
    ct = hsm.aes_encrypt(1, b"Hello, Zero Trust" + b"\x00" * 15)
    print(f"AES encrypt: {ct.hex()}")
    hsm.generate_key(2, "ecc_p256", "signing_key")
    sig = hsm.ecdsa_sign(2, b"test message")
    print(f"ECDSA sig: {sig.hex()[:32]}...")
    traces = hsm.get_traces()
    print(f"Captured {len(traces)} power trace points")
    print(hsm.show_slots())

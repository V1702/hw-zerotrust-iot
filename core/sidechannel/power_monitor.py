"""Power side-channel acquisition + attack simulation (Task 5.1).

Provides a software ``PowerMonitor`` that synthesises realistic power traces for
normal operation and for several classes of side-channel / fault attacks.  On
real hardware the ``collect_*`` methods would read from an oscilloscope / ADC;
here they generate physically-plausible signals so the downstream AI detector
can be trained and evaluated without a lab bench.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np
from scipy.signal import savgol_filter

# operation-specific base power (mW) and switching activity
_OPERATION_PROFILES = {
    "idle": (1.0, 0.15),
    "aes_encrypt": (1.6, 0.35),
    "rsa_sign": (2.1, 0.45),
    "ecdsa_sign": (1.8, 0.40),
    "sha256": (1.4, 0.25),
}
_DEFAULT_PROFILE = (1.2, 0.30)


@dataclass
class PowerTrace:
    device_id: str
    timestamp: float
    samples: np.ndarray
    sampling_rate: int
    operation: str
    metadata: dict = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.samples)


class PowerMonitor:
    def __init__(self, sampling_rate: int = 1_000_000):
        self.sampling_rate = sampling_rate

    # ----------------------------- helpers --------------------------------- #
    def _n_samples(self, duration_ms: float) -> int:
        return max(1, int(round(duration_ms / 1000.0 * self.sampling_rate)))

    def _rng(self, device_id: str, salt: int = 0) -> np.random.Generator:
        seed = (abs(hash((device_id, salt))) ^ int(time.time_ns())) & 0xFFFFFFFF
        return np.random.default_rng(seed)

    def _base_signal(self, device_id: str, operation: str, n: int,
                     rng: np.random.Generator) -> np.ndarray:
        base, swing = _OPERATION_PROFILES.get(operation, _DEFAULT_PROFILE)
        t = np.arange(n)
        # baseline + clock harmonic + thermal/gaussian noise
        clock = 0.08 * swing * np.sin(2 * np.pi * t / 64.0)
        harmonic = 0.04 * swing * np.sin(2 * np.pi * t / 17.0)
        noise = rng.normal(0.0, swing * 0.5, n)
        return (base + clock + harmonic + noise).astype(np.float32)

    def _make(self, device_id: str, operation: str, samples: np.ndarray,
              attack: str = "none") -> PowerTrace:
        return PowerTrace(
            device_id=device_id,
            timestamp=time.time(),
            samples=samples.astype(np.float32),
            sampling_rate=self.sampling_rate,
            operation=operation,
            metadata={"attack": attack, "n": int(len(samples))},
        )

    # --------------------------- acquisition ------------------------------- #
    def collect_trace(self, device_id: str, duration_ms: float,
                      operation: str) -> PowerTrace:
        rng = self._rng(device_id)
        n = self._n_samples(duration_ms)
        return self._make(device_id, operation, self._base_signal(device_id, operation, n, rng))

    def collect_batch(self, device_id: str, n_traces: int,
                      operation: str, duration_ms: float = 10.0) -> list[PowerTrace]:
        return [self.collect_trace(device_id, duration_ms, operation) for _ in range(n_traces)]

    # --------------------------- simulations ------------------------------- #
    def simulate_normal_operation(self, device_id: str,
                                  duration_ms: float = 10.0,
                                  operation: str = "aes_encrypt") -> PowerTrace:
        rng = self._rng(device_id, 1)
        n = self._n_samples(duration_ms)
        sig = self._base_signal(device_id, operation, n, rng)
        return self._make(device_id, operation, sig, attack="none")

    def simulate_spa_attack(self, device_id: str,
                            duration_ms: float = 10.0) -> PowerTrace:
        """Simple Power Analysis — square-and-multiply leakage of key bits."""
        rng = self._rng(device_id, 2)
        n = self._n_samples(duration_ms)
        sig = self._base_signal(device_id, "rsa_sign", n, rng)
        # each key bit -> a "square" (low) and conditional "multiply" (high) burst
        key_bits = rng.integers(0, 2, size=64)
        step = max(1, n // (len(key_bits) + 1))
        for i, bit in enumerate(key_bits):
            idx = (i + 1) * step
            if idx + step >= n:
                break
            sig[idx:idx + step // 2] += 0.6           # square op
            if bit:
                sig[idx + step // 2:idx + step] += 1.1  # multiply op (key-dependent)
        return self._make(device_id, "rsa_sign", sig, attack="spa")

    def simulate_dpa_attack(self, device_id: str,
                            duration_ms: float = 10.0) -> PowerTrace:
        """Differential Power Analysis — Hamming-weight correlated spikes."""
        rng = self._rng(device_id, 3)
        n = self._n_samples(duration_ms)
        sig = self._base_signal(device_id, "aes_encrypt", n, rng)
        # 16 S-box lookups, amplitude correlated to Hamming weight of key byte
        for i in range(16):
            idx = int((i + 0.5) * n / 16)
            hw = bin(int(rng.integers(0, 256))).count("1")  # 0..8
            width = max(2, n // 200)
            end = min(n, idx + width)
            sig[idx:end] += 0.15 * hw * rng.normal(1.0, 0.05, end - idx)
        return self._make(device_id, "aes_encrypt", sig, attack="dpa")

    def simulate_fault_injection(self, device_id: str,
                                 duration_ms: float = 10.0) -> PowerTrace:
        """Voltage glitching — a sharp brown-out dip followed by overshoot."""
        rng = self._rng(device_id, 4)
        n = self._n_samples(duration_ms)
        sig = self._base_signal(device_id, "aes_encrypt", n, rng)
        glitch = int(rng.integers(n // 4, 3 * n // 4)) if n > 4 else 0
        gw = max(3, n // 500)
        sig[glitch:glitch + gw] -= 2.5                       # voltage drop
        sig[glitch + gw:glitch + 2 * gw] += 1.8              # overshoot recovery
        return self._make(device_id, "aes_encrypt", sig, attack="fault_injection")

    # --------------------------- preprocessing ----------------------------- #
    def preprocess(self, trace: PowerTrace) -> PowerTrace:
        """Savitzky-Golay denoise then normalise to [-1, 1]."""
        sig = np.asarray(trace.samples, dtype=np.float64)
        n = len(sig)
        if n >= 7:
            win = min(31, n if n % 2 else n - 1)
            if win % 2 == 0:
                win -= 1
            win = max(5, win)
            poly = min(3, win - 1)
            sig = savgol_filter(sig, window_length=win, polyorder=poly)
        peak = np.max(np.abs(sig))
        norm = sig / peak if peak > 0 else sig
        out = self._make(trace.device_id, trace.operation,
                         norm.astype(np.float32), attack=trace.metadata.get("attack", "none"))
        out.metadata["preprocessed"] = True
        return out

"""Electromagnetic side-channel acquisition + attack simulation (Task 5.3).

Synthesises near-field EM emission traces (broadband noise floor + device clock
harmonics) and EM-attack traces where a crypto operation couples a narrowband
emission correlated with the data being processed.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np


@dataclass
class EMTrace:
    device_id: str
    timestamp: float
    samples: np.ndarray
    sampling_rate: int
    attack: str = "none"
    metadata: dict = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.samples)


class EMMonitor:
    def __init__(self, sampling_rate: int = 2_000_000):
        self.sampling_rate = sampling_rate

    def _n_samples(self, duration_ms: float) -> int:
        return max(1, int(round(duration_ms / 1000.0 * self.sampling_rate)))

    def _rng(self, device_id: str, salt: int = 0) -> np.random.Generator:
        seed = (abs(hash((device_id, salt))) ^ int(time.time_ns())) & 0xFFFFFFFF
        return np.random.default_rng(seed)

    def _make(self, device_id: str, samples: np.ndarray, attack: str) -> EMTrace:
        return EMTrace(device_id=device_id, timestamp=time.time(),
                       samples=samples.astype(np.float32),
                       sampling_rate=self.sampling_rate, attack=attack,
                       metadata={"attack": attack, "n": int(len(samples))})

    # --------------------------- acquisition ------------------------------- #
    def collect_em_trace(self, device_id: str, duration_ms: float = 10.0) -> EMTrace:
        return self.simulate_normal_em(device_id, duration_ms)

    # --------------------------- simulations ------------------------------- #
    def simulate_normal_em(self, device_id: str, duration_ms: float = 10.0) -> EMTrace:
        """Broadband noise floor + device clock harmonics."""
        rng = self._rng(device_id, 1)
        n = self._n_samples(duration_ms)
        t = np.arange(n) / self.sampling_rate
        # normalised clock harmonics well below Nyquist of the simulated ADC
        clk = 0.012 * np.sin(2 * np.pi * (self.sampling_rate / 8.3) * t)
        h2 = 0.006 * np.sin(2 * np.pi * (self.sampling_rate / 4.1) * t)
        noise = rng.normal(0.0, 0.002, n)
        return self._make(device_id, clk + h2 + noise, attack="none")

    def simulate_em_attack(self, device_id: str, duration_ms: float = 10.0) -> EMTrace:
        """Near-field probe capturing a data-correlated narrowband emission."""
        rng = self._rng(device_id, 2)
        n = self._n_samples(duration_ms)
        t = np.arange(n) / self.sampling_rate
        base = self.simulate_normal_em(device_id, duration_ms).samples
        # strong leakage tone (crypto datapath) amplitude-modulated by key activity
        f_leak = self.sampling_rate / 12.7
        key_env = 0.5 + 0.5 * np.sign(np.sin(2 * np.pi * 53.0 * t))  # toggling datapath
        leak = 0.05 * key_env * np.sin(2 * np.pi * f_leak * t)
        spikes = rng.normal(0.0, 0.004, n)
        return self._make(device_id, base + leak + spikes, attack="em")

    # ----------------------------- spectrum -------------------------------- #
    def get_frequency_spectrum(self, trace: EMTrace) -> dict:
        """Return frequencies, amplitudes and detected spectral peaks."""
        sig = np.asarray(trace.samples, dtype=np.float64)
        amp = np.abs(np.fft.rfft(sig))
        freqs = np.fft.rfftfreq(len(sig), 1.0 / self.sampling_rate)
        peaks = self._find_peaks(freqs, amp)
        return {"frequencies": freqs, "amplitudes": amp, "peaks": peaks}

    @staticmethod
    def _find_peaks(freqs: np.ndarray, amp: np.ndarray, top: int = 5) -> list:
        if len(amp) < 3:
            return []
        # local maxima above a robust threshold
        thr = float(np.mean(amp) + 3.0 * np.std(amp))
        cand = np.where((amp[1:-1] > amp[:-2]) & (amp[1:-1] > amp[2:]) &
                        (amp[1:-1] > thr))[0] + 1
        cand = sorted(cand, key=lambda i: amp[i], reverse=True)[:top]
        return [{"freq_hz": float(freqs[i]), "amplitude": float(amp[i])} for i in cand]

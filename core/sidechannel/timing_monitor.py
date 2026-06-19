"""Timing side-channel acquisition + attack simulation (Task 5.2).

Measures operation latency at nanosecond resolution, detects timing anomalies
via Welch's t-test, and simulates classic timing side channels (RSA modular
exponentiation, Flush+Reload cache timing).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from scipy import stats as scipy_stats


@dataclass
class TimingMeasurement:
    device_id: str
    operation: str
    mean_ns: float
    std_ns: float
    min_ns: float
    max_ns: float
    samples: np.ndarray
    histogram: np.ndarray

    def __len__(self) -> int:
        return len(self.samples)


@dataclass
class TimingTrace:
    device_id: str
    timestamp: float
    samples: np.ndarray
    attack: str
    metadata: dict = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.samples)


@dataclass
class TimingBaseline:
    device_id: str
    mean_ns: float
    std_ns: float
    samples: np.ndarray


def _summarise(device_id: str, operation: str, samples: np.ndarray,
               bins: int = 8) -> TimingMeasurement:
    hist, _ = np.histogram(samples, bins=bins)
    return TimingMeasurement(
        device_id=device_id,
        operation=operation,
        mean_ns=float(np.mean(samples)),
        std_ns=float(np.std(samples)),
        min_ns=float(np.min(samples)),
        max_ns=float(np.max(samples)),
        samples=samples.astype(np.float64),
        histogram=hist.astype(np.float64),
    )


class TimingMonitor:
    ANOMALY_P_THRESHOLD = 0.001

    def __init__(self, precision: str = "nanosecond"):
        self.precision = precision
        self._scale = 1.0 if precision == "nanosecond" else 1e-3  # ns vs us

    def _rng(self, device_id: str, salt: int = 0) -> np.random.Generator:
        seed = (abs(hash((device_id, salt))) ^ int(time.time_ns())) & 0xFFFFFFFF
        return np.random.default_rng(seed)

    # --------------------------- measurement ------------------------------- #
    def measure_operation(self, device_id: str, operation: Callable,
                          n_samples: int = 100) -> TimingMeasurement:
        """Time ``operation`` ``n_samples`` times and summarise the latency."""
        timings = np.empty(n_samples, dtype=np.float64)
        for i in range(n_samples):
            t0 = time.perf_counter_ns()
            operation()
            timings[i] = (time.perf_counter_ns() - t0) * self._scale
        name = getattr(operation, "__name__", "operation")
        return _summarise(device_id, name, timings)

    def detect_timing_anomaly(self, measurement: TimingMeasurement,
                              baseline: TimingMeasurement) -> bool:
        """Welch's t-test between measurement and baseline (p < 0.001 => anomaly)."""
        a = np.asarray(measurement.samples, dtype=np.float64)
        b = np.asarray(baseline.samples, dtype=np.float64)
        if len(a) < 2 or len(b) < 2 or (np.std(a) == 0 and np.std(b) == 0):
            return False
        _, p_value = scipy_stats.ttest_ind(a, b, equal_var=False)
        if np.isnan(p_value):
            return False
        return bool(p_value < self.ANOMALY_P_THRESHOLD)

    # --------------------------- simulations ------------------------------- #
    def simulate_timing_attack(self, device_id: str,
                               secret_length: int = 32) -> TimingTrace:
        """RSA timing side channel — latency leaks secret-exponent Hamming weight.

        Each measurement times a modular exponentiation; bits set to 1 trigger an
        extra multiply, so the total time correlates with the secret's bit count.
        """
        rng = self._rng(device_id, 1)
        n_meas = max(64, secret_length * 16)
        base_ns = 50_000.0
        samples = np.empty(n_meas, dtype=np.float64)
        for i in range(n_meas):
            secret = rng.integers(0, 1 << min(secret_length, 30))
            hw = int(bin(int(secret)).count("1"))
            samples[i] = base_ns + hw * 850.0 + rng.normal(0, 300.0)
        return TimingTrace(device_id, time.time(), samples, attack="timing",
                           metadata={"secret_length": secret_length})

    def simulate_cache_timing(self, device_id: str,
                              n_probes: int = 512) -> TimingTrace:
        """Flush+Reload — bimodal latency (cache hit vs miss) reveals access."""
        rng = self._rng(device_id, 2)
        hit = rng.normal(45.0, 6.0, n_probes)          # ns, cached
        miss = rng.normal(220.0, 25.0, n_probes)       # ns, memory
        access = rng.random(n_probes) < 0.4            # 40% of probes are "hot"
        samples = np.where(access, hit, miss)
        return TimingTrace(device_id, time.time(), samples.astype(np.float64),
                           attack="cache_timing", metadata={"n_probes": n_probes})

    def collect_baseline(self, device_id: str, n_samples: int = 1000) -> TimingBaseline:
        """Collect a clean constant-time baseline for anomaly comparison."""
        rng = self._rng(device_id, 3)
        samples = rng.normal(50_000.0, 400.0, n_samples)
        return TimingBaseline(device_id, float(np.mean(samples)),
                              float(np.std(samples)), samples.astype(np.float64))

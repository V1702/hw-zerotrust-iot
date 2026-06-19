"""Near-field EM emission monitor (2 MHz sampling, 100 kHz – 1 GHz range)."""
from __future__ import annotations
import numpy as np
from loguru import logger


class EMMonitor:
    SAMPLING_HZ = 2_000_000
    WINDOW_SIZE = 20_000
    ALERT_THRESHOLD_DBM = -30.0

    def __init__(self, device_id: str):
        self.device_id = device_id
        self._traces: list[np.ndarray] = []

    def capture(self, num_samples: int | None = None) -> np.ndarray:
        n = num_samples or self.WINDOW_SIZE
        rng = np.random.default_rng()
        # Simulate carrier at 240 MHz (ESP32 CPU) + harmonics + noise floor
        t = np.linspace(0, n / self.SAMPLING_HZ, n)
        carrier = 0.01 * np.sin(2 * np.pi * 240e6 * t % (2 * np.pi))
        harmonic = 0.003 * np.sin(2 * np.pi * 480e6 * t % (2 * np.pi))
        noise = rng.normal(0, 0.001, n)
        trace = (carrier + harmonic + noise).astype(np.float32)
        self._traces.append(trace)
        return trace

    def get_power_spectrum(self, trace: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        fft = np.fft.rfft(trace)
        freqs = np.fft.rfftfreq(len(trace), 1.0 / self.SAMPLING_HZ)
        power_dbm = 20 * np.log10(np.abs(fft) + 1e-12)
        return freqs, power_dbm

    def detect_anomaly(self, trace: np.ndarray) -> bool:
        _, power = self.get_power_spectrum(trace)
        peak_dbm = float(np.max(power))
        anomalous = peak_dbm > self.ALERT_THRESHOLD_DBM
        if anomalous:
            logger.warning(f"EM anomaly: device={self.device_id} peak={peak_dbm:.1f}dBm")
        return anomalous

    def get_all_traces(self) -> np.ndarray:
        if not self._traces:
            return np.empty((0, self.WINDOW_SIZE), dtype=np.float32)
        return np.vstack(self._traces)

    def clear(self):
        self._traces.clear()

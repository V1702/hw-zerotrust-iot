"""Power trace collection from INA219 simulator at 1 MHz."""
from __future__ import annotations
import time
import numpy as np
from loguru import logger


class PowerMonitor:
    SAMPLING_HZ = 1_000_000
    WINDOW_SIZE = 10_000

    def __init__(self, device_id: str, hsm=None):
        self.device_id = device_id
        self._hsm = hsm
        self._traces: list[np.ndarray] = []

    def capture(self, num_samples: int | None = None) -> np.ndarray:
        """Capture from HSM simulator or generate synthetic baseline."""
        n = num_samples or self.WINDOW_SIZE
        if self._hsm and hasattr(self._hsm, "_hsm"):
            raw = self._hsm._hsm.get_traces(clear=False)
            if raw:
                vals = np.array([t["power_mw"] for t in raw[-n:]], dtype=np.float32)
                trace = np.pad(vals, (0, max(0, n - len(vals))), constant_values=1.2)
                self._traces.append(trace[:n])
                return trace[:n]

        # Synthetic idle baseline
        rng = np.random.default_rng()
        trace = np.float32(1.2) + rng.normal(0, 0.3, n).astype(np.float32)
        self._traces.append(trace)
        return trace

    def get_all_traces(self) -> np.ndarray:
        if not self._traces:
            return np.empty((0, self.WINDOW_SIZE), dtype=np.float32)
        return np.vstack(self._traces)

    def clear(self):
        self._traces.clear()

    @property
    def trace_count(self) -> int:
        return len(self._traces)

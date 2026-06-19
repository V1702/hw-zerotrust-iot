"""Nanosecond-resolution timing measurement for crypto operations."""
from __future__ import annotations
import time
import statistics
from contextlib import contextmanager
from dataclasses import dataclass, field
from loguru import logger


@dataclass
class TimingRecord:
    operation: str
    duration_ns: int
    timestamp: float = field(default_factory=time.time)


class TimingMonitor:
    JITTER_THRESHOLD_NS = 500

    def __init__(self, device_id: str):
        self.device_id = device_id
        self._records: list[TimingRecord] = []

    @contextmanager
    def measure(self, operation: str):
        t0 = time.perf_counter_ns()
        try:
            yield
        finally:
            elapsed = time.perf_counter_ns() - t0
            self._records.append(TimingRecord(operation, elapsed))
            logger.debug(f"Timing: device={self.device_id} op={operation} ns={elapsed}")

    def get_stats(self, operation: str | None = None) -> dict:
        recs = [r for r in self._records if operation is None or r.operation == operation]
        if not recs:
            return {}
        durations = [r.duration_ns for r in recs]
        return {
            "operation": operation or "all",
            "count": len(durations),
            "mean_ns": statistics.mean(durations),
            "stdev_ns": statistics.stdev(durations) if len(durations) > 1 else 0,
            "min_ns": min(durations),
            "max_ns": max(durations),
            "jitter_ns": max(durations) - min(durations),
        }

    def detect_anomaly(self, operation: str) -> bool:
        stats = self.get_stats(operation)
        if not stats or stats["count"] < 2:
            return False
        anomalous = stats["stdev_ns"] > self.JITTER_THRESHOLD_NS
        if anomalous:
            logger.warning(f"Timing anomaly: device={self.device_id} op={operation} "
                           f"stdev={stats['stdev_ns']:.0f}ns")
        return anomalous

    def clear(self):
        self._records.clear()

"""Per-device two-rung consensus (R1) — the rule in config/r1_consensus.yaml.

Why this exists alongside ``InferenceEngine.enable_sliding_window``: the
engine's deques are PROCESS-GLOBAL. One engine serves every device, so three
attack windows on device A and none on device B would put B's 10:3 rung at
3/10 too. Paging tolerated that; a trust-state machine that isolates devices
cannot. The rungs here are the same sizes and thresholds as the deployed ones,
kept per device, and they are the only input the trust-state machine reads.

A window withheld by the warm-up exclusion is ABSENT from the attack rungs
(P2b semantics); the calibration-drift rung still sees it, because drift is a
property of the trace, not of the verdict.
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field

from core.zerotrust.trust_state import R1Config, TrustState, load_r1_config


@dataclass
class Verdict:
    """What one window did to one device's consensus."""

    device_id: str
    short_alert: bool
    long_alert: bool
    short_count: int
    long_count: int
    fault_count: int
    side_channel_term: float
    #: The Section K state this verdict calls for, or None (no alert).
    level: TrustState | None
    #: Which Section K entry conditions fired, e.g. ["single-rung alert"].
    conditions: list = field(default_factory=list)

    @property
    def is_alert(self) -> bool:
        return self.level is not None

    def to_dict(self) -> dict:
        return {"device_id": self.device_id, "short_alert": self.short_alert,
                "long_alert": self.long_alert, "short_count": self.short_count,
                "long_count": self.long_count, "fault_count": self.fault_count,
                "side_channel_term": round(self.side_channel_term, 4),
                "level": self.level.value if self.level else None,
                "conditions": list(self.conditions)}


class _DeviceRungs:
    def __init__(self, c: R1Config):
        self.short = deque(maxlen=c.short_size)
        self.long = deque(maxlen=c.long_size)
        self.classes = deque(maxlen=c.fault_of_last)
        self.qband = deque(maxlen=c.qband_size)
        self.drift = deque(maxlen=c.drift_size)


class ConsensusTracker:
    def __init__(self, config: R1Config | None = None):
        self.config = config or load_r1_config()
        self._rungs: dict[str, _DeviceRungs] = {}
        self._lock = threading.Lock()

    def reset(self, device_id: str) -> None:
        """Forget a device's windows (operator restore / re-enrolment)."""
        with self._lock:
            self._rungs.pop(device_id, None)

    def observe(self, device_id: str, *, adjudicated: bool, is_attack: bool,
                class_name: str, decision: str = "allow", drift: bool = False,
                warmup_alert: bool = False) -> Verdict:
        c = self.config
        with self._lock:
            r = self._rungs.get(device_id)
            if r is None:
                r = self._rungs[device_id] = _DeviceRungs(c)
            r.drift.append(bool(drift))
            if adjudicated:
                r.short.append(bool(is_attack))
                r.long.append(bool(is_attack))
                r.classes.append(class_name if is_attack else "NO_ATTACK")
                r.qband.append(decision == "quarantine")
            n_s, n_l = sum(r.short), sum(r.long)
            n_fault = sum(1 for k in r.classes if k == c.fault_class)
            n_q, n_d = sum(r.qband), sum(r.drift)

        short_alert = n_s >= c.short_threshold
        long_alert = n_l >= c.long_threshold
        sc = min(1.0, max(n_s / c.short_threshold, n_l / c.long_threshold))

        conditions: list[str] = []
        level: TrustState | None = None
        if short_alert and long_alert:
            if n_fault >= c.fault_min_windows:
                level = TrustState.REVOKED
                conditions.append("fault-class attack confirmed")
            else:
                level = TrustState.QUARANTINED
                conditions.append("both rungs alert")
        else:
            if short_alert != long_alert:
                conditions.append("single-rung alert")
            if c.warmup_alert and warmup_alert:
                conditions.append("warm-up alert")
            if n_q >= c.qband_threshold:
                conditions.append("quarantine-band rate above limit")
            if n_d >= c.drift_threshold:
                conditions.append("calibration drift")
            if conditions:
                level = TrustState.DEGRADED
        return Verdict(device_id, short_alert, long_alert, n_s, n_l, n_fault,
                       sc, level, conditions)

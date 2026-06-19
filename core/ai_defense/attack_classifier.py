"""Attack type classifier — wraps inference engine with contextual enrichment."""
from __future__ import annotations
import time
from dataclasses import dataclass, field
import numpy as np
from loguru import logger

ATTACK_CLASSES = ["normal", "spa_attack", "dpa_attack", "timing_attack", "em_attack", "fault_injection"]


@dataclass
class AttackEvent:
    device_id: str
    attack_class: str
    confidence: float
    timestamp: float = field(default_factory=time.time)
    trace_id: str = ""
    mitigated: bool = False


class AttackClassifier:
    def __init__(self, inference_engine):
        self._engine = inference_engine
        self._history: list[AttackEvent] = []
        self._alert_callbacks: list = []

    def classify(self, device_id: str, features: np.ndarray, trace_id: str = "") -> AttackEvent | None:
        result = self._engine.predict(features)
        if not result["is_attack"]:
            return None

        event = AttackEvent(
            device_id=device_id,
            attack_class=result["attack_class"],
            confidence=result["confidence"],
            trace_id=trace_id,
        )
        self._history.append(event)
        logger.warning(f"ATTACK DETECTED: device={device_id} class={event.attack_class} "
                       f"conf={event.confidence:.3f}")

        for cb in self._alert_callbacks:
            try:
                cb(event)
            except Exception as e:
                logger.error(f"Alert callback error: {e}")

        return event

    def register_alert(self, callback):
        self._alert_callbacks.append(callback)

    def get_history(self, device_id: str | None = None, limit: int = 100) -> list[AttackEvent]:
        h = self._history if device_id is None else [e for e in self._history if e.device_id == device_id]
        return h[-limit:]

    def attack_rate(self, device_id: str, window_s: float = 300.0) -> float:
        cutoff = time.time() - window_s
        events = [e for e in self._history
                  if e.device_id == device_id and e.timestamp >= cutoff]
        return len(events) / (window_s / 60)  # attacks per minute

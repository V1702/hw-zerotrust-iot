"""Security alerting for detected side-channel attacks (Task 7.3).

Creates, deduplicates, dispatches, acknowledges and escalates alerts.  Dispatch
channels (websocket / redis_pubsub / mqtt / webhook) are pluggable; without a
live client they degrade to structured logging so the pipeline still runs on a
dev box.

Alert levels (per spec):
  LOW      : NO_ATTACK (anomaly score > 0.3)
  MEDIUM   : TIMING, CACHE
  HIGH     : SPA, DPA, EM
  CRITICAL : FAULT, COMBINED
"""
from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field

from loguru import logger

VALID_CHANNELS = ("websocket", "redis_pubsub", "mqtt", "webhook")

#: Comma-separated sink list for the live pipeline (D5). Unset -> None, which
#: leaves MonitoringPipeline on its own ["websocket"] default.
ALERT_CHANNELS_ENV = "ZT_ALERT_CHANNELS"


class UnknownAlertChannelError(ValueError):
    """``ZT_ALERT_CHANNELS`` names a channel that cannot be dispatched to.

    Raised at startup, deliberately. ``send_alert`` validates per-alert and
    merely logs, which means a typo'd sink would be discovered only at the
    moment a real attack needed to be reported -- and every alert to that sink
    would already have been lost.
    """


def parse_alert_channels(value: str) -> list[str]:
    """Parse a comma-separated channel list, rejecting unknown names."""
    channels = [c.strip() for c in value.split(",") if c.strip()]
    unknown = [c for c in channels if c not in VALID_CHANNELS]
    if unknown:
        raise UnknownAlertChannelError(
            f"unknown alert channel(s) {', '.join(unknown)} in "
            f"{ALERT_CHANNELS_ENV}={value!r}; valid channels are "
            f"{', '.join(VALID_CHANNELS)}")
    return channels


def default_alert_channels() -> list[str] | None:
    """Resolve ``ZT_ALERT_CHANNELS``; None when unset (unchanged behaviour).

    An empty or whitespace-only value is also None rather than an empty list:
    ``[]`` would silently disable alerting altogether, which is precisely the
    outcome this project must never reach by accident.
    """
    raw = os.environ.get(ALERT_CHANNELS_ENV)
    if raw is None or not raw.strip():
        return None
    return parse_alert_channels(raw) or None
_LEVEL_ORDER = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]

# class_name -> level (mirrors inference_engine.RISK_BY_CLASS)
_LEVEL_BY_CLASS = {
    "NO_ATTACK": "LOW",
    "TIMING": "MEDIUM", "CACHE": "MEDIUM",
    "SPA": "HIGH", "DPA": "HIGH", "EM": "HIGH",
    "FAULT": "CRITICAL", "COMBINED": "CRITICAL",
}


@dataclass
class Alert:
    alert_id: str
    device_id: str
    level: str
    attack_type: str
    confidence: float
    timestamp: float = field(default_factory=time.time)
    message: str = ""
    acknowledged: bool = False
    escalated: bool = False
    channels_sent: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"alert_id": self.alert_id, "device_id": self.device_id,
                "level": self.level, "attack_type": self.attack_type,
                "confidence": self.confidence, "timestamp": self.timestamp,
                "message": self.message, "acknowledged": self.acknowledged,
                "escalated": self.escalated}


class SecurityAlerter:
    def __init__(self, redis_client=None, mqtt_client=None,
                 websocket_manager=None, webhook_url: str | None = None):
        self._redis = redis_client
        self._mqtt = mqtt_client
        self._ws = websocket_manager
        self._webhook_url = webhook_url
        self._active: dict[str, Alert] = {}
        self._last_seen: dict[tuple, float] = {}   # (device, attack_type) -> ts

    # ------------------------------ create --------------------------------- #
    def create_alert(self, device_id: str, prediction) -> Alert:
        attack_type = self._field(prediction, "class_name", "attack_class", default="NO_ATTACK")
        confidence = float(self._field(prediction, "confidence", default=0.0))
        level = (self._field(prediction, "risk_level", default=None)
                 or _LEVEL_BY_CLASS.get(attack_type, "MEDIUM"))
        alert = Alert(
            alert_id=uuid.uuid4().hex,
            device_id=device_id,
            level=level,
            attack_type=attack_type,
            confidence=confidence,
            message=f"{level} side-channel alert: {attack_type} "
                    f"on {device_id} (conf={confidence:.2f})",
        )
        self._active[alert.alert_id] = alert
        logger.warning(alert.message)
        return alert

    # ------------------------------ dispatch ------------------------------- #
    def send_alert(self, alert: Alert, channels: list[str]) -> bool:
        ok = True
        for ch in channels:
            if ch not in VALID_CHANNELS:
                logger.error(f"Unknown alert channel: {ch}")
                ok = False
                continue
            try:
                self._dispatch(ch, alert)
                alert.channels_sent.append(ch)
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Alert dispatch to {ch} failed: {exc}")
                ok = False
        return ok

    def _dispatch(self, channel: str, alert: Alert) -> None:
        payload = alert.to_dict()
        if channel == "redis_pubsub" and self._redis is not None:
            self._redis.publish("ztiot.alerts", str(payload))
        elif channel == "mqtt" and self._mqtt is not None:
            self._mqtt.publish("ztiot/alerts", str(payload))
        elif channel == "websocket" and self._ws is not None:
            self._ws.broadcast(payload)
        elif channel == "webhook" and self._webhook_url:
            logger.info(f"[webhook->{self._webhook_url}] {payload}")
        else:
            # no live client configured -> structured log (dev fallback)
            logger.info(f"[{channel}] ALERT {payload}")

    # ---------------------------- deduplication ---------------------------- #
    def deduplicate(self, alert: Alert, window_seconds: int = 60) -> bool:
        """Return True if ``alert`` duplicates a recent one (same device+type)."""
        key = (alert.device_id, alert.attack_type)
        now = time.time()
        last = self._last_seen.get(key)
        self._last_seen[key] = now
        if last is not None and (now - last) < window_seconds:
            self._active.pop(alert.alert_id, None)
            logger.debug(f"Duplicate alert suppressed: {key}")
            return True
        return False

    # --------------------------- lifecycle --------------------------------- #
    def get_active_alerts(self) -> list[Alert]:
        return [a for a in self._active.values() if not a.acknowledged]

    def acknowledge_alert(self, alert_id: str) -> bool:
        alert = self._active.get(alert_id)
        if not alert:
            return False
        alert.acknowledged = True
        logger.info(f"Alert acknowledged: {alert_id}")
        return True

    def escalate_alert(self, alert_id: str) -> bool:
        alert = self._active.get(alert_id)
        if not alert:
            return False
        i = _LEVEL_ORDER.index(alert.level) if alert.level in _LEVEL_ORDER else 0
        alert.level = _LEVEL_ORDER[min(i + 1, len(_LEVEL_ORDER) - 1)]
        alert.escalated = True
        logger.warning(f"Alert escalated -> {alert.level}: {alert_id}")
        return True

    # ------------------------------ helpers -------------------------------- #
    @staticmethod
    def _field(obj, *names, default=None):
        for n in names:
            try:
                if n in obj:               # dict / Prediction
                    return obj[n]
            except TypeError:
                pass
            if hasattr(obj, n):
                return getattr(obj, n)
        return default

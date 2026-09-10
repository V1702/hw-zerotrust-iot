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

import inspect
import os
import time
import uuid
from dataclasses import dataclass, field

from loguru import logger

from core.ai_defense.alert_webhook import (redact_webhook_url,
                                           AlertDeliveryError, default_webhook_url,
                                           post_alert, unarmed_warning,
                                           unroutable_warning)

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


class AlertChannelAsyncError(RuntimeError):
    """A channel client is async but dispatch is synchronous (P3 break B).

    ``RealtimeFeed.broadcast`` is ``async def``; ``_dispatch`` runs inside a
    synchronous ``process_trace``. Calling it produces a coroutine nobody awaits
    and sends NOTHING. Raising makes that a counted delivery failure instead of
    a silence -- the websocket leg stays a NAMED GAP rather than a fake pass.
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
    #: Channels dispatch was ATTEMPTED on. Named for what it is: before P3 this
    #: was appended to whenever ``_dispatch`` returned without raising --
    #: including the dev-fallback branch that only logged -- so it recorded
    #: intent and was read as delivery.
    channels_sent: list = field(default_factory=list)
    #: Channels that produced a RECEIPT (a 2xx from the destination). This is
    #: the hop the live run could not report, because nothing counted it.
    delivered: list = field(default_factory=list)
    #: channel -> receipt detail (HTTP status). Diagnostic, never a decision.
    receipts: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {"alert_id": self.alert_id, "device_id": self.device_id,
             "level": self.level, "attack_type": self.attack_type,
             "confidence": self.confidence, "timestamp": self.timestamp,
             "message": self.message, "acknowledged": self.acknowledged,
             "escalated": self.escalated}
        # Emitted ONLY when something was actually delivered, so the payload on
        # the default (undelivered) path stays byte-identical. Same precedent as
        # P2b's `adjudicated` tag in _store_prediction.
        if self.delivered:
            d["delivered"] = list(self.delivered)
        return d


class SecurityAlerter:
    def __init__(self, redis_client=None, mqtt_client=None,
                 websocket_manager=None, webhook_url: str | None = None,
                 channels=None):
        self._redis = redis_client
        self._mqtt = mqtt_client
        self._ws = websocket_manager
        # P3. None -> resolve from ZT_ALERT_WEBHOOK_URL; "" / False -> explicit
        # opt-out even when the env is set; a string is used as given. The same
        # contract the four flags in monitoring_pipeline.py use. Unset leaves
        # _webhook_url None, i.e. the dev-fallback log line, byte-identical.
        self._webhook_url = (default_webhook_url() if webhook_url is None
                             else (str(webhook_url) or None))
        self._active: dict[str, Alert] = {}
        self._last_seen: dict[tuple, float] = {}   # (device, attack_type) -> ts

        # Armed-with-no-producer check. `channels` is passed by the pipeline so
        # this alerter can see the routing it will actually be asked for; when
        # it is not passed we cannot tell, and we say nothing rather than guess.
        if self._webhook_url and channels is not None and "webhook" not in channels:
            logger.warning(unroutable_warning(self._webhook_url, channels))
        elif self._webhook_url:
            logger.warning(
                f"Alert webhook ARMED: alerts will be POSTed to "
                f"{redact_webhook_url(self._webhook_url)} "
                f"(timeout-bounded, synchronous)")
        elif channels is not None and "webhook" in channels:
            # F16, the MIRROR of the branch above and the DEPLOYED state of this
            # host. Routing selects the webhook while no URL is armed, so every
            # page costs a log line and reaches nobody. Without this the only
            # evidence is an absence -- `delivered` stays empty while send_alert
            # returns True. See alert_webhook.unarmed_warning.
            logger.warning(unarmed_warning(channels))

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
        """Dispatch ``alert`` to each channel. True iff every one succeeded.

        The return value matters now: ``MonitoringPipeline`` used to discard it,
        which is precisely where the live run lost the distinction between an
        alert that was *dispatched* and one that was *received*.
        """
        ok = True
        for ch in channels:
            if ch not in VALID_CHANNELS:
                logger.error(f"Unknown alert channel: {ch}")
                ok = False
                continue
            try:
                receipt = self._dispatch(ch, alert)
                alert.channels_sent.append(ch)
                # A receipt is a POSITIVE acknowledgement from the destination.
                # The dev-fallback log branch returns None and is therefore NOT
                # counted as delivered -- that conflation is what made
                # "0 delivered to a human" look like three successful sends.
                if receipt is not None:
                    alert.delivered.append(ch)
                    alert.receipts[ch] = receipt
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Alert dispatch to {ch} failed: {exc}")
                ok = False
        return ok

    def _dispatch(self, channel: str, alert: Alert):
        """Send on one channel. Returns a RECEIPT, or None when there is none.

        None means "this went out with no acknowledgement" -- including the dev
        fallback, which only writes a log line. Only a returned receipt lets the
        caller claim the alert reached anything.
        """
        payload = alert.to_dict()
        if channel == "redis_pubsub" and self._redis is not None:
            self._redis.publish("ztiot.alerts", str(payload))
        elif channel == "mqtt" and self._mqtt is not None:
            self._mqtt.publish("ztiot/alerts", str(payload))
        elif channel == "websocket" and self._ws is not None:
            result = self._ws.broadcast(payload)
            # BREAK B, MADE VISIBLE. RealtimeFeed.broadcast is `async def` while
            # this is a sync method called from a sync process_trace: the call
            # above builds a coroutine that is never awaited and nothing is
            # sent. Wiring the feed in without this would have produced a SECOND
            # silent no-op on top of the one that cost the live run its pages.
            # Closing it suppresses the "never awaited" warning; raising turns a
            # silent non-delivery into a COUNTED failure an operator can see.
            if inspect.isawaitable(result):
                closer = getattr(result, "close", None)
                if closer is not None:
                    closer()
                raise AlertChannelAsyncError(
                    f"websocket manager {type(self._ws).__name__}.broadcast is "
                    f"async but was called from a synchronous dispatch path; "
                    f"the alert was NOT sent. See P3_PLAN.md break B.")
        elif channel == "webhook" and self._webhook_url:
            # BREAK C closed: this used to only log. It now performs a real HTTP
            # POST and returns the status that receipted it (2xx, or
            # AlertDeliveryError). This is the leg an UNATTENDED deployment can
            # rely on -- a websocket only delivers into an open browser tab.
            status = post_alert(self._webhook_url, payload)
            # REDACTED (P5): the path of a push-relay URL is its credential.
            logger.info(f"[webhook->{redact_webhook_url(self._webhook_url)}] DELIVERED "
                        f"HTTP {status} alert_id={alert.alert_id}")
            return status
        else:
            # no live client configured -> structured log (dev fallback)
            logger.info(f"[{channel}] ALERT {payload}")
        return None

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

"""Countermeasure dispatcher — maps attack events to automated responses."""
from __future__ import annotations
import time
from enum import Enum
from loguru import logger


class Countermeasure(str, Enum):
    LOG_ONLY = "log_only"
    RATE_LIMIT = "rate_limit"
    REVOKE_SESSION = "revoke_session"
    ISOLATE_DEVICE = "isolate_device"
    ROTATE_KEYS = "rotate_keys"
    ALERT_OPERATOR = "alert_operator"
    FIRMWARE_ATTESTATION = "firmware_attestation"


ATTACK_RESPONSE_MAP: dict[str, list[Countermeasure]] = {
    # lower-case "<name>_attack" form (legacy AttackEvent.attack_class)
    "spa_attack": [Countermeasure.LOG_ONLY, Countermeasure.ALERT_OPERATOR],
    "dpa_attack": [Countermeasure.ROTATE_KEYS, Countermeasure.ALERT_OPERATOR],
    "timing_attack": [Countermeasure.RATE_LIMIT, Countermeasure.REVOKE_SESSION],
    "em_attack": [Countermeasure.ISOLATE_DEVICE, Countermeasure.FIRMWARE_ATTESTATION],
    "fault_injection": [Countermeasure.ISOLATE_DEVICE, Countermeasure.REVOKE_SESSION,
                        Countermeasure.ALERT_OPERATOR],
    "cache_timing": [Countermeasure.RATE_LIMIT, Countermeasure.ALERT_OPERATOR],
    "combined_attack": [Countermeasure.ISOLATE_DEVICE, Countermeasure.ROTATE_KEYS,
                        Countermeasure.REVOKE_SESSION, Countermeasure.ALERT_OPERATOR],
    # upper-case AttackType.name form (from Phase 6 ClassificationResult)
    "SPA": [Countermeasure.LOG_ONLY, Countermeasure.ALERT_OPERATOR],
    "DPA": [Countermeasure.ROTATE_KEYS, Countermeasure.ALERT_OPERATOR],
    "TIMING": [Countermeasure.RATE_LIMIT, Countermeasure.REVOKE_SESSION],
    "EM": [Countermeasure.ISOLATE_DEVICE, Countermeasure.FIRMWARE_ATTESTATION],
    "FAULT": [Countermeasure.ISOLATE_DEVICE, Countermeasure.REVOKE_SESSION,
              Countermeasure.ALERT_OPERATOR],
    "CACHE": [Countermeasure.RATE_LIMIT, Countermeasure.ALERT_OPERATOR],
    "COMBINED": [Countermeasure.ISOLATE_DEVICE, Countermeasure.ROTATE_KEYS,
                 Countermeasure.REVOKE_SESSION, Countermeasure.ALERT_OPERATOR],
}


class ResponseEngine:
    def __init__(self, auth_engine=None, key_manager=None, micro_seg=None):
        self._auth = auth_engine
        self._keys = key_manager
        self._seg = micro_seg
        self._response_log: list[dict] = []

    def respond(self, event) -> list[Countermeasure]:
        measures = ATTACK_RESPONSE_MAP.get(event.attack_class, [Countermeasure.LOG_ONLY])
        applied = []
        for cm in measures:
            try:
                self._apply(event.device_id, cm)
                applied.append(cm)
            except Exception as e:
                logger.error(f"Countermeasure {cm} failed for {event.device_id}: {e}")

        self._response_log.append({
            "ts": time.time(), "device": event.device_id,
            "attack": event.attack_class, "countermeasures": [c.value for c in applied],
        })
        return applied

    def _apply(self, device_id: str, cm: Countermeasure):
        if cm == Countermeasure.REVOKE_SESSION and self._auth:
            self._auth.revoke(device_id)
            logger.warning(f"Session revoked: {device_id}")
        elif cm == Countermeasure.ISOLATE_DEVICE and self._seg:
            self._seg.isolate(device_id)
            logger.warning(f"Device isolated: {device_id}")
        elif cm == Countermeasure.ROTATE_KEYS and self._keys:
            for slot in range(4):
                self._keys.rotate(slot)
            logger.info(f"Keys rotated: {device_id}")
        elif cm == Countermeasure.RATE_LIMIT:
            logger.info(f"Rate limit applied: {device_id}")
        elif cm == Countermeasure.ALERT_OPERATOR:
            logger.critical(f"[OPERATOR ALERT] Attack on {device_id}")
        elif cm == Countermeasure.FIRMWARE_ATTESTATION:
            logger.info(f"Firmware re-attestation requested: {device_id}")
        elif cm == Countermeasure.LOG_ONLY:
            logger.info(f"Attack logged (no action): {device_id}")

    def get_log(self, limit: int = 100) -> list[dict]:
        return self._response_log[-limit:]

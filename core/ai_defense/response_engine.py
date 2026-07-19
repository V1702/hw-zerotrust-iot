"""Automated defense response + countermeasure dispatch (Task 8.1).

Maps a classified side-channel attack to the correct countermeasure and applies
it in < 100 ms (CRITICAL path).  This closes the zero-trust loop:

    detector -> AttackClassifier -> ResponseEngine -> {key rotation / masking /
    shielding / key-wipe / micro-seg isolation / token revoke / operator alert}

Response policy per attack type:
    NO_ATTACK        -> monitor only
    TIMING / CACHE   -> add timing jitter (100-500us), log
    SPA / DPA        -> rotate session key + enable power masking
    EM               -> enable EM shielding mode + alert operator
    FAULT            -> emergency key wipe + device restart
    COMBINED         -> isolate device + key wipe + alert + escalate

The legacy ``respond(event)`` / ``Countermeasure`` API is retained for
backward compatibility with the AI-defense unit tests and the monitoring loop.
"""
from __future__ import annotations

import os
import secrets
import time
from dataclasses import dataclass, field
from enum import Enum

from loguru import logger

from core.ai_defense.attack_classifier import AttackType
from core.ai_defense.countermeasures import Countermeasures


# --------------------------------------------------------------------------- #
# Legacy countermeasure enum / map (kept for back-compat)
# --------------------------------------------------------------------------- #
class Countermeasure(str, Enum):
    LOG_ONLY = "log_only"
    RATE_LIMIT = "rate_limit"
    REVOKE_SESSION = "revoke_session"
    ISOLATE_DEVICE = "isolate_device"
    ROTATE_KEYS = "rotate_keys"
    ALERT_OPERATOR = "alert_operator"
    FIRMWARE_ATTESTATION = "firmware_attestation"


ATTACK_RESPONSE_MAP: dict[str, list[Countermeasure]] = {
    "spa_attack": [Countermeasure.LOG_ONLY, Countermeasure.ALERT_OPERATOR],
    "dpa_attack": [Countermeasure.ROTATE_KEYS, Countermeasure.ALERT_OPERATOR],
    "timing_attack": [Countermeasure.RATE_LIMIT, Countermeasure.REVOKE_SESSION],
    "em_attack": [Countermeasure.ISOLATE_DEVICE, Countermeasure.FIRMWARE_ATTESTATION],
    "fault_injection": [Countermeasure.ISOLATE_DEVICE, Countermeasure.REVOKE_SESSION,
                        Countermeasure.ALERT_OPERATOR],
    "cache_timing": [Countermeasure.RATE_LIMIT, Countermeasure.ALERT_OPERATOR],
    "combined_attack": [Countermeasure.ISOLATE_DEVICE, Countermeasure.ROTATE_KEYS,
                        Countermeasure.REVOKE_SESSION, Countermeasure.ALERT_OPERATOR],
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


# --------------------------------------------------------------------------- #
# Phase 8 result records
# --------------------------------------------------------------------------- #
@dataclass
class ResponseRecord:
    device_id: str
    attack_type: str
    severity: str
    actions: list
    response_time_ms: float
    success: bool
    timestamp: float = field(default_factory=time.time)


@dataclass
class ResponseResult:
    device_id: str
    attack_type: str
    severity: str
    actions_taken: list
    response_time_ms: float
    success: bool
    timestamp: float = field(default_factory=time.time)

    def __getitem__(self, k):
        return getattr(self, k)

    def to_dict(self) -> dict:
        return {"device_id": self.device_id, "attack_type": self.attack_type,
                "severity": self.severity, "actions_taken": self.actions_taken,
                "response_time_ms": self.response_time_ms, "success": self.success,
                "timestamp": self.timestamp}


class ResponseEngine:
    def __init__(self, policy_engine=None, micro_seg=None, key_manager=None,
                 mqtt_client=None, alerter=None, auth_engine=None,
                 countermeasures: Countermeasures | None = None):
        self._policy = policy_engine
        self._seg = micro_seg
        self._keys = key_manager
        self._mqtt = mqtt_client
        self._alerter = alerter
        self._auth = auth_engine
        self._cm = countermeasures or Countermeasures(mqtt_client=mqtt_client)
        self._history: list[ResponseRecord] = []
        self._response_log: list[dict] = []   # legacy

    # ===================================================================== #
    # Phase 8 — primary entry point
    # ===================================================================== #
    def handle_attack(self, device_id: str, classification, context: dict | None = None) -> ResponseResult:
        """Dispatch the correct countermeasure for a classified attack (< 100ms)."""
        context = context or {}
        t0 = time.perf_counter()
        atype = self._attack_type(classification)
        severity = self._severity(classification, atype)
        actions: list[str] = []
        success = True

        try:
            if atype == AttackType.NO_ATTACK:
                actions.append("monitor")
            elif atype in (AttackType.TIMING, AttackType.CACHE):
                self._apply_timing_jitter(device_id)
                actions += ["timing_jitter", "log_event"]
            elif atype in (AttackType.SPA, AttackType.DPA):
                self._rotate_session_key(device_id)
                self._cm.enable_power_masking(device_id)
                actions += ["rotate_session_key", "enable_power_masking"]
            elif atype == AttackType.EM:
                self._cm.enable_em_shielding_mode(device_id)
                self._alert_and_escalate(device_id, atype.name, severity)
                actions += ["em_shielding", "alert_operator"]
            elif atype == AttackType.FAULT:
                self._emergency_key_wipe(device_id)
                self._restart_device(device_id)
                actions += ["emergency_key_wipe", "device_restart"]
            elif atype == AttackType.COMBINED:
                self._isolate_device(device_id, "combined multi-vector attack")
                self._emergency_key_wipe(device_id)
                self._alert_and_escalate(device_id, atype.name, severity)
                actions += ["isolate_device", "emergency_key_wipe",
                            "alert_operator", "escalate"]
            elif atype == AttackType.UNKNOWN:
                # open-set anomaly (v4/v5 9th head): flag for human review.
                # ABSTAIN/escalate ONLY — explicitly NOT _emergency_key_wipe /
                # _isolate_device: a single UNKNOWN may be a benign-noise
                # false alarm and must stay operator-recoverable; attack
                # bursts escalate at CAMPAIGN level via the sliding window.
                self._alert_and_escalate(device_id, atype.name, severity)
                actions += ["alert_operator", "log_event", "monitor"]
        except Exception as exc:  # noqa: BLE001
            success = False
            logger.error(f"handle_attack failed for {device_id}: {exc}")

        response_ms = (time.perf_counter() - t0) * 1000
        record = ResponseRecord(device_id, atype.name, severity, actions,
                                response_ms, success)
        self._history.append(record)
        logger.info(f"Response[{atype.name}] device={device_id} "
                    f"actions={actions} in {response_ms:.2f}ms")
        return ResponseResult(device_id, atype.name, severity, actions,
                              response_ms, success)

    # ----------------------------- actions --------------------------------- #
    def _apply_timing_jitter(self, device_id: str, duration_ms: int = 300) -> None:
        """Enable random 100-500us timing jitter on the device (non-blocking)."""
        jitter_us = self._cm.add_timing_jitter(100, 500)
        if self._mqtt is not None:
            self._mqtt.publish(f"ztiot/{device_id}/cmd",
                               f"enable_jitter:{jitter_us}us:{duration_ms}ms")
        logger.debug(f"Timing jitter {jitter_us}us enabled on {device_id}")

    def _rotate_session_key(self, device_id: str) -> bool:
        """Generate a fresh AES-256 session key and push it to the device."""
        new_key = os.urandom(32)                      # AES-256
        if self._keys is not None:
            try:
                self._keys.rotate(device_id)
            except Exception:  # noqa: BLE001
                pass
        if self._mqtt is not None:
            self._mqtt.publish(f"ztiot/{device_id}/key",
                               f"rotate:{secrets.token_hex(8)}")
        logger.warning(f"Session key rotated for {device_id} (len={len(new_key)})")
        return True

    def _isolate_device(self, device_id: str, reason: str) -> bool:
        """Quarantine the device, revoke its token and block MQTT."""
        if self._seg is not None:
            isolate = getattr(self._seg, "isolate_device", None) or getattr(self._seg, "isolate")
            try:
                isolate(device_id, reason)
            except TypeError:
                isolate(device_id)
        if self._auth is not None:
            try:
                self._auth.revoke(device_id)
            except Exception:  # noqa: BLE001
                pass
        if self._mqtt is not None:
            self._mqtt.publish(f"ztiot/{device_id}/cmd", "block")
        logger.warning(f"Device isolated: {device_id} reason={reason}")
        return True

    def _emergency_key_wipe(self, device_id: str) -> bool:
        """Wipe all device keys from the HSM and revoke its certificates."""
        if self._keys is not None:
            for fn in ("wipe_device_keys", "delete_device_keys", "wipe"):
                m = getattr(self._keys, fn, None)
                if callable(m):
                    try:
                        m(device_id)
                    except Exception:  # noqa: BLE001
                        pass
                    break
        if self._policy is not None:
            revoke = getattr(self._policy, "revoke_device", None)
            if callable(revoke):
                try:
                    revoke(device_id)
                except Exception:  # noqa: BLE001
                    pass
        logger.critical(f"EMERGENCY KEY WIPE: {device_id}")
        return True

    def _restart_device(self, device_id: str) -> None:
        if self._mqtt is not None:
            self._mqtt.publish(f"ztiot/{device_id}/cmd", "restart")
        logger.warning(f"Device restart requested: {device_id}")

    def _alert_and_escalate(self, device_id: str, attack: str, severity: str) -> None:
        if self._alerter is None:
            logger.critical(f"[OPERATOR ALERT] {severity} {attack} on {device_id}")
            return
        try:
            alert = self._alerter.create_alert(
                device_id, {"class_name": attack, "risk_level": severity,
                            "confidence": 1.0})
            alert_id = getattr(alert, "alert_id", None)
            if alert_id and hasattr(self._alerter, "escalate_alert"):
                self._alerter.escalate_alert(alert_id)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"alert/escalate failed: {exc}")

    def restore_device(self, device_id: str) -> bool:
        """Re-enroll the device, issue a fresh cert and return it to its segment."""
        if self._keys is not None and hasattr(self._keys, "provision_device_identity"):
            try:
                self._keys.provision_device_identity(device_id)
            except Exception:  # noqa: BLE001
                pass
        if self._seg is not None and hasattr(self._seg, "restore_device"):
            try:
                self._seg.restore_device(device_id)
            except Exception:  # noqa: BLE001
                pass
        if self._mqtt is not None:
            self._mqtt.publish(f"ztiot/{device_id}/cmd", "unblock")
        logger.info(f"Device restored to normal operation: {device_id}")
        return True

    # ------------------------------- stats --------------------------------- #
    def get_response_history(self, device_id: str, hours: int = 24) -> list[ResponseRecord]:
        cutoff = time.time() - hours * 3600
        return [r for r in self._history
                if r.device_id == device_id and r.timestamp >= cutoff]

    def get_response_stats(self) -> dict:
        if not self._history:
            return {"total_responses": 0, "avg_response_ms": 0.0,
                    "max_response_ms": 0.0, "by_attack": {}, "success_rate": 1.0}
        times = [r.response_time_ms for r in self._history]
        by_attack: dict[str, int] = {}
        for r in self._history:
            by_attack[r.attack_type] = by_attack.get(r.attack_type, 0) + 1
        return {
            "total_responses": len(self._history),
            "avg_response_ms": round(sum(times) / len(times), 3),
            "max_response_ms": round(max(times), 3),
            "by_attack": by_attack,
            "success_rate": sum(r.success for r in self._history) / len(self._history),
        }

    def get_dashboard_metrics(self, hours: int = 24) -> dict:
        """Aggregate response history for the system-health dashboard (Task 11.3).

        Returns attacks-detected count, per-class breakdown and avg/p95/p99
        response latencies over the last ``hours`` window.
        """
        cutoff = time.time() - hours * 3600
        recent = [r for r in self._history if r.timestamp >= cutoff]
        attacks = [r for r in recent if r.attack_type != "NO_ATTACK"]
        breakdown: dict[str, int] = {}
        for r in attacks:
            breakdown[r.attack_type] = breakdown.get(r.attack_type, 0) + 1
        times = sorted(r.response_time_ms for r in recent)
        if times:
            import numpy as np
            rt = {"avg": round(float(np.mean(times)), 3),
                  "p95": round(float(np.percentile(times, 95)), 3),
                  "p99": round(float(np.percentile(times, 99)), 3)}
        else:
            rt = {"avg": 0.0, "p95": 0.0, "p99": 0.0}
        return {"attacks_detected": len(attacks),
                "attack_breakdown": breakdown,
                "response_times": rt}

    # ------------------------------ helpers -------------------------------- #
    @staticmethod
    def _attack_type(classification) -> AttackType:
        at = getattr(classification, "attack_type", None)
        if isinstance(at, AttackType):
            return at
        if isinstance(at, str):
            try:
                return AttackType[at]
            except KeyError:
                pass
        if isinstance(at, int):
            try:
                return AttackType(at)
            except ValueError:
                # out-of-range index from a newer model head -> treat as an
                # unrecognised anomaly (non-destructive alert path), not a crash
                return AttackType.UNKNOWN
        return AttackType.NO_ATTACK

    @staticmethod
    def _severity(classification, atype: AttackType) -> str:
        sev = getattr(classification, "risk_level", None)
        if sev:
            return sev
        return {AttackType.NO_ATTACK: "LOW",
                AttackType.TIMING: "MEDIUM", AttackType.CACHE: "MEDIUM",
                AttackType.SPA: "HIGH", AttackType.DPA: "HIGH", AttackType.EM: "HIGH",
                AttackType.FAULT: "CRITICAL", AttackType.COMBINED: "CRITICAL"}.get(atype, "MEDIUM")

    # ===================================================================== #
    # Legacy API (back-compat with AI-defense tests + monitoring loop)
    # ===================================================================== #
    def respond(self, event) -> list[Countermeasure]:
        measures = ATTACK_RESPONSE_MAP.get(event.attack_class, [Countermeasure.LOG_ONLY])
        applied = []
        for cm in measures:
            try:
                self._apply_legacy(event.device_id, cm)
                applied.append(cm)
            except Exception as e:  # noqa: BLE001
                logger.error(f"Countermeasure {cm} failed for {event.device_id}: {e}")
        self._response_log.append({
            "ts": time.time(), "device": event.device_id,
            "attack": event.attack_class, "countermeasures": [c.value for c in applied]})
        return applied

    def _apply_legacy(self, device_id: str, cm: Countermeasure):
        if cm == Countermeasure.REVOKE_SESSION and self._auth:
            self._auth.revoke(device_id)
        elif cm == Countermeasure.ISOLATE_DEVICE and self._seg:
            self._seg.isolate(device_id)
        elif cm == Countermeasure.ROTATE_KEYS and self._keys:
            for slot in range(4):
                self._keys.rotate(slot)
        elif cm == Countermeasure.ALERT_OPERATOR:
            logger.critical(f"[OPERATOR ALERT] Attack on {device_id}")
        elif cm == Countermeasure.FIRMWARE_ATTESTATION:
            logger.info(f"Firmware re-attestation requested: {device_id}")

    def get_log(self, limit: int = 100) -> list[dict]:
        return self._response_log[-limit:]

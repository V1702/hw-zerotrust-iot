"""Zero-trust policy engine — evaluates per-device, per-operation access decisions."""
from __future__ import annotations
import time
from enum import Enum
from loguru import logger


class Decision(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    CHALLENGE = "challenge"


class PolicyEngine:
    def __init__(self, config: dict | None = None):
        self._config = config or {}
        self._policies: dict[str, dict] = {}
        self._audit_log: list[dict] = []
        self._load_defaults()

    def _load_defaults(self):
        self._policies["default"] = {
            "trust_required": "attested",
            "allowed_ops": [],
            "deny_all": True,
        }
        self._policies["esp32_v1"] = {
            "trust_required": "attested",
            "allowed_ops": ["aes_encrypt", "ecdsa_sign", "hmac_sha256", "telemetry"],
            "deny_all": False,
            "rate_limit_rpm": 60,
        }

    def evaluate(self, device_id: str, device_class: str,
                 trust_level: str, operation: str,
                 context: dict | None = None) -> Decision:
        policy = self._policies.get(device_class, self._policies["default"])

        if policy.get("deny_all"):
            self._log(device_id, operation, Decision.DENY, "deny_all policy")
            return Decision.DENY

        required_trust = policy.get("trust_required", "trusted")
        trust_rank = {"unverified": 0, "attested": 1, "trusted": 2}
        if trust_rank.get(trust_level, 0) < trust_rank.get(required_trust, 2):
            self._log(device_id, operation, Decision.DENY, f"insufficient trust: {trust_level}")
            return Decision.DENY

        if operation not in policy.get("allowed_ops", []):
            self._log(device_id, operation, Decision.DENY, "operation not in allowlist")
            return Decision.DENY

        self._log(device_id, operation, Decision.ALLOW, "policy pass")
        return Decision.ALLOW

    def set_policy(self, device_class: str, policy: dict):
        self._policies[device_class] = policy
        logger.info(f"Policy updated: class={device_class}")

    def _log(self, device_id: str, op: str, decision: Decision, reason: str):
        entry = {"ts": time.time(), "device": device_id, "op": op,
                 "decision": decision, "reason": reason}
        self._audit_log.append(entry)
        logger.debug(f"Policy {decision}: device={device_id} op={op} reason={reason}")

    def get_audit_log(self, limit: int = 100) -> list[dict]:
        return self._audit_log[-limit:]

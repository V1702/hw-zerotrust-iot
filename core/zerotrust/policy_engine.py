"""Zero-trust policy engine — declarative, per-device access control (Task 4.1).

Policies are authored in YAML (see ``config/policies/*.yaml``) and matched
against device actions of the form ``"<verb>:<topic>"`` (e.g.
``"publish:sensors/room1/temperature"``).  Topic patterns use MQTT-style
wildcards: ``+`` matches a single level and ``#`` matches the remaining levels.

Evaluation is deny-biased ("deny wins"): if any applicable policy denies an
action it is denied, even if another policy would allow it.  Every decision is
scored (0.0-1.0 risk) and written to an audit trail.
"""
from __future__ import annotations

import dataclasses
import re
import time
from dataclasses import dataclass, field

import yaml
from loguru import logger

DEFAULT_RATE_LIMIT_RPM = 60


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #
@dataclass
class Policy:
    id: str
    name: str
    device_type: str
    trust_level: list[str] = field(default_factory=list)
    allowed_actions: list[str] = field(default_factory=list)
    denied_actions: list[str] = field(default_factory=list)
    network: dict = field(default_factory=dict)
    time_constraints: dict = field(default_factory=dict)
    anomaly_thresholds: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> "Policy":
        return cls(
            id=d["id"],
            name=d.get("name", d["id"]),
            device_type=d.get("device_type", "*"),
            trust_level=list(d.get("trust_level", [])),
            allowed_actions=list(d.get("allowed_actions", [])),
            denied_actions=list(d.get("denied_actions", [])),
            network=dict(d.get("network", {})),
            time_constraints=dict(d.get("time_constraints", {})),
            anomaly_thresholds=dict(d.get("anomaly_thresholds", {})),
        )


@dataclass
class PolicyDecision:
    allow: bool
    policy_id: str
    reason: str
    risk_score: float

    # dict-style access so callers can do ``decision["allow"]``.
    def __getitem__(self, key: str):
        return getattr(self, key)

    def get(self, key: str, default=None):
        return getattr(self, key, default)

    def to_dict(self) -> dict:
        return {"allow": self.allow, "policy_id": self.policy_id,
                "reason": self.reason, "risk_score": self.risk_score}


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #
class PolicyEngine:
    def __init__(self, policy_file: str | None = "config/policies/default_policies.yaml",
                 trust_states=None):
        self._policies: dict[str, Policy] = {}
        #: R1: per-device TrustStateMachine (see attach_trust_states).
        self._trust = trust_states
        self._device_types: dict[str, str] = {}      # device_id -> device_type
        self._rate_state: dict[tuple, list[float]] = {}
        self._audit: list[dict] = []
        # Best-effort auto-load so PolicyEngine() is usable out of the box
        # (gateway DI / fixtures). Explicit load_policies() replaces this set.
        if policy_file:
            try:
                self.load_policies(policy_file)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"PolicyEngine auto-load skipped: {exc}")

    # ------------------------------ loading -------------------------------- #
    def load_policies(self, policy_file: str) -> list[Policy]:
        """Load (replace) the policy set from a YAML file."""
        with open(policy_file, "r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh) or {}
        policies = [Policy.from_dict(p) for p in doc.get("policies", [])]
        self._policies = {p.id: p for p in policies}
        logger.info(f"Loaded {len(policies)} policies from {policy_file}")
        return policies

    def attach_trust_states(self, trust_states) -> None:
        """R1: gate every decision on the device's Section K trust state."""
        self._trust = trust_states

    # --------------------------- registration ------------------------------ #
    def register_device(self, device_id: str, device_type: str) -> None:
        self._device_types[device_id] = device_type

    # ------------------------------ CRUD ----------------------------------- #
    def add_policy(self, policy: Policy) -> bool:
        if policy.id in self._policies:
            return False
        self._policies[policy.id] = policy
        logger.info(f"Policy added: {policy.id}")
        return True

    def remove_policy(self, policy_id: str) -> bool:
        if policy_id not in self._policies:
            return False
        del self._policies[policy_id]
        logger.info(f"Policy removed: {policy_id}")
        return True

    def update_policy(self, policy_id: str, updates: dict) -> bool:
        policy = self._policies.get(policy_id)
        if not policy:
            return False
        known = {f.name for f in dataclasses.fields(policy)}
        for key, value in updates.items():
            if key in known:
                setattr(policy, key, value)
        logger.info(f"Policy updated: {policy_id} fields={list(updates)}")
        return True

    def get_device_policies(self, device_id: str) -> list[Policy]:
        """Return policies applicable to a device.

        A device is matched to policies either by explicit registration
        (:meth:`register_device`) or by a name heuristic — the leading
        alphabetic token of the device id appearing in the policy's
        ``device_type`` (e.g. ``sensor_001`` -> ``temperature_sensor``).
        """
        dtype = self._device_types.get(device_id)
        if dtype:
            return [p for p in self._policies.values()
                    if p.device_type == dtype or p.device_type == "*"]
        m = re.match(r"[a-zA-Z]+", device_id)
        token = m.group(0).lower() if m else ""
        if token:
            hits = [p for p in self._policies.values()
                    if token in p.device_type.lower()]
            if hits:
                return hits
        return []

    # ---------------------------- evaluation ------------------------------- #
    def evaluate(self, device_id: str, action: str, context: dict | None = None) -> PolicyDecision:
        """Evaluate ``action`` for ``device_id`` and return a PolicyDecision."""
        context = context or {}
        gate = self._trust_gate(device_id, action)
        if gate is not None:
            decision = PolicyDecision(
                allow=False, policy_id="TRUST-STATE", reason=gate,
                risk_score=self.calculate_risk_score(device_id, action, context))
            self.audit_log(decision)
            return decision
        trust = context.get("trust_level", "unknown")
        candidates = self.get_device_policies(device_id) or list(self._policies.values())

        matches: list[tuple[Policy, bool, str]] = []
        for policy in candidates:
            if policy.trust_level and trust not in policy.trust_level:
                continue
            if self._matches_any(action, policy.denied_actions):
                matches.append((policy, False, "action explicitly denied by policy"))
            elif self._matches_any(action, policy.allowed_actions):
                if not self._within_time_constraints(policy):
                    matches.append((policy, False, "outside permitted time window"))
                else:
                    matches.append((policy, True, "action permitted by policy"))

        # deny wins
        denies = [m for m in matches if not m[1]]
        if denies:
            policy, allow, reason = denies[0]
        elif matches:
            policy, allow, reason = matches[0]
        else:
            policy, allow, reason = (None, False, "no matching policy (default deny)")

        risk = self.calculate_risk_score(device_id, action, context)
        decision = PolicyDecision(
            allow=allow,
            policy_id=policy.id if policy else "DEFAULT-DENY",
            reason=reason,
            risk_score=risk,
        )
        self.audit_log(decision)
        return decision

    def _trust_gate(self, device_id: str, action: str) -> str | None:
        """Deny reason from the device's trust state, or None to evaluate the
        policies as before. Section K: sensitive actions denied in DEGRADED;
        R1 scope: everything denied in QUARANTINED / QUARANTINED_PENDING /
        REVOKED (credential revoked, quarantine segment)."""
        if self._trust is None or not self._trust.known(device_id):
            return None
        from core.zerotrust.trust_state import DENY_ALL, TrustState
        st = self._trust.state(device_id)
        if st in DENY_ALL:
            return f"trust state {st.value}: all actions denied"
        if st is TrustState.DEGRADED and self._matches_any(
                action, list(self._trust.config.sensitive_actions)):
            return "trust state DEGRADED: sensitive action denied"
        return None

    def calculate_risk_score(self, device_id: str, action: str,
                             context: dict | None = None) -> float:
        """Heuristic risk score in [0.0, 1.0], WITH a side-channel term (R1).

            risk = min(1, max(0, base + w * sc))

        ``base`` is the pre-R1 heuristic below (trust level, explicitly denied
        action, time window, unregistered device). ``sc`` in [0, 1] is the
        device's side-channel term from the TrustStateMachine:
        ``min(1, max(n_short/T_short, n_long/T_long))``, the fraction of the way
        to each consensus rung. ``w`` = ``risk.side_channel_weight`` in
        config/r1_consensus.yaml. Monotonic non-decreasing in ``sc``. With no
        trust machine attached sc = 0 and the score is exactly the old one.
        A caller may pass ``context["side_channel_term"]`` to override sc.
        """
        context = context or {}
        trust = context.get("trust_level", "unknown")
        score = {"hardware": 0.1, "software": 0.35, "unknown": 0.7}.get(trust, 0.7)

        candidates = self.get_device_policies(device_id) or list(self._policies.values())
        if any(self._matches_any(action, p.denied_actions) for p in candidates):
            score += 0.3
        if not any(self._within_time_constraints(p) for p in candidates) and candidates:
            score += 0.1
        # an unregistered / unknown device carries extra risk
        if not self.get_device_policies(device_id):
            score += 0.1
        base = max(0.0, min(1.0, score))
        sc = context.get("side_channel_term")
        if sc is None:
            sc = self._trust.side_channel_term(device_id) if self._trust else 0.0
        weight = (self._trust.config.side_channel_weight if self._trust
                  else float(context.get("side_channel_weight", 0.0)))
        from core.zerotrust.trust_state import risk_score
        return risk_score(base, sc, weight)

    # --------------------------- rate limiting ----------------------------- #
    def enforce_rate_limit(self, device_id: str, action: str) -> bool:
        """Return ``True`` if the device is within its per-minute message budget."""
        limit = DEFAULT_RATE_LIMIT_RPM
        for policy in self.get_device_policies(device_id):
            thr = policy.anomaly_thresholds.get("max_messages_per_minute")
            if thr:
                limit = int(thr)
                break
        now = time.time()
        key = (device_id, action.split(":", 1)[0])
        window = [t for t in self._rate_state.get(key, []) if now - t < 60.0]
        window.append(now)
        self._rate_state[key] = window
        allowed = len(window) <= limit
        if not allowed:
            logger.warning(f"Rate limit exceeded: device={device_id} action={action}")
        return allowed

    # ------------------------------ audit ---------------------------------- #
    def audit_log(self, decision: PolicyDecision) -> None:
        entry = {"ts": time.time(), "policy_id": decision.policy_id,
                 "allow": decision.allow, "reason": decision.reason,
                 "risk_score": decision.risk_score}
        self._audit.append(entry)
        logger.debug(f"Policy {'ALLOW' if decision.allow else 'DENY'}: "
                     f"{decision.policy_id} ({decision.reason}) risk={decision.risk_score}")

    def get_audit_log(self, limit: int = 100) -> list[dict]:
        return self._audit[-limit:]

    @property
    def policies(self) -> list[Policy]:
        return list(self._policies.values())

    # ------------------------------ helpers -------------------------------- #
    def _matches_any(self, action: str, patterns: list[str]) -> bool:
        return any(self._match_action(action, p) for p in patterns)

    @staticmethod
    def _match_action(action: str, pattern: str) -> bool:
        """Match ``verb:topic`` against an MQTT-wildcard pattern."""
        if pattern in ("#", "*", "*:#"):
            return True
        a_verb, _, a_topic = action.partition(":")
        p_verb, _, p_topic = pattern.partition(":")
        if p_verb not in ("*", "+") and p_verb != a_verb:
            return False
        return PolicyEngine._match_topic(a_topic, p_topic)

    @staticmethod
    def _match_topic(topic: str, pattern: str) -> bool:
        a = topic.split("/")
        p = pattern.split("/")
        for i, seg in enumerate(p):
            if seg == "#":
                return True
            if i >= len(a):
                return False
            if seg == "+":
                continue
            if seg != a[i]:
                return False
        return len(a) == len(p)

    def _within_time_constraints(self, policy: Policy) -> bool:
        tc = policy.time_constraints
        if not tc:
            return True
        now = time.localtime()
        hours = tc.get("allowed_hours", "00-23")
        try:
            lo, hi = (int(x) for x in str(hours).split("-"))
            if not (lo <= now.tm_hour <= hi):
                return False
        except (ValueError, TypeError):
            pass
        days = tc.get("allowed_days")
        if days:
            dname = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][now.tm_wday]
            if dname not in [d.lower() for d in days]:
                return False
        return True

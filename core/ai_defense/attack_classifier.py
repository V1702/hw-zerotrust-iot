"""Attack classifier — maps a feature vector to an attack type + response (Task 6.2).

Wraps the CNN-LSTM inference engine with severity scoring and a recommended
zero-trust response action, completing the detection->response side of the
closed-loop defense (classifier -> ResponseEngine -> auth revoke / micro-seg
isolate).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum

import numpy as np
from loguru import logger

from core import model_registry as _model_registry

#: Resolved from the single ZT_MODEL_VERSION switch (core/model_registry.py);
#: v1 when unset, so the default is unchanged from before Workstream B3.
#: ``AttackClassifier(model_path=None)`` re-resolves at construction time, which
#: is what lets a test or an operator flip the model without an import reload.
DEFAULT_MODEL = _model_registry.active_model_path()


class AttackType(Enum):
    NO_ATTACK = 0
    SPA = 1          # Simple Power Analysis
    DPA = 2          # Differential Power Analysis
    TIMING = 3       # Timing Attack
    EM = 4           # Electromagnetic
    FAULT = 5        # Fault Injection
    CACHE = 6        # Cache Timing
    COMBINED = 7     # Multi-vector
    UNKNOWN = 8      # open-set anomaly head (v4/v5 9-class models): an
                     # unrecognised anomaly flagged for human review — an
                     # ABSTAIN/escalate class, never a destructive response
                     # (it may be a benign false alarm; campaign-level bursts
                     # escalate via the sliding-window detector)


# severity per attack type
_SEVERITY = {
    AttackType.NO_ATTACK: "LOW",
    AttackType.SPA: "MEDIUM",
    AttackType.DPA: "HIGH",
    AttackType.TIMING: "MEDIUM",
    AttackType.EM: "HIGH",
    AttackType.FAULT: "CRITICAL",
    AttackType.CACHE: "MEDIUM",
    AttackType.COMBINED: "CRITICAL",
    AttackType.UNKNOWN: "MEDIUM",
}


class ResponseAction(str, Enum):
    MONITOR = "monitor"
    RATE_LIMIT = "rate_limit"
    REVOKE_SESSION = "revoke_session"
    ROTATE_KEYS = "rotate_keys"
    ISOLATE_DEVICE = "isolate_device"
    ALERT_OPERATOR = "alert_operator"


# recommended action by severity
_ACTION_BY_SEVERITY = {
    "LOW": ResponseAction.MONITOR,
    "MEDIUM": ResponseAction.RATE_LIMIT,
    "HIGH": ResponseAction.REVOKE_SESSION,
    "CRITICAL": ResponseAction.ISOLATE_DEVICE,
}

# per-type overrides: UNKNOWN is monitor+alert (abstain/escalate), never a
# rate-limit/revoke/isolate — it may be a benign-noise false alarm
_ACTION_BY_TYPE = {
    AttackType.UNKNOWN: ResponseAction.ALERT_OPERATOR,
}


@dataclass
class ClassificationResult:
    attack_type: AttackType
    confidence: float
    risk_level: str
    action: ResponseAction = ResponseAction.MONITOR
    all_probs: dict = field(default_factory=dict)
    latency_ms: float = 0.0

    # dict-style access so callers / verifiers can use ``result["attack_type"]``
    def __getitem__(self, key):
        return getattr(self, key)

    def __contains__(self, key):
        return hasattr(self, key)

    def get(self, key, default=None):
        return getattr(self, key, default)

    def to_dict(self) -> dict:
        return {"attack_type": self.attack_type.name, "confidence": self.confidence,
                "risk_level": self.risk_level, "action": self.action.value,
                "latency_ms": self.latency_ms}


# legacy event kept for the AI-defense ResponseEngine + its tests
@dataclass
class AttackEvent:
    device_id: str
    attack_class: str
    confidence: float
    timestamp: float = field(default_factory=time.time)
    trace_id: str = ""
    mitigated: bool = False


class AttackClassifier:
    def __init__(self, model_path: str | None = None,
                 inference_engine=None, confidence_threshold: float = 0.5,
                 version: str | None = None):
        # None -> re-resolve the ZT_MODEL_VERSION switch now, so flipping the env
        # does not require reimporting this module.
        self._model_path = model_path or _model_registry.active_model_path()
        self._engine = inference_engine
        self._threshold = confidence_threshold
        self._version = version or _model_registry.active_version()

    # --------------------------- engine plumbing --------------------------- #
    def _ensure_engine(self):
        if self._engine is None:
            from core.ai_defense.inference_engine import InferenceEngine
            self._engine = InferenceEngine(self._model_path,
                                           confidence_threshold=self._threshold)
        if not getattr(self._engine, "loaded", True):
            self._engine.load_model()
        return self._engine

    # ------------------------------ classify ------------------------------- #
    def classify(self, feature_vector: np.ndarray) -> ClassificationResult:
        engine = self._ensure_engine()
        pred = engine.predict(np.asarray(feature_vector, dtype=np.float32))
        atype = AttackType(int(pred["attack_index"]))
        severity = self.get_attack_severity(atype)
        result = ClassificationResult(
            attack_type=atype,
            confidence=float(pred["confidence"]),
            risk_level=severity,
            action=_ACTION_BY_TYPE.get(atype, _ACTION_BY_SEVERITY[severity]),
            all_probs=pred.get("all_probs", {}),
            latency_ms=float(pred.get("latency_ms", 0.0)),
        )
        if atype != AttackType.NO_ATTACK:
            logger.warning(f"ATTACK DETECTED: {atype.name} conf={result.confidence:.3f} "
                           f"risk={severity} action={result.action.value}")
        return result

    def classify_batch(self, features: np.ndarray) -> list[ClassificationResult]:
        return [self.classify(f) for f in np.asarray(features)]

    # ----------------------------- enrichment ------------------------------ #
    def get_attack_severity(self, attack_type: AttackType) -> str:
        return _SEVERITY.get(attack_type, "MEDIUM")

    def get_recommended_action(self, result: ClassificationResult) -> ResponseAction:
        # below the confidence threshold we only monitor, regardless of class
        if result.confidence < self._threshold:
            return ResponseAction.MONITOR
        return result.action

    # --------------------------- model management -------------------------- #
    def update_model(self, new_model_path: str) -> bool:
        """Hot-swap the model without downtime: build the new engine, then swap."""
        from core.ai_defense.inference_engine import InferenceEngine
        try:
            new_engine = InferenceEngine(new_model_path,
                                         confidence_threshold=self._threshold)
            new_engine.load_model()
        except Exception as exc:  # noqa: BLE001
            logger.error(f"update_model failed ({exc}); keeping current model")
            return False
        self._engine = new_engine
        self._model_path = new_model_path
        # bump minor version
        try:
            n = int(self._version.lstrip("v")) + 1
            self._version = f"v{n}"
        except ValueError:
            self._version = "v?"
        logger.info(f"Model hot-swapped -> {new_model_path} ({self._version})")
        return True

    def get_model_version(self) -> str:
        return self._version

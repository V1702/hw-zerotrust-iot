"""FastAPI dependency injection — singleton wiring for the zero-trust gateway.

Every core component (auth, identity, policy, segmentation, response, SLA,
alerting) is constructed lazily and memoised so the whole gateway shares one
coherent in-process state. Heavy objects (RSA keypairs, the AI model) are built
on first use, NOT at import time, so importing ``gateway.api.main`` stays cheap
(keeps the ``/health`` latency check well under budget).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, asdict
from functools import lru_cache
from typing import Optional

from fastapi import Request


# --------------------------------------------------------------------------- #
# Core zero-trust + defense singletons
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=1)
def get_identity_manager():
    from core.zerotrust.identity_manager import IdentityManager
    return IdentityManager()


@lru_cache(maxsize=1)
def get_policy_engine():
    from core.zerotrust.policy_engine import PolicyEngine
    return PolicyEngine()


@lru_cache(maxsize=1)
def get_micro_seg():
    from core.zerotrust.micro_seg import MicroSegmentation
    return MicroSegmentation()


@lru_cache(maxsize=1)
def get_auth_engine():
    """The continuous-verification auth engine (RS256 JWT issuer).

    Wired to the identity manager + policy engine so issued tokens are bound to
    real certificate verification. The RSA signing key is generated here on
    first call.
    """
    from core.zerotrust.auth_engine import AuthEngine
    return AuthEngine(
        policy_engine=get_policy_engine(),
        identity_manager=get_identity_manager(),
    )


@lru_cache(maxsize=1)
def get_sla_monitor():
    from core.ai_defense.sla_monitor import SLAMonitor
    return SLAMonitor()


@lru_cache(maxsize=1)
def get_alerter():
    from core.ai_defense.alerter import SecurityAlerter
    return SecurityAlerter()


@lru_cache(maxsize=1)
def get_response_engine():
    """Automated defense dispatcher (key-rotate/mask/shield/wipe/isolate)."""
    from core.ai_defense.response_engine import ResponseEngine
    return ResponseEngine(
        policy_engine=get_policy_engine(),
        micro_seg=get_micro_seg(),
        alerter=get_alerter(),
        auth_engine=get_auth_engine(),
    )


# --------------------------------------------------------------------------- #
# In-memory device registry (authoritative store is PostgreSQL in production;
# see gateway/db/migrations). This degrades gracefully when no DB is reachable
# so the API + integration tests run without external services.
# --------------------------------------------------------------------------- #
@dataclass
class DeviceRecord:
    device_id: str
    device_class: str = "esp32_v1"
    firmware_hash: str = ""
    trust_level: str = "unverified"
    status: str = "enrolled"          # enrolled | active | isolated
    enrolled_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    cert_thumbprint: str = ""
    attack_history: list = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["online"] = (time.time() - self.last_seen) < 300
        return d


class DeviceRegistry:
    """Thread-safe in-memory device registry with attack-history tracking."""

    def __init__(self) -> None:
        self._devices: dict[str, DeviceRecord] = {}
        self._lock = threading.RLock()

    def enroll(self, device_id: str, device_class: str = "esp32_v1",
               firmware_hash: str = "", cert_thumbprint: str = "") -> DeviceRecord:
        with self._lock:
            rec = self._devices.get(device_id)
            if rec is None:
                rec = DeviceRecord(device_id=device_id)
                self._devices[device_id] = rec
            rec.device_class = device_class
            rec.firmware_hash = firmware_hash
            rec.cert_thumbprint = cert_thumbprint
            rec.status = "enrolled"
            rec.last_seen = time.time()
            return rec

    def get(self, device_id: str) -> Optional[DeviceRecord]:
        with self._lock:
            return self._devices.get(device_id)

    def list(self) -> list[DeviceRecord]:
        with self._lock:
            return list(self._devices.values())

    def set_status(self, device_id: str, status: str) -> Optional[DeviceRecord]:
        with self._lock:
            rec = self._devices.get(device_id)
            if rec:
                rec.status = status
                rec.last_seen = time.time()
            return rec

    def mark_trust(self, device_id: str, trust_level: str) -> None:
        with self._lock:
            rec = self._devices.get(device_id)
            if rec:
                rec.trust_level = trust_level
                rec.last_seen = time.time()

    def add_attack(self, device_id: str, incident: dict) -> None:
        with self._lock:
            rec = self._devices.get(device_id)
            if rec:
                rec.attack_history.append(incident)

    def history(self, device_id: str) -> list[dict]:
        with self._lock:
            rec = self._devices.get(device_id)
            return list(rec.attack_history) if rec else []


@lru_cache(maxsize=1)
def get_device_registry() -> DeviceRegistry:
    return DeviceRegistry()


@lru_cache(maxsize=1)
def get_realtime_feed():
    from gateway.websocket.realtime import RealtimeFeed
    return RealtimeFeed()


# --------------------------------------------------------------------------- #
# Detector singletons (Workstream D1)
#
# ``start_monitoring()`` used to call ``MonitoringPipeline()`` with no arguments
# inside a bare try/except, so it raised TypeError on every invocation and the
# live pipeline never once constructed. These two providers supply the arguments
# its real signature requires.
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=1)
def get_inference_engine():
    """The live detector. The artefact resolves itself through
    ``core.model_registry.active_model_path()`` — never pass a path here, or the
    single ZT_MODEL_VERSION switch stops being single."""
    from core.ai_defense.inference_engine import InferenceEngine
    return InferenceEngine(confidence_threshold=0.5)


@lru_cache(maxsize=1)
def get_feature_extractor():
    """Trace -> feature vector. The width resolves through
    ``active_feature_version()`` — never pass a width (Workstream invariant 7:
    four harnesses once had 80 baked in and fed v6 an 80-dim vector)."""
    from core.sidechannel.feature_extractor import FeatureExtractor
    return FeatureExtractor()


# --------------------------------------------------------------------------- #
# Authorization (defense-in-depth on top of the middleware's authentication)
# --------------------------------------------------------------------------- #
def require_admin(request: Request):
    """Route guard for the admin API.

    The middleware has already authenticated the bearer (401 otherwise) and put
    its claims on ``request.state.claims``. Admin endpoints additionally require
    an explicit ``scope == "admin"`` claim, which ordinary *device* tokens never
    carry — so no device, at any trust level, can reach the admin surface
    (privilege-escalation is blocked with 403, not just authentication).
    """
    from fastapi import HTTPException
    claims = getattr(request.state, "claims", None)
    if not claims or claims.get("scope") != "admin":
        raise HTTPException(status_code=403, detail="admin privilege required")
    return claims

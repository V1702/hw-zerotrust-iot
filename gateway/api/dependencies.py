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
    """The device CA, on the ONE project hierarchy (R2 item 0).

    The gateway never creates a CA. It binds the project's INTERMEDIATE
    (``ZT_CA_CERT_PATH``, default ``certs/intermediate.crt``) to the HSM -- the
    key is imported into the token once and every signature is made through the
    HSM interface -- and uses the single revocation ledger
    (``ZT_CA_LEDGER_PATH``, default ``certs/crl-db/index.txt``). Anything
    missing raises ``CAConfigError`` and the gateway does not start."""
    import os
    from core.zerotrust.ca_signer import CA_LEDGER_ENV, DEFAULT_LEDGER, load_ca
    from core.zerotrust.identity_manager import IdentityManager
    from core.zerotrust.revocation_ledger import RevocationLedger
    signer = load_ca(get_ca_hsm())
    ledger = RevocationLedger(os.environ.get(CA_LEDGER_ENV) or DEFAULT_LEDGER)
    return IdentityManager(signer, ledger, get_puf_registry())


@lru_cache(maxsize=1)
def get_schr_config():
    from core.zerotrust.schr import load_config
    return load_config()


@lru_cache(maxsize=1)
def get_r2_store():
    """Durable PUF-enrolment / SCHR state. ``ZT_R2_DSN`` selects PostgreSQL (the
    production backend; an unreachable DSN RAISES, there is no silent fallback);
    unset is SQLite (``ZT_R2_SQLITE`` or in-memory) -- fine for a dev box and the
    unit suite, and reported as such by ``backend``."""
    import os
    from core.zerotrust.r2_store import R2Store
    return R2Store(os.environ.get("ZT_R2_DSN") or None,
                   os.environ.get("ZT_R2_SQLITE", ":memory:"))


@lru_cache(maxsize=1)
def get_nonce_store():
    from core.zerotrust.nonce_store import NonceStore
    cfg = get_schr_config()
    return NonceStore(get_key_manager().hsm.get_random, cfg.nonce_ttl_s,
                      cfg.nonce_max_outstanding)


@lru_cache(maxsize=1)
def get_puf_registry():
    from core.zerotrust.puf_registry import PufRegistry
    return PufRegistry(get_key_manager().hsm, get_r2_store(), get_nonce_store())


@lru_cache(maxsize=1)
def get_schr_verifier():
    from core.zerotrust.schr import SchrVerifier
    return SchrVerifier(get_schr_config(), get_puf_registry(), get_r2_store())


@lru_cache(maxsize=1)
def get_schr_service():
    """SCHR verifier + staleness monitor. The enforcement callables resolve the
    ResponseEngine LAZILY (it needs the auth engine, which needs this)."""
    from core.zerotrust.schr import SchrService
    from core.zerotrust.trust_state import TrustState

    from loguru import logger
    from core.ai_defense.response_engine import EnforcementError

    def _enforce(device_id, target, reason):
        # an enforcement failure leaves the device QUARANTINED_PENDING (all
        # access denied, fail closed); it is logged, never swallowed silently,
        # and must not take the sweeper thread or an HTTP request down with it
        try:
            get_response_engine().enforce_schr(device_id, target, reason)
        except EnforcementError as exc:
            logger.error(f"SCHR enforcement left {device_id} fail-closed: {exc}")

    def degrade(device_id, reason):
        _enforce(device_id, TrustState.DEGRADED, reason)

    def quarantine(device_id, reason):
        _enforce(device_id, TrustState.QUARANTINED, reason)

    svc = SchrService(get_schr_config(), get_schr_verifier(), get_trust_states(),
                      degrade, quarantine)
    for device_id in get_r2_store().enrolled_devices():
        svc.track(device_id)
    return svc


@lru_cache(maxsize=1)
def get_trust_states():
    """R1: the per-device Section K trust-state machine (frozen YAML)."""
    from core.zerotrust.trust_state import TrustStateMachine
    return TrustStateMachine()


@lru_cache(maxsize=1)
def get_consensus_tracker():
    """R1: per-device two-rung consensus (config/r1_consensus.yaml)."""
    from core.zerotrust.consensus import ConsensusTracker
    return ConsensusTracker(get_trust_states().config)


@lru_cache(maxsize=1)
def get_policy_engine():
    from core.zerotrust.policy_engine import PolicyEngine
    return PolicyEngine(trust_states=get_trust_states())


#: R2 follow-ups Round 4 (E): DEVICE keys (session keys, imported PUF secrets) live on
#: their OWN token when this names one, so the CA token holds only the CA key.
SESSION_TOKEN_ENV, SESSION_PIN_ENV = "ZT_SESSION_HSM_TOKEN_LABEL", "ZT_SESSION_HSM_PIN"


@lru_cache(maxsize=1)
def get_key_manager():
    """KeyManager on the HSM resolved by ``ZT_HSM_BACKEND`` (sim | pkcs11).

    pkcs11 binds the real token (SoftHSM2 in the R1 container) and raises if it
    cannot -- it never degrades to the software bridge (Workstream D3).
    The token is ``ZT_SESSION_HSM_TOKEN_LABEL`` / ``ZT_SESSION_HSM_PIN`` when set (the
    production CA container: device keys never land on the CA token), else
    ``HSM_TOKEN_LABEL`` / ``HSM_PIN`` (the labs' single token)."""
    import os
    from core.hsm.hsm_interface import HSMInterface
    from core.hsm.key_manager import KeyManager
    label = os.environ.get(SESSION_TOKEN_ENV)
    if label:
        pin = os.environ.get(SESSION_PIN_ENV)
        if not pin:
            raise RuntimeError(f"{SESSION_TOKEN_ENV} is set but {SESSION_PIN_ENV} is not: "
                               f"refusing to fall back to the CA token")
    else:
        label = os.environ.get("HSM_TOKEN_LABEL", "ztiot-token")
        pin = os.environ.get("HSM_PIN", "123456")
    hsm = HSMInterface(pkcs11_lib_path=os.environ.get("ZT_HSM_PKCS11_LIB", ""),
                       token_label=label, pin=pin)
    hsm.connect()
    return KeyManager(hsm)


@lru_cache(maxsize=1)
def get_ca_hsm():
    """The HSM the CA signs with: ``HSM_TOKEN_LABEL`` / ``HSM_PIN``. With a separate
    device token configured it is its OWN session on the CA token, used for CA
    signing only; otherwise it IS the key manager's (one token, the labs)."""
    import os
    if not os.environ.get(SESSION_TOKEN_ENV):
        return get_key_manager().hsm
    from core.hsm.hsm_interface import HSMInterface
    hsm = HSMInterface(pkcs11_lib_path=os.environ.get("ZT_HSM_PKCS11_LIB", ""),
                       token_label=os.environ.get("HSM_TOKEN_LABEL", "ztiot-token"),
                       pin=os.environ.get("HSM_PIN", "123456"))
    hsm.connect()
    return hsm


@lru_cache(maxsize=1)
def get_net_enforcer():
    """R1: nftables enforcement point (Linux; the table is created at start-up
    by the serving entry point, never lazily)."""
    from core.zerotrust.net_enforcer import NftEnforcer
    return NftEnforcer()


@lru_cache(maxsize=1)
def get_crl_publisher():
    """Writes the CA's CRL, stages it where the broker's ``crlfile`` points and
    reloads the broker (R1; R2 adds the stage).

    R1 lab: ``ZT_R1_CRL_PATH`` is the file the broker reads directly, so there
    is no separate copy unless ``ZT_BROKER_CRL`` names one. Default deployment:
    authoritative ``ZT_PKI_CRL`` (else ``certs/crl.pem``), staged into
    ``ZT_BROKER_CRL`` (else ``config/mosquitto/certs/crl.pem``) and reloaded by
    ``ZT_BROKER_RELOAD`` (else ``docker compose kill -s HUP mosquitto``) --
    the same code reissue_crl.sh runs (core.zerotrust.crl_stage)."""
    import os
    from core.zerotrust import crl_stage
    from core.zerotrust.crl_publisher import CRLPublisher
    from core.zerotrust.mtls_config import resolve_trust_anchor
    r1 = os.environ.get("ZT_R1_CRL_PATH")
    path = r1 or resolve_trust_anchor()["crl"] or crl_stage.DEFAULT_AUTHORITATIVE
    copy = (os.environ.get(crl_stage.BROKER_CRL_ENV) or None) if r1 else crl_stage.broker_copy_path()
    reload = os.environ.get(crl_stage.BROKER_RELOAD_ENV) or (None if r1 else crl_stage.reload_spec())
    return CRLPublisher(get_identity_manager(), path, broker_copy=copy, reload=reload)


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
        puf_registry=get_puf_registry(),
        policy_engine=get_policy_engine(),
        identity_manager=get_identity_manager(),
        trust_states=get_trust_states(),
        schr_service=get_schr_service(),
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
    """Automated defense dispatcher, with REAL collaborators (R1).

    Before R1 this had no key manager, no network enforcer, no CRL path and no
    trust state, and nothing outside the tests ever called it."""
    from core.ai_defense.response_engine import ResponseEngine
    return ResponseEngine(
        policy_engine=get_policy_engine(),
        micro_seg=get_micro_seg(),
        key_manager=get_key_manager(),
        alerter=get_alerter(),
        auth_engine=get_auth_engine(),
        trust_states=get_trust_states(),
        net_enforcer=get_net_enforcer(),
        identity_manager=get_identity_manager(),
        crl_publisher=get_crl_publisher(),
        sla_monitor=get_sla_monitor(),
        consensus=get_consensus_tracker(),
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

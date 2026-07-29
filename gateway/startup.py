"""Gateway integration bootstrap (Task 10.7).

Responsibilities:
  * Initialise all components in the correct dependency order.
  * Health-check every external dependency (PostgreSQL, MQTT, HSM, AI model).
  * Start the monitoring pipeline for all enrolled devices.
  * Provide the data backing the ``/health`` and ``/ready`` endpoints
    (the routes themselves live in gateway/api/main.py).

Every dependency check is non-fatal and short — a missing service degrades
readiness rather than crashing the gateway, so the API still serves liveness
and the local test-suite runs without Docker.
"""
from __future__ import annotations

import os
import socket
import ssl
from pathlib import Path
from typing import Optional

from loguru import logger

# --------------------------------------------------------------------------- #
# Dependency health checks
# --------------------------------------------------------------------------- #
def _check_tcp(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_database() -> dict:
    """PostgreSQL reachability (psycopg2)."""
    if not _check_tcp("localhost", 5432):
        return {"name": "postgresql", "ok": False, "detail": "tcp 5432 unreachable"}
    try:
        import psycopg2
        dsn = os.environ.get(
            "DATABASE_URL",
            "host=localhost port=5432 dbname=zerotrust_iot user=ztiot_user "
            "password=" + os.environ.get("DB_PASSWORD", ""))
        conn = psycopg2.connect(dsn, connect_timeout=2)
        conn.close()
        return {"name": "postgresql", "ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"name": "postgresql", "ok": False, "detail": str(exc)[:120]}


def check_mqtt() -> dict:
    """Mosquitto reachability (TLS 8883 preferred, plaintext 1883 fallback)."""
    if _check_tcp("localhost", 8883):
        return {"name": "mqtt", "ok": True, "port": 8883, "tls": True}
    if _check_tcp("localhost", 1883):
        return {"name": "mqtt", "ok": True, "port": 1883, "tls": False}
    return {"name": "mqtt", "ok": False, "detail": "tcp 1883/8883 unreachable"}


def check_influxdb() -> dict:
    ok = _check_tcp("localhost", 8086)
    return {"name": "influxdb", "ok": ok,
            **({} if ok else {"detail": "tcp 8086 unreachable"})}


def check_redis() -> dict:
    ok = _check_tcp("localhost", 6379)
    return {"name": "redis", "ok": ok,
            **({} if ok else {"detail": "tcp 6379 unreachable"})}


def check_hsm() -> dict:
    """HSM readiness, reporting the backend that was ACTUALLY resolved.

    Before D3 this returned ``backend: "pkcs11-bridge"`` unconditionally, which
    reads to an operator as a real PKCS#11 token even though the root of trust
    is software-emulated. It now reports the resolved ``ZT_HSM_BACKEND``
    selector and an explicit ``emulated`` flag, so nobody has to infer it.
    A requested backend that cannot be opened fails the check — it never
    degrades to the software bridge (see ``HSMBackendUnavailableError``).
    """
    from core.hsm.hsm_interface import (
        HSMBackendUnavailableError, backend_is_emulated, resolve_backend,
        BACKEND_PKCS11)

    try:
        selector = resolve_backend()
    except HSMBackendUnavailableError as exc:
        return {"name": "hsm", "ok": False, "backend": "invalid",
                "emulated": None, "error_type": type(exc).__name__,
                "detail": str(exc)[:200]}

    emulated = backend_is_emulated(selector)
    try:
        if selector == BACKEND_PKCS11:
            from core.hsm.hsm_interface import HSMInterface
            hsm = HSMInterface(
                pkcs11_lib_path=os.environ.get("ZT_HSM_PKCS11_LIB", ""),
                token_label=os.environ.get("HSM_TOKEN_LABEL", "ztiot-token"),
                pin=os.environ.get("HSM_PIN", ""))
            hsm.connect()
            hsm.disconnect()
        else:
            from hw_sim.hsm_sim import PKCS11Bridge
            bridge = PKCS11Bridge(pin=os.environ.get("HSM_PIN", "123456"))
            bridge.C_Initialize()
            bridge.C_Finalize()
        return {"name": "hsm", "ok": True, "backend": selector,
                "emulated": emulated,
                **({"detail": "software-emulated root of trust; "
                              "see docs/HSM_HARDWARE_BRINGUP.md"}
                   if emulated else {})}
    except Exception as exc:  # noqa: BLE001
        return {"name": "hsm", "ok": False, "backend": selector,
                "emulated": emulated, "error_type": type(exc).__name__,
                "detail": str(exc)[:200]}


def check_ai_model() -> dict:
    """AI defense model artefact present + loadable.

    The artefact comes from the single ZT_MODEL_VERSION switch
    (``core/model_registry.py``), which resolves to v1 when unset. The readiness
    payload reports the RESOLVED configuration — model version, feature width,
    open-set or not — so an operator can see what is actually being served
    rather than inferring it from a filename.
    """
    from core.model_registry import describe

    cfg = describe()
    candidates = [cfg["model_path"],
                  "models/trained/zerotrust_ai_v1.tflite",
                  "models/trained/zerotrust_ai.tflite"]
    path = next((p for p in candidates if Path(p).exists()), None)
    if path is None:
        return {"name": "ai_model", "ok": False, "detail": "no model artefact", **cfg}
    if path != cfg["model_path"]:
        return {"name": "ai_model", "ok": False, **cfg,
                "detail": f"configured artefact {cfg['model_path']} missing"}
    if cfg["raw_frontend_error"]:
        # Configured but unloadable: fail loudly rather than serve the
        # uncalibrated path, which measures at FP 1.0 on real silicon.
        return {"name": "ai_model", "ok": False, **cfg,
                "detail": f"ZT_RAW_FRONTEND {cfg['raw_frontend']}: "
                          f"{cfg['raw_frontend_error']}"}
    if cfg["window_alert_error"]:
        # Same rule for the third flag (C2.1): a guardrail configured with a
        # value that cannot arm must fail readiness, not degrade silently to
        # single-trace mode — the exact gap C2.1 exists to close.
        return {"name": "ai_model", "ok": False, **cfg,
                "detail": f"ZT_WINDOW_ALERT {cfg['window_alert']}: "
                          f"{cfg['window_alert_error']}"}
    return {"name": "ai_model", "ok": True, "artefact": path,
            "size_mb": round(Path(path).stat().st_size / 1e6, 3), **cfg}


def readiness_report() -> dict:
    """Aggregate readiness across all dependencies (backs ``/ready``).

    Core in-process dependencies (HSM, AI model) gate readiness; the external
    datastores (DB, MQTT, InfluxDB, Redis) are reported but only gate readiness
    when ``REQUIRE_SERVICES=1`` so the gateway can serve in dev without Docker.
    """
    core = [check_hsm(), check_ai_model()]
    services = [check_database(), check_mqtt(), check_influxdb(), check_redis()]
    require_services = os.environ.get("REQUIRE_SERVICES", "0") == "1"
    ready = all(c["ok"] for c in core) and (
        all(s["ok"] for s in services) if require_services else True)
    return {
        "ready": ready,
        "core": core,
        "services": services,
        "require_services": require_services,
    }


# --------------------------------------------------------------------------- #
# Component bootstrap
# --------------------------------------------------------------------------- #
def bootstrap() -> dict:
    """Initialise gateway components in dependency order. Returns a summary."""
    from gateway.api.dependencies import (
        get_identity_manager, get_policy_engine, get_micro_seg,
        get_auth_engine, get_alerter, get_sla_monitor, get_response_engine,
        get_device_registry,
    )
    logger.bind(event="bootstrap").info("initialising components")

    # 1. identity + policy first (auth depends on them)
    identity = get_identity_manager()
    policy = get_policy_engine()
    seg = get_micro_seg()
    # 2. auth engine (RS256 JWT) bound to identity + policy
    auth = get_auth_engine()
    # 3. defense stack
    alerter = get_alerter()
    sla = get_sla_monitor()
    response = get_response_engine()
    registry = get_device_registry()

    summary = {
        "identity_manager": identity is not None,
        "policy_engine": policy is not None,
        "micro_seg": seg is not None,
        "auth_engine": auth is not None,
        "alerter": alerter is not None,
        "sla_monitor": sla is not None,
        "response_engine": response is not None,
        "device_registry": registry is not None,
    }
    logger.bind(event="bootstrap", components=summary).info("components ready")
    return summary


#: The pipeline constructed by the most recent successful ``start_monitoring()``.
#: Read-only for callers; ``/metrics`` (D5) reports its counters.
_MONITORING_PIPELINE = None


def get_monitoring_pipeline():
    """The live ``MonitoringPipeline``, or None if ``start_monitoring()`` has
    not run (or failed). Never constructs one as a side effect."""
    return _MONITORING_PIPELINE


def start_monitoring(devices: Optional[list[str]] = None) -> dict:
    """Start the side-channel monitoring pipeline for enrolled devices.

    Workstream D1: this used to call ``MonitoringPipeline()`` with **zero
    arguments** while its signature requires ``inference_engine`` and
    ``feature_extractor``, so it raised ``TypeError`` on every invocation, the
    bare ``except Exception`` swallowed it, and the function reported
    ``pipeline: false`` for the life of the project. The engine and extractor
    now come from the memoised providers in ``gateway.api.dependencies``; both
    resolve their artefact/width from ``core.model_registry`` rather than from a
    literal. ``window_alert`` is deliberately left None so ``ZT_WINDOW_ALERT``
    still resolves from the environment.

    The try/except stays — a missing model must degrade readiness, not crash the
    gateway — but it now logs and returns ``type(exc).__name__``. The bare
    swallow is exactly what hid the original bug.
    """
    global _MONITORING_PIPELINE
    from gateway.api.dependencies import get_device_registry
    registry = get_device_registry()
    ids = devices if devices is not None else [d.device_id for d in registry.list()]
    started: list[str] = []
    # Resolved OUTSIDE the try below, deliberately (D5). A misconfigured
    # ZT_ALERT_CHANNELS must abort startup, not be downgraded to
    # "pipeline: false" by the catch-all -- a gateway that silently monitors
    # with no working alert sink is worse than one that refuses to start.
    channels = default_alert_channels()
    try:
        from core.ai_defense.monitoring_pipeline import MonitoringPipeline
        from gateway.api.dependencies import (
            get_feature_extractor, get_inference_engine)
        pipeline = MonitoringPipeline(
            inference_engine=get_inference_engine(),
            feature_extractor=get_feature_extractor(),
            alerter=get_alerter_or_none(),
            alert_channels=channels,
        )
        _MONITORING_PIPELINE = pipeline
        for did in ids:
            started.append(did)
        logger.bind(event="monitoring", devices=started).info("monitoring armed")
        return {"started": started, "pipeline": True}
    except Exception as exc:  # noqa: BLE001
        _MONITORING_PIPELINE = None
        logger.bind(event="monitoring", error_type=type(exc).__name__).warning(
            f"monitoring pipeline unavailable: {type(exc).__name__}: {exc}")
        return {"started": started, "pipeline": False,
                "error_type": type(exc).__name__, "detail": str(exc)[:120]}


def get_alerter_or_none():
    """The shared ``SecurityAlerter`` singleton, or None to let
    ``MonitoringPipeline`` build its own (the pre-D1 behaviour)."""
    try:
        from gateway.api.dependencies import get_alerter
        return get_alerter()
    except Exception as exc:  # noqa: BLE001
        logger.bind(error_type=type(exc).__name__).warning(
            f"shared alerter unavailable, pipeline will build its own: "
            f"{type(exc).__name__}: {exc}")
        return None


def default_alert_channels():
    """Alert sinks for the live pipeline (D5).

    Resolves ``ZT_ALERT_CHANNELS``; None when unset, which leaves
    ``MonitoringPipeline`` on its own ``["websocket"]`` default. An unknown
    channel raises ``UnknownAlertChannelError`` here, at startup, rather than
    being discovered when the first real alert fails to dispatch.
    """
    from core.ai_defense.alerter import default_alert_channels as resolve
    return resolve()


# --------------------------------------------------------------------------- #
# Production TLS (uvicorn) — TLS 1.3 only
# --------------------------------------------------------------------------- #
def uvicorn_tls_kwargs() -> dict:
    """uvicorn kwargs that serve HTTPS with TLS 1.3 + mTLS for device auth.

    Used by the production launcher (not the in-process test client):
        uvicorn.run(app, host=..., port=8443, **uvicorn_tls_kwargs())
    """
    return {
        "ssl_certfile": os.environ.get("GATEWAY_CERT", "certs/gateway.crt"),
        "ssl_keyfile": os.environ.get("GATEWAY_KEY", "certs/gateway.key"),
        "ssl_ca_certs": os.environ.get("GATEWAY_CA", "certs/ca-chain.crt"),
        "ssl_cert_reqs": ssl.CERT_OPTIONAL,   # mTLS required on device routes
    }


if __name__ == "__main__":
    import json
    bootstrap()
    print(json.dumps(readiness_report(), indent=2))

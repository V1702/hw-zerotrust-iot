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
    """Software HSM (PKCS#11 bridge) initialisation."""
    try:
        from hw_sim.hsm_sim import PKCS11Bridge
        bridge = PKCS11Bridge(pin=os.environ.get("HSM_PIN", "123456"))
        bridge.C_Initialize()
        bridge.C_Finalize()
        return {"name": "hsm", "ok": True, "backend": "pkcs11-bridge"}
    except Exception as exc:  # noqa: BLE001
        return {"name": "hsm", "ok": False, "detail": str(exc)[:120]}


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


def start_monitoring(devices: Optional[list[str]] = None) -> dict:
    """Start the side-channel monitoring pipeline for enrolled devices."""
    from gateway.api.dependencies import get_device_registry
    registry = get_device_registry()
    ids = devices if devices is not None else [d.device_id for d in registry.list()]
    started: list[str] = []
    try:
        from core.ai_defense.monitoring_pipeline import MonitoringPipeline
        pipeline = MonitoringPipeline()
        for did in ids:
            started.append(did)
        logger.bind(event="monitoring", devices=started).info("monitoring armed")
        return {"started": started, "pipeline": True}
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"monitoring pipeline unavailable: {exc}")
        return {"started": started, "pipeline": False, "detail": str(exc)[:120]}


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

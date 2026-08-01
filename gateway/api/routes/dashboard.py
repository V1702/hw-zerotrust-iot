"""System-health dashboard route (Task 11.3).

    GET /api/v1/dashboard/system_health → operational summary JSON

Aggregates live state from the real gateway singletons (device registry,
response engine, SLA monitor) plus the trained-model metadata, so the dashboard
reflects the actual in-process system — no mock numbers. Requires a valid bearer
token (enforced by the gateway middleware).

**Model numbers track ``ZT_MODEL_VERSION``, not a path (§4 task T0).** Until
2026-08-01 this module hardcoded ``models/trained/model_metadata.json`` — *v1's*
file — and published its ``test_accuracy`` 0.9981 whatever model was actually
serving, bypassing ``core.model_registry.describe()``, the module that exists so
a half-applied cutover cannot look healthy. The metadata file is now resolved
from ``active_version()`` and the resolved configuration is published alongside
it, so an operator can see what is serving and which guardrails are armed.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import APIRouter

from gateway.api.dependencies import (
    get_device_registry, get_response_engine, get_sla_monitor,
)

router = APIRouter()

_META_DIR = Path("models/trained")


def _metadata_path(version: str) -> Path:
    """Metadata file for a registry version.

    v1's predates the suffixed convention and is unsuffixed; every later model
    carries its version in the filename.
    """
    if version == "v1":
        return _META_DIR / "model_metadata.json"
    return _META_DIR / f"model_metadata_{version}.json"


def _accuracy_from(meta: dict) -> tuple[float | None, str | None]:
    """Single-trace/test accuracy plus the key it came from.

    Two schemas are in the tree and neither is universal, so the source is
    reported rather than assumed: ``models/train_model*.py`` writes a top-level
    ``test_accuracy`` (v1), while ``model_metadata_v6.json`` — reconstructed
    from named evidence artifacts — nests it under ``metrics``. v2/v4/v5
    metadata publish **no** accuracy at all; those return ``None`` instead of a
    stand-in, because a fabricated 0.0 reads as a broken detector and any
    borrowed number reintroduces exactly the bug T0 fixes.
    """
    metrics = meta.get("metrics")
    if isinstance(metrics, dict) and metrics.get("single_trace_accuracy") is not None:
        return round(float(metrics["single_trace_accuracy"]), 6), \
            "metrics.single_trace_accuracy"
    if meta.get("test_accuracy") is not None:
        return round(float(meta["test_accuracy"]), 6), "test_accuracy"
    return None, None


def _model_health() -> dict:
    """Resolved model configuration + the metrics of *that* model."""
    from core.model_registry import active_version, describe

    config = describe()
    version = active_version()
    path = _metadata_path(version)

    accuracy: float | None = None
    source: str | None = None
    try:
        accuracy, source = _accuracy_from(json.loads(path.read_text()))
    except Exception:  # noqa: BLE001 - a missing/broken metadata file is not fatal
        source = None

    return {
        "model_accuracy": accuracy,
        "model_accuracy_source": source,
        "model_metadata_file": path.as_posix() if path.exists() else None,
        "model_version": config["model_version"],
        "model_path": config["model_path"],
        "backend": config["backend"],
        "feature_dim": config["feature_dim"],
        "n_classes": config["n_classes"],
        "open_set": config["open_set"],
        "guardrails": {
            "window_alert_active": config.get("window_alert_active"),
            "window_alert": config.get("window_alert"),
            "raw_frontend_active": config.get("raw_frontend_active"),
            "raw_frontend": config.get("raw_frontend"),
        },
        "rollback": config["rollback"],
    }


@router.get("/system_health")
async def system_health():
    """Operational summary for the monitoring dashboard."""
    registry = get_device_registry()
    devices = registry.list()
    now = time.time()

    enrolled = len(devices)
    online = sum(1 for d in devices if (now - d.last_seen) < 300)
    isolated = sum(1 for d in devices if d.status == "isolated")

    resp = get_response_engine().get_dashboard_metrics(hours=24)
    sla = get_sla_monitor().check_sla_compliance()

    return {
        "devices_enrolled": enrolled,
        "devices_online": online,
        "devices_isolated": isolated,
        "attacks_detected_24h": resp["attacks_detected"],
        "attack_breakdown": resp["attack_breakdown"],
        "response_times": resp["response_times"],
        "sla_compliance_pct": round(sla.compliance_rate * 100, 2),
        **_model_health(),
        "generated_at": now,
    }

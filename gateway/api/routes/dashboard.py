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

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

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


# --------------------------------------------------------------------------- #
# Uncertainty triage queue (FUTURE_WORK §4 T4)
#
# Authenticated like every other dashboard route (the gateway middleware
# enforces the bearer token; /api/v1/dashboard is not in PUBLIC_PREFIXES).
# Additive: no existing route changed.
#
# §4.6 says this work must ABSORB the D5 /metrics route, not duplicate it.
# `/dashboard/metrics` therefore CALLS `metrics.metrics()` rather than
# reimplementing it, so there is one implementation and it cannot drift.
# --------------------------------------------------------------------------- #

#: What the queue does NOT cover. Measured, and it belongs in the UI rather than
#: only in the docs: an operator who believes the queue is a safety net for
#: low-depth AM-CPA will draw exactly the wrong conclusion from an empty queue.
AMCPA_EXCLUSION = (
    "The uncertainty band catches 0.000 of AM-CPA. Detection of that family is "
    "entirely via the open-set UNKNOWN head, at ~0.999 confidence, where no "
    "uncertainty band reaches. An empty queue is NOT evidence of no AM-CPA "
    "activity, and this queue does not close the AM-CPA low-depth floor "
    "(d50 0.042/window) or the 0.8567 stochastic_markov_glitch recall."
)


class Adjudication(BaseModel):
    verdict: str = Field(..., description="benign | attack | unclear")
    adjudicator: str = Field(..., min_length=1, max_length=64)
    note: str | None = Field(None, max_length=256)


def _band_status() -> dict:
    from core.ai_defense.triage_band import triage_band_status
    return triage_band_status()


@router.get("/triage")
async def triage_overview():
    """Queue depth, the armed band, and what the band does not cover."""
    from gateway.db import quarantine_queue as queue

    status = _band_status()
    try:
        depth = queue.stats()
    except Exception as exc:  # noqa: BLE001 - an unmigrated DB is not a 500
        depth = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}
    return {
        **status,
        "queue": depth,
        "quarantine_is_not_block": (
            "Quarantined traffic is observed, logged and flagged while still "
            "being served. Fail-closed is a per-policy, per-device-class opt-in "
            "through the PolicyEngine, never a default here."),
        "not_covered": AMCPA_EXCLUSION,
        "data_provenance": "band measured on SYNTHETIC cohorts "
                           "(vlsi/reports/triage_band_verify.json)",
    }


@router.get("/triage/queue")
async def triage_queue(pending_only: bool = Query(False),
                       device_id: str | None = Query(None),
                       limit: int = Query(100, ge=1, le=1000),
                       offset: int = Query(0, ge=0)):
    """Queue list, newest first. Feature vectors are omitted here — fetch an
    item for those."""
    from gateway.db import quarantine_queue as queue

    items = queue.list_items(pending_only=pending_only, device_id=device_id,
                             limit=limit, offset=offset)
    return {"items": items, "count": len(items),
            "pending_only": pending_only, "offset": offset}


@router.get("/triage/queue/{item_id}")
async def triage_queue_item(item_id: int):
    """One queued item, including the persisted feature vector (§4.4)."""
    from gateway.db import quarantine_queue as queue

    item = queue.get(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"no queue item {item_id}")
    return item


@router.post("/triage/queue/{item_id}/adjudicate")
async def adjudicate(item_id: int, body: Adjudication):
    """Record a human verdict. Asynchronous by construction: inference is ~1.3 ms
    and the device was already served a decision when this row was created."""
    from gateway.db import quarantine_queue as queue

    try:
        updated = queue.adjudicate(item_id, body.verdict, body.adjudicator,
                                   body.note)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if updated is None:
        raise HTTPException(status_code=404, detail=f"no queue item {item_id}")
    return updated


@router.get("/metrics")
async def dashboard_metrics():
    """§4.6: absorb D5's /metrics rather than duplicating it.

    This is a thin re-export — the implementation stays in
    ``gateway/api/routes/metrics.py``, so the two can never disagree. The
    triage block is added on top because it is dashboard state D5 predates.
    """
    from gateway.api.routes.metrics import metrics as d5_metrics
    from gateway.db import quarantine_queue as queue

    payload = await d5_metrics()
    try:
        payload["triage"] = {**_band_status(), "queue": queue.stats()}
    except Exception as exc:  # noqa: BLE001
        payload["triage"] = {**_band_status(),
                             "queue": {"error": f"{type(exc).__name__}"}}
    return payload

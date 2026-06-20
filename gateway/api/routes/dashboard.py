"""System-health dashboard route (Task 11.3).

    GET /api/v1/dashboard/system_health → operational summary JSON

Aggregates live state from the real gateway singletons (device registry,
response engine, SLA monitor) plus the trained-model metadata, so the dashboard
reflects the actual in-process system — no mock numbers. Requires a valid bearer
token (enforced by the gateway middleware).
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

_MODEL_META = Path("models/trained/model_metadata.json")


def _model_accuracy() -> float:
    """Test accuracy of the deployed detector (from training metadata)."""
    try:
        meta = json.loads(_MODEL_META.read_text())
        return round(float(meta.get("test_accuracy", 0.0)), 6)
    except Exception:  # noqa: BLE001
        return 0.0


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
        "model_accuracy": _model_accuracy(),
        "generated_at": now,
    }

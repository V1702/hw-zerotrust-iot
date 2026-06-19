"""Real-time monitoring routes."""
from fastapi import APIRouter

router = APIRouter()


@router.get("/alerts")
async def get_alerts(limit: int = 50):
    return {"alerts": [], "total": 0}


@router.get("/metrics/{device_id}")
async def get_device_metrics(device_id: str):
    return {"device_id": device_id, "power_traces": 0, "em_traces": 0, "attack_events": 0}


@router.get("/system")
async def system_health():
    return {"gateway": "ok", "ai_engine": "ok", "hsm": "ok", "mqtt": "unknown"}

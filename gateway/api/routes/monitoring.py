"""Monitoring routes (Task 10.4).

    GET  /api/v1/monitoring/alerts        → active security alerts
    GET  /api/v1/monitoring/stats         → system statistics
    GET  /api/v1/monitoring/sla           → SLA-compliance report
    WS   /api/v1/monitoring/live/{device} → live event stream (WebSocket)
"""
from __future__ import annotations

import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from gateway.api.dependencies import (
    get_alerter, get_sla_monitor, get_response_engine,
    get_device_registry, get_realtime_feed, get_auth_engine,
)
from gateway.api.peer_cert import peer_cert_der

router = APIRouter()


@router.get("/alerts")
async def active_alerts(limit: int = 50):
    """Currently active (unresolved) security alerts."""
    alerts = [a.to_dict() for a in get_alerter().get_active_alerts()]
    alerts.sort(key=lambda a: a["timestamp"], reverse=True)
    return {"alerts": alerts[:limit], "total": len(alerts)}


@router.get("/stats")
async def system_stats():
    """Aggregate system statistics across devices, defenses and SLA."""
    registry = get_device_registry()
    devices = registry.list()
    response_stats = get_response_engine().get_response_stats()
    sla = get_sla_monitor().check_sla_compliance().to_dict()
    return {
        "devices": {
            "total": len(devices),
            "active": sum(1 for d in devices if d.status == "active"),
            "isolated": sum(1 for d in devices if d.status == "isolated"),
            "online": sum(1 for d in devices if d.to_dict()["online"]),
        },
        "alerts_active": len(get_alerter().get_active_alerts()),
        "responses": response_stats,
        "sla": sla,
        "timestamp": time.time(),
    }


@router.get("/sla")
async def sla_report(last_n: int = 100):
    """SLA-compliance report + outstanding violations."""
    monitor = get_sla_monitor()
    report = monitor.check_sla_compliance(last_n=last_n).to_dict()
    violations = [
        {
            "alert_id": v.alert_id, "severity": v.severity,
            "response_time_ms": v.response_time_ms,
            "sla_threshold_ms": v.sla_threshold_ms, "over_by_ms": v.over_by_ms,
        }
        for v in monitor.get_sla_violations()
    ]
    return {"report": report, "violations": violations}


@router.websocket("/live/{device}")
async def live_stream(websocket: WebSocket, device: str, token: str = ""):
    """WebSocket live event stream for a device.

    The bearer token is passed as a ``?token=`` query parameter (WebSocket
    handshakes cannot carry an Authorization header through every client). The
    socket is rejected before accept if the token is missing/invalid.
    """
    claims = (get_auth_engine().validate_token(token, peer_cert_der=peer_cert_der(websocket))
              if token else None)
    if not claims:
        await websocket.close(code=4401)   # 4401: unauthenticated (app code)
        return

    feed = get_realtime_feed()
    await feed.connect(websocket)
    try:
        # Send a snapshot, then echo heartbeats / forward broadcasts.
        rec = get_device_registry().get(device)
        await websocket.send_json({
            "type": "snapshot", "device": device,
            "status": rec.status if rec else "unknown",
            "ts": time.time(),
        })
        while True:
            msg = await websocket.receive_text()
            await websocket.send_json({"type": "ack", "echo": msg, "ts": time.time()})
    except WebSocketDisconnect:
        await feed.disconnect(websocket)
    except Exception:  # noqa: BLE001
        await feed.disconnect(websocket)

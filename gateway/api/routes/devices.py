"""Device management routes (Task 10.3).

    GET  /api/v1/devices              → list devices
    GET  /api/v1/devices/{id}         → device info + status
    POST /api/v1/devices/enroll       → enroll a new device (issues X.509 cert)
    PUT  /api/v1/devices/{id}/isolate → isolate a device (micro-segmentation)
    PUT  /api/v1/devices/{id}/restore → restore a device
    GET  /api/v1/devices/{id}/history → attack-incident history

All endpoints require a valid bearer token (enforced by the gateway middleware).
"""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from gateway.api.dependencies import (
    get_device_registry, get_identity_manager, get_micro_seg,
    get_auth_engine,
)

router = APIRouter()


class EnrollRequest(BaseModel):
    device_id: str
    device_class: str = "esp32_v1"
    firmware_hash: str = Field("", description="SHA-256 of the signed firmware image")


class IsolateRequest(BaseModel):
    reason: str = "manual isolation"


@router.get("")
async def list_devices():
    """List all enrolled devices and their current status."""
    devices = [d.to_dict() for d in get_device_registry().list()]
    return {"devices": devices, "total": len(devices)}


@router.post("/enroll")
async def enroll_device(req: EnrollRequest):
    """Enroll a device: issue a CA-signed X.509 cert and register it."""
    identity = get_identity_manager()
    cert_pem, key_pem = identity.issue_device_cert(req.device_id)
    thumb = identity.pin_certificate(req.device_id, cert_pem)
    rec = get_device_registry().enroll(
        req.device_id, device_class=req.device_class,
        firmware_hash=req.firmware_hash, cert_thumbprint=thumb)
    return {
        "status": "enrolled",
        "device_id": rec.device_id,
        "trust_level": rec.trust_level,
        "cert_pem": cert_pem.decode(),
        "private_key_pem": key_pem.decode(),   # simulation: real device self-generates
        "cert_thumbprint": thumb,
    }


@router.get("/{id}")
async def device_info(id: str):
    """Device info + live status (online flag, trust level, segment)."""
    rec = get_device_registry().get(id)
    if rec is None:
        raise HTTPException(status_code=404, detail="device not found")
    seg = get_micro_seg().get_device_segment(id)
    session = get_auth_engine().get_device_session(id)
    info = rec.to_dict()
    info["segment"] = seg.id if seg else None
    info["session_active"] = session is not None
    return info


@router.put("/{id}/isolate")
async def isolate_device(id: str, req: IsolateRequest):
    """Quarantine a device into the isolation segment + revoke its session."""
    if get_device_registry().get(id) is None:
        raise HTTPException(status_code=404, detail="device not found")
    ok = get_micro_seg().isolate_device(id, req.reason)
    get_auth_engine().revoke(id)
    get_device_registry().set_status(id, "isolated")
    get_device_registry().add_attack(id, {
        "ts": time.time(), "event": "isolated", "reason": req.reason})
    return {"status": "isolated", "device_id": id, "applied": bool(ok),
            "reason": req.reason}


@router.put("/{id}/restore")
async def restore_device(id: str):
    """Restore a device from isolation back to its prior segment."""
    if get_device_registry().get(id) is None:
        raise HTTPException(status_code=404, detail="device not found")
    ok = get_micro_seg().restore_device(id)
    get_device_registry().set_status(id, "active")
    get_device_registry().add_attack(id, {"ts": time.time(), "event": "restored"})
    return {"status": "restored", "device_id": id, "applied": bool(ok)}


@router.get("/{id}/history")
async def device_history(id: str):
    """Attack / lifecycle incident history for a device."""
    if get_device_registry().get(id) is None:
        raise HTTPException(status_code=404, detail="device not found")
    history = get_device_registry().history(id)
    return {"device_id": id, "incidents": history, "total": len(history)}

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

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from gateway.api.dependencies import (
    get_device_registry, get_identity_manager, get_micro_seg,
    get_auth_engine, get_puf_registry, get_r2_store, get_schr_service,
    get_trust_states, require_admin,
)

router = APIRouter()


class EnrollRequest(BaseModel):
    """Enrolment bundle, carried by the trusted provisioning channel (ADMIN).

    The three keys are the device's HKDF-derived authenticators; they go straight
    into the HSM token and are not stored. ``config_digests`` are the SHA-256
    configuration digests the verifier will accept SCHRs for."""

    device_id: str
    device_class: str = "esp32_v1"
    firmware_hash: str = Field("", description="SHA-256 of the signed firmware image")
    puf_fingerprint: str = Field(..., description="hex, 32 bytes")
    keys: dict = Field(..., description="{puf_auth, schr, session}: hex, 32 bytes each")
    config_digests: list[str] = Field(default_factory=list)


class CertificateRequest(BaseModel):
    device_id: str
    public_key_pem: str
    nonce: str = Field(..., description="hex nonce from the enrol response")
    tag: str = Field(..., description="hex CMAC enrolment proof over this public key")
    validity_days: int = 90


class IsolateRequest(BaseModel):
    reason: str = "manual isolation"


@router.get("")
async def list_devices():
    """List all enrolled devices and their current status."""
    devices = [d.to_dict() for d in get_device_registry().list()]
    return {"devices": devices, "total": len(devices)}


@router.post("/enroll")
async def enroll_device(req: EnrollRequest, _admin=Depends(require_admin)):
    """Enroll a device's PUF identity (ADMIN). Returns an ``enrol`` nonce; the
    device answers it with an enrolment proof over its public key and posts that
    to ``/enroll/certificate`` to receive its certificate. No certificate is
    issued here, and no private key is ever returned."""
    from core.zerotrust.puf_registry import EnrolmentBundle, EnrolmentRefused
    try:
        bundle = EnrolmentBundle(
            req.device_id, bytes.fromhex(req.puf_fingerprint),
            {k: bytes.fromhex(v) for k, v in req.keys.items()})
        commit = get_puf_registry().enrol(bundle)
        for digest in req.config_digests:
            get_r2_store().register_config(req.device_id, digest.lower())
    except (ValueError, EnrolmentRefused) as exc:
        raise HTTPException(status_code=400, detail=f"enrolment refused: {exc}") from exc
    get_schr_service().track(req.device_id)
    rec = get_device_registry().enroll(
        req.device_id, device_class=req.device_class, firmware_hash=req.firmware_hash)
    nonce = get_puf_registry().challenge(req.device_id, "enrol")
    return {"status": "enrolled", "device_id": rec.device_id,
            "trust_level": rec.trust_level, "puf_commitment": commit.hex(),
            "enrol_nonce": nonce.hex()}


@router.post("/enroll/certificate")
async def issue_certificate(req: CertificateRequest, _admin=Depends(require_admin)):
    """Issue the device certificate against an enrolment proof (ADMIN). Refused
    without a valid proof over THIS public key."""
    from core.zerotrust.puf_registry import EnrolmentProof, EnrolmentRefused
    identity = get_identity_manager()
    try:
        cert = identity.issue_device_certificate(
            req.device_id, req.public_key_pem.encode(),
            EnrolmentProof(bytes.fromhex(req.nonce), bytes.fromhex(req.tag)),
            validity_days=req.validity_days)
    except (ValueError, EnrolmentRefused) as exc:
        raise HTTPException(status_code=403, detail="certificate refused") from exc
    thumb = identity.pin_certificate(req.device_id, cert.cert_pem)
    reg = get_device_registry()
    prior = reg.get(req.device_id)
    reg.enroll(req.device_id,
               device_class=prior.device_class if prior else "esp32_v1",
               firmware_hash=prior.firmware_hash if prior else "",
               cert_thumbprint=thumb)
    trust = get_trust_states()
    if not trust.known(req.device_id):
        trust.enroll(req.device_id, cert.serial)
    return {"status": "certificate_issued", "device_id": req.device_id,
            "cert_pem": cert.cert_pem.decode(), "cert_thumbprint": thumb,
            "serial": str(cert.serial)}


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

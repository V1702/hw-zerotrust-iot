"""Device management routes."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()


class DeviceRegister(BaseModel):
    device_id: str
    device_class: str = "esp32_v1"
    firmware_hash: str = ""


@router.post("/register")
async def register_device(req: DeviceRegister):
    return {"status": "enrolled", "device_id": req.device_id, "trust_level": "unverified"}


@router.get("/{device_id}/status")
async def device_status(device_id: str):
    return {"device_id": device_id, "trust_level": "attested", "online": True}


@router.get("/")
async def list_devices():
    return {"devices": [], "total": 0}

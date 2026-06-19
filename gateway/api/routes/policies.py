"""Policy management routes."""
from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()


class PolicyUpdate(BaseModel):
    device_class: str
    allowed_ops: list[str]
    deny_all: bool = False
    trust_required: str = "attested"


@router.get("/")
async def list_policies():
    return {"policies": ["default", "esp32_v1", "esp32_v2"]}


@router.put("/{device_class}")
async def update_policy(device_class: str, policy: PolicyUpdate):
    return {"status": "updated", "device_class": device_class}


@router.get("/audit")
async def get_audit_log(limit: int = 100):
    return {"entries": [], "total": 0}

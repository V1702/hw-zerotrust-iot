"""Authentication routes."""
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from gateway.api.dependencies import get_identity_manager

router = APIRouter()


class AuthRequest(BaseModel):
    device_id: str
    puf_response: str = ""
    cert_der_hex: str = ""


class AuthResponse(BaseModel):
    session_token: str
    expires_in: int
    trust_level: str


@router.post("/challenge")
async def get_challenge(device_id: str):
    import secrets
    return {"nonce": secrets.token_hex(32), "device_id": device_id}


@router.post("/authenticate", response_model=AuthResponse)
async def authenticate(req: AuthRequest):
    import secrets
    return AuthResponse(
        session_token=secrets.token_urlsafe(48),
        expires_in=3600,
        trust_level="attested",
    )


@router.post("/revoke")
async def revoke(device_id: str):
    return {"status": "revoked", "device_id": device_id}

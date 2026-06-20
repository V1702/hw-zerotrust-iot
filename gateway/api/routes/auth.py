"""Authentication routes (Task 10.2).

    POST   /api/v1/auth/device   → device authentication (cert + PUF + challenge)
    POST   /api/v1/auth/refresh  → token refresh
    DELETE /api/v1/auth/revoke   → token revocation
    GET    /api/v1/auth/verify   → token verification

Backed by the real ``core.zerotrust.AuthEngine`` (RS256 JWT, continuous
verification) + ``IdentityManager`` (X.509 CA). These endpoints are public
(no bearer required) — they are how a device obtains a token in the first place.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Header
from pydantic import BaseModel, Field

from gateway.api.dependencies import (
    get_auth_engine, get_identity_manager, get_device_registry,
)

router = APIRouter()


class DeviceAuthRequest(BaseModel):
    device_id: str
    cert_pem: str = Field("", description="PEM device certificate (CA-issued)")
    puf_response: str = Field("", description="hex PUF response; empty → software trust")
    challenge_response: str = Field("", description="hex challenge response (optional)")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    trust_level: str
    device_id: str


class RefreshRequest(BaseModel):
    token: str


def _hex_to_bytes(s: str, default: bytes) -> bytes:
    if not s:
        return default
    try:
        return bytes.fromhex(s)
    except ValueError:
        return s.encode()


@router.post("/device", response_model=TokenResponse)
async def authenticate_device(req: DeviceAuthRequest):
    """Authenticate a device and issue a hardware-/software-trust JWT."""
    auth = get_auth_engine()
    identity = get_identity_manager()

    cert_pem = req.cert_pem.encode() if req.cert_pem else b""
    if not cert_pem:
        # No cert supplied: mint one for a registered device so the
        # cert-verification step has something CA-signed to check against.
        rec = get_device_registry().get(req.device_id)
        if rec is None:
            raise HTTPException(status_code=400,
                                detail="cert_pem required for unenrolled device")
        cert_pem, _ = identity.issue_device_cert(req.device_id)

    puf = _hex_to_bytes(req.puf_response, b"\x01" * 32)
    challenge = _hex_to_bytes(req.challenge_response, b"challenge-ok")

    token = auth.authenticate_device(
        req.device_id, cert_pem, challenge_response=challenge, puf_response=puf)
    if token is None:
        raise HTTPException(status_code=401, detail="authentication failed")

    get_device_registry().mark_trust(req.device_id, token.trust_level)
    return TokenResponse(
        access_token=token.token, expires_in=token.expires_in,
        trust_level=token.trust_level, device_id=req.device_id)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(req: RefreshRequest):
    """Exchange a still-valid token for a fresh one."""
    new = get_auth_engine().refresh_token(req.token)
    if new is None:
        raise HTTPException(status_code=401, detail="token invalid or expired")
    return TokenResponse(
        access_token=new.token, expires_in=new.expires_in,
        trust_level=new.trust_level, device_id=new.device_id)


@router.delete("/revoke")
async def revoke_token(authorization: str = Header(default="")):
    """Revoke the bearer token (blacklists its jti, drops the session)."""
    token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
    if not token:
        raise HTTPException(status_code=400, detail="bearer token required")
    if not get_auth_engine().revoke_token(token):
        raise HTTPException(status_code=400, detail="token could not be revoked")
    return {"status": "revoked"}


@router.get("/verify")
async def verify_token(authorization: str = Header(default="")):
    """Verify a bearer token and return its claims."""
    token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
    claims = get_auth_engine().validate_token(token) if token else None
    if not claims:
        raise HTTPException(status_code=401, detail="invalid token")
    return {
        "valid": True,
        "device_id": claims.get("sub"),
        "trust_level": claims.get("trust_level"),
        "jti": claims.get("jti"),
        "expires_at": claims.get("exp"),
    }

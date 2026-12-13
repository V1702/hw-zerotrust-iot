"""Authentication routes (Task 10.2, R2).

    POST   /api/v1/auth/challenge → a fresh single-use 128-bit PUF challenge
    POST   /api/v1/auth/device    → device authentication (cert + PUF proof)
    POST   /api/v1/auth/refresh   → token refresh (needs an SCHR newer than the token)
    DELETE /api/v1/auth/revoke    → token revocation
    GET    /api/v1/auth/verify    → token verification

Backed by the real ``core.zerotrust.AuthEngine`` (RS256 JWT, continuous
verification) + ``IdentityManager`` (the project intermediate CA, through the HSM).
These endpoints are public (no bearer required) -- they are how a device obtains
a token in the first place.

R2: nothing on this path is accepted by default. ``/device`` takes the device's OWN
certificate (the route no longer mints one for a "registered" device), the nonce
it was given, and ``puf_response`` = the CMAC proof. Every failure is the same
401; the reason is in the audit log.
"""
from __future__ import annotations

import secrets

from fastapi import APIRouter, HTTPException, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from core.zerotrust.nonce_store import NonceRateLimited
from core.zerotrust.puf_registry import NotEnrolled
from gateway.api.dependencies import get_auth_engine, get_device_registry
from gateway.api.peer_cert import peer_cert_der

router = APIRouter()


class ChallengeRequest(BaseModel):
    device_id: str


class DeviceAuthRequest(BaseModel):
    device_id: str
    cert_pem: str = Field(..., description="the device's own PEM certificate (CA-issued)")
    puf_nonce: str = Field(..., description="hex nonce returned by /auth/challenge")
    puf_response: str = Field(..., description="hex AES-CMAC PUF proof")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    trust_level: str
    device_id: str


class RefreshRequest(BaseModel):
    token: str


def _source(request: Request) -> str:
    """The unauthenticated caller's nonce pool: its source address. Never empty --
    the empty scope belongs to bearer-authenticated channels only."""
    return request.client.host if request.client and request.client.host else "unknown"


def _login_scope(request: Request, authorization: str, device_id: str) -> str:
    """The login nonce pool + attempt counter this request may use (A-R2-6).

    ``""`` (the device's OWN login pool) iff the caller presents a genuine bearer of
    ``device_id`` -- valid, or expired within ``RELOGIN_GRACE_S``
    (``AuthEngine.relogin_claims``). Everyone else -- no bearer, another device's,
    a forged one -- gets the pool of its source address. So a device whose token
    expired logs back in through a pool nobody else can reach, not even a client
    behind its own source address."""
    token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
    claims = (get_auth_engine().relogin_claims(token, peer_cert_der=peer_cert_der(request))
              if token else None)
    if claims is not None and claims.get("sub") == device_id:
        return ""
    return _source(request)


def _hex(s: str) -> bytes:
    try:
        return bytes.fromhex(s)
    except ValueError:
        return b""


@router.post("/challenge")
async def challenge(req: ChallengeRequest, request: Request,
                    authorization: str = Header(default="")):
    """Issue a challenge. An unknown device gets a DECOY nonce of the same shape
    (it can never verify), so this route does not reveal who is enrolled."""
    try:
        nonce = get_auth_engine().issue_challenge(
            req.device_id, _login_scope(request, authorization, req.device_id))
    except NotEnrolled:
        nonce = secrets.token_bytes(16)
    except NonceRateLimited:
        return JSONResponse(status_code=429, content={"detail": "too many challenges"},
                            headers={"Retry-After": "10"})
    return {"nonce": nonce.hex()}


@router.post("/device", response_model=TokenResponse)
async def authenticate_device(req: DeviceAuthRequest, request: Request,
                              authorization: str = Header(default="")):
    """Authenticate a device and issue a hardware-/software-trust JWT."""
    auth = get_auth_engine()
    token = auth.authenticate_device(
        req.device_id, req.cert_pem.encode(), _hex(req.puf_nonce), _hex(req.puf_response),
        source=_login_scope(request, authorization, req.device_id),
        peer_cert_der=peer_cert_der(request))
    if token is None:
        raise HTTPException(status_code=401, detail="authentication failed")
    get_device_registry().mark_trust(req.device_id, token.trust_level)
    return TokenResponse(
        access_token=token.token, expires_in=token.expires_in,
        trust_level=token.trust_level, device_id=req.device_id)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(req: RefreshRequest, request: Request):
    """Exchange a still-valid token for a fresh one -- only if a valid fresh SCHR
    newer than the token exists. A bound token is refreshed only over its certificate,
    and the new token is bound to it too."""
    new = get_auth_engine().refresh_token(req.token, peer_cert_der=peer_cert_der(request))
    if new is None:
        raise HTTPException(status_code=401, detail="token invalid or expired")
    return TokenResponse(
        access_token=new.token, expires_in=new.expires_in,
        trust_level=new.trust_level, device_id=new.device_id)


@router.delete("/revoke")
async def revoke_token(request: Request, authorization: str = Header(default="")):
    """Revoke the bearer token (blacklists its jti, drops the session)."""
    token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
    if not token:
        raise HTTPException(status_code=400, detail="bearer token required")
    if not get_auth_engine().revoke_token(token, peer_cert_der=peer_cert_der(request)):
        raise HTTPException(status_code=400, detail="token could not be revoked")
    return {"status": "revoked"}


@router.get("/verify")
async def verify_token(request: Request, authorization: str = Header(default="")):
    """Verify a bearer token and return its claims."""
    token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
    claims = (get_auth_engine().validate_token(token, peer_cert_der=peer_cert_der(request))
              if token else None)
    if not claims:
        raise HTTPException(status_code=401, detail="invalid token")
    return {
        "valid": True,
        "device_id": claims.get("sub"),
        "trust_level": claims.get("trust_level"),
        "jti": claims.get("jti"),
        "expires_at": claims.get("exp"),
        "schr_counter": claims.get("schr_counter"),
        "config_digest": claims.get("config_digest"),
    }

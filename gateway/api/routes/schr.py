"""SCHR submission routes (R2).

    POST /api/v1/schr/challenge  -> a single-use nonce for the NEXT record
    POST /api/v1/schr            -> submit a record (hex frame)

Public in the middleware sense (``PUBLIC_PREFIXES``): a device that is DEGRADED
with an expired token must still be able to report in -- the record's CMAC is
what proves it is the device. If a valid bearer token for the SAME device is
presented the channel counts as AUTHENTICATED, and then an invalid record
(bad MAC, rollback, replay, unknown digest, recompute mismatch) quarantines the
device at once (docs/schr.md "Channel authentication"). Without it an invalid
record is rejected and audited and changes nothing.

Every failure is the same answer: ``400 {"accepted": false}``. The reason code is
in the audit log (``schr_audit``) and nowhere a device can read.
"""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from core.zerotrust.nonce_store import NonceRateLimited
from core.zerotrust.puf_registry import NotEnrolled
from gateway.api.dependencies import get_auth_engine, get_schr_service
from gateway.api.peer_cert import peer_cert_der

router = APIRouter()


class ChallengeRequest(BaseModel):
    device_id: str


class SubmitRequest(BaseModel):
    frame: str


def channel_scope(request: Request, authorization: str, device_id: str) -> str | None:
    """The nonce pool this request may use, or ``None`` = REFUSED.

    ``""`` is the pool of a channel PROVEN to be ``device_id`` (a valid bearer whose
    ``sub`` is that device). Anything else gets no SCHR nonce at all: a request
    naming device X from any other identity (another device's bearer, no bearer, a
    forged ``X-Client-Cert-CN``) is refused, so there is no pool an outsider can
    fill and nothing of X's an outsider can evict. The ``X-Client-Cert-CN`` header
    is NOT an identity (any client can set it, and it is no longer read at all). A
    bearer bound to a certificate (C-20) counts only on a connection presenting that
    certificate: a copied token does not open X's pool.
    (``/auth/challenge`` cannot require this -- it is the step that obtains the
    bearer -- and keeps per-source pools plus the per-bucket rate limit.)"""
    token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
    claims = (get_auth_engine().validate_token(token, peer_cert_der=peer_cert_der(request))
              if token else None)
    if claims is not None and claims.get("sub") == device_id:
        return ""
    return None


def _source(request: Request) -> str:
    return request.client.host if request.client and request.client.host else "unknown"


@router.post("/challenge")
def challenge(req: ChallengeRequest, request: Request,
              authorization: str = Header(default="")):
    scope = channel_scope(request, authorization, req.device_id)
    if scope is None:
        return JSONResponse(status_code=403, content={"detail": "not authenticated as this device"})
    try:
        nonce = get_schr_service().challenge(req.device_id, scope)
    except NotEnrolled:
        nonce = secrets.token_bytes(16)             # decoy: enrolment is not enumerable
    except NonceRateLimited:
        return JSONResponse(status_code=429, content={"detail": "too many challenges"},
                            headers={"Retry-After": "10"})
    return {"nonce": nonce.hex()}


@router.post("")
def submit(req: SubmitRequest, request: Request, authorization: str = Header(default="")):
    try:
        frame = bytes.fromhex(req.frame)
    except ValueError:
        return JSONResponse(status_code=400, content={"accepted": False})
    token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
    claims = (get_auth_engine().validate_token(token, peer_cert_der=peer_cert_der(request))
              if token else None)
    device = claims["sub"] if claims else None
    # the pool is chosen by the CHANNEL, never by the frame: a bearer-authenticated
    # channel draws from the pool a bearer-authenticated challenge filled; anything
    # else from the pool private to this source address
    scope = "" if claims else _source(request)
    res = get_schr_service().submit(frame, authenticated_device=device, source=scope)
    if not res.accepted:
        return JSONResponse(status_code=400, content={"accepted": False})
    return {"accepted": True}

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

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from core.zerotrust.puf_registry import NotEnrolled
from gateway.api.dependencies import get_auth_engine, get_schr_service

router = APIRouter()


class ChallengeRequest(BaseModel):
    device_id: str


class SubmitRequest(BaseModel):
    frame: str


@router.post("/challenge")
def challenge(req: ChallengeRequest):
    try:
        nonce = get_schr_service().challenge(req.device_id)
    except NotEnrolled:
        nonce = secrets.token_bytes(16)             # decoy: enrolment is not enumerable
    return {"nonce": nonce.hex()}


@router.post("")
def submit(req: SubmitRequest, authorization: str = Header(default="")):
    try:
        frame = bytes.fromhex(req.frame)
    except ValueError:
        return JSONResponse(status_code=400, content={"accepted": False})
    token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
    claims = get_auth_engine().validate_token(token) if token else None
    res = get_schr_service().submit(frame, authenticated_device=claims["sub"] if claims else None)
    if not res.accepted:
        return JSONResponse(status_code=400, content={"accepted": False})
    return {"accepted": True}

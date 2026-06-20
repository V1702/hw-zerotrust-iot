"""Admin API (Task 12.1 — authorization surface).

A privileged surface that is segregated from device tokens entirely: every
method requires an ``scope == "admin"`` claim (see ``require_admin``). Device
tokens — even hardware-trust ones — never carry that scope, so the whole router
returns 403 for them. This is the HTTP-level authorization layer that the
penetration suite exercises (escalation + all-method policy-bypass attempts).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from gateway.api.dependencies import (
    require_admin, get_auth_engine, get_policy_engine,
)

router = APIRouter()


@router.api_route("/audit", methods=["GET", "POST", "PUT", "DELETE"])
async def admin_audit(request: Request, _admin=Depends(require_admin)):
    """Return the auth + policy audit trail (admin-only, all methods guarded)."""
    return {
        "auth_events": get_auth_engine().get_audit_log(50),
        "policy_audit": get_policy_engine().get_audit_log(50),
    }

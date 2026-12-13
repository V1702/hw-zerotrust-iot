"""Zero-Trust Gateway — FastAPI application (Task 10.1).

Security posture (production deployment):
  * HTTPS only, TLS 1.3 — terminated by uvicorn with ``ssl_version`` pinned to
    TLS 1.3 (see ``gateway.startup.uvicorn_tls_kwargs``); plaintext is never
    served. HSTS is emitted on every response.
  * Client certificates (C-20, R7) — the listener asks for a client certificate
    (``CERT_OPTIONAL``: the dashboard shell cannot present one) and verifies any
    presented one against the Phase-3 CA chain. The handshake certificate is put in the
    ASGI scope by ``gateway.api.peer_cert`` (never read from a header; the old
    ``X-Client-Cert-CN`` header is ignored). With ``ZT_CERT_BOUND_TOKENS=1`` a device
    token is bound to the certificate it logged in with (RFC 8705 ``cnf``) and is
    accepted only on a connection presenting that certificate.
  * Rate limiting — 1000 requests/min per device (sliding window, per identity).
  * JWT auth middleware — every non-public route requires a valid RS256 bearer
    token issued by the gateway's AuthEngine.
  * Request-ID tracking + structured JSON access logging on every request.

NOTE: under Starlette's in-process ``TestClient`` there is no real socket, so
TLS/mTLS are enforced by the deployment layer, not re-implemented here. The
middleware below is transport-agnostic and runs identically in both cases.
"""
from __future__ import annotations

import os
import time
import uuid
from collections import deque
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from gateway.api.peer_cert import peer_cert_der, peer_cn
from gateway.api.routes import (
    admin, auth, dashboard, devices, metrics, monitoring, policies, schr)

# --------------------------------------------------------------------------- #
# Structured JSON logging
# --------------------------------------------------------------------------- #
# Adds the gateway's own JSON sink; never removes a handler someone else
# installed (see gateway/api/_logsetup.py).
from gateway.api._logsetup import configure_gateway_logging  # noqa: E402

configure_gateway_logging()

# Paths that bypass JWT auth (health/readiness, docs, and the auth endpoints
# themselves — you cannot present a token before you have one).
PUBLIC_PREFIXES = (
    "/health", "/ready", "/docs", "/redoc", "/openapi.json",
    "/api/v1/auth",
    # R2: SCHR submission. Public so a DEGRADED device with an expired token can
    # still report in -- the record's CMAC is the proof; a bearer for the same
    # device additionally marks the channel authenticated (routes/schr.py).
    "/api/v1/schr",
)

# --------------------------------------------------------------------------- #
# Oversight dashboard shell (FUTURE_WORK §4 T5) — OFF unless ZT_TRIAGE_UI=1.
#
# A browser cannot set an Authorization header on a top-level navigation, so a
# dashboard page served from an authenticated route can never be opened. The
# shell is therefore served publicly — but ONLY the shell: it is a static file
# containing no device ids, no model numbers and no queue rows. Every figure it
# displays arrives from an authenticated fetch the operator's token
# authorises, so an unauthenticated visitor sees an empty frame.
#
# Widening the public surface is not something to do silently, so it is behind
# its own flag. Unset (the default) the route does not exist and
# PUBLIC_PREFIXES is byte-identical to before. Rollback: unset ZT_TRIAGE_UI.
# The token is never placed in a URL — it goes in the fetch header, and the
# page keeps it in sessionStorage only.
# --------------------------------------------------------------------------- #
TRIAGE_UI_ENABLED = os.environ.get("ZT_TRIAGE_UI", "").strip() in ("1", "true", "TRUE")
if TRIAGE_UI_ENABLED:
    PUBLIC_PREFIXES = PUBLIC_PREFIXES + ("/ui",)

RATE_LIMIT_PER_MIN = 1000
#: all of one source address's unauthenticated traffic, whatever identity it claims
HOST_RATE_LIMIT_PER_MIN = 10 * RATE_LIMIT_PER_MIN
_RATE_WINDOW_S = 60.0
_RATE_PRUNE_ABOVE = 20_000
# bucket key -> deque[timestamps]
_rate_buckets: dict[str, deque] = {}


app = FastAPI(
    title="Hardware Zero-Trust IoT Gateway",
    version="1.0.0",
    description="Zero-trust authentication, micro-segmentation and "
                "AI side-channel defense gateway.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://localhost"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Device-ID"],
)


def _client_identity(request: Request) -> str:
    """Best identity available for LOGGING: the handshake certificate's CN > the
    ``X-Device-ID`` header > client host. The header is a claim any client can set; the CN
    is the certificate the TLS handshake verified. Neither is a rate-limit key by itself
    (see :func:`_rate_keys`)."""
    return (
        peer_cn(peer_cert_der(request))
        or request.headers.get("X-Device-ID")
        or (request.client.host if request.client else "anonymous")
    )


#: the re-login routes: a GENUINE expired bearer still keys these on its device
RELOGIN_PATHS = ("/api/v1/auth/challenge", "/api/v1/auth/device")


def _rate_keys(request: Request, claims: dict | None,
               relogin: dict | None = None) -> list[tuple[str, int]]:
    """The buckets a request is counted against, as ``(key, limit per minute)``.

    Keys come ONLY from an authenticated identity, never from a header or body field
    the caller chooses (A-R2-6):

    * a valid bearer -> ``sub:<device>``;
    * on the re-login routes, a genuine bearer expired within the grace
      (``AuthEngine.relogin_claims``) -> ``sub:<device>`` too: the device's own
      bucket, so its way back in is not shared with anyone on its source address;
    * everything else -> ``unauth:<source address>``, ONE pool per source that never
      touches a device bucket. A claimed ``X-Device-ID`` is logged, not counted.
    """
    if claims and claims.get("sub"):
        return [(f"sub:{claims['sub']}", RATE_LIMIT_PER_MIN)]
    if relogin and relogin.get("sub"):
        return [(f"sub:{relogin['sub']}", RATE_LIMIT_PER_MIN)]
    host = request.client.host if request.client and request.client.host else "anonymous"
    return [(f"unauth:{host}", HOST_RATE_LIMIT_PER_MIN)]


def _rate_check_and_count(keys: list[tuple[str, int]], now: float) -> bool:
    """True = allowed (and counted in EVERY bucket); False = some bucket is full (and
    nothing is counted: a refused request must not spend anyone's budget)."""
    if len(_rate_buckets) > _RATE_PRUNE_ABOVE:
        for k in [k for k, b in _rate_buckets.items()
                  if not b or now - b[-1] > _RATE_WINDOW_S]:
            del _rate_buckets[k]
    for key, limit in keys:
        bucket = _rate_buckets.get(key)
        if bucket is None:
            continue
        while bucket and now - bucket[0] > _RATE_WINDOW_S:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
    for key, _ in keys:
        _rate_buckets.setdefault(key, deque()).append(now)
    return True


def _is_public(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") or path.startswith(p)
               for p in PUBLIC_PREFIXES)


@app.middleware("http")
async def gateway_middleware(request: Request, call_next):
    """Single ASGI middleware chain: request-id → rate-limit → JWT → log."""
    start = time.perf_counter()
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    request.state.request_id = request_id
    identity = _client_identity(request)
    request.state.identity = identity
    peer = peer_cert_der(request)          # the handshake certificate, or None
    request.state.client_cert_cn = peer_cn(peer)
    path = request.url.path

    # --- rate limiting: per authenticated device, else one pool per source ----- #
    # --- address (see _rate_keys) ---------------------------------------------- #
    authz = request.headers.get("Authorization", "")
    token = authz[7:] if authz.lower().startswith("bearer ") else ""
    claims = relogin = None
    if token:
        from gateway.api.dependencies import get_auth_engine
        claims = get_auth_engine().validate_token(token, peer_cert_der=peer)
        if claims is None and path in RELOGIN_PATHS:
            relogin = get_auth_engine().relogin_claims(token, peer_cert_der=peer)
    if not _rate_check_and_count(_rate_keys(request, claims, relogin), time.time()):
        logger.bind(request_id=request_id, identity=identity).warning("rate_limited")
        return JSONResponse(
            status_code=429,
            content={"detail": "rate limit exceeded", "limit": RATE_LIMIT_PER_MIN},
            headers={"X-Request-ID": request_id, "Retry-After": "60"},
        )

    # --- JWT auth on protected routes --------------------------------------- #
    if not _is_public(path):
        if not claims:
            return JSONResponse(
                status_code=401,
                content={"detail": "missing or invalid bearer token"},
                headers={"X-Request-ID": request_id,
                         "WWW-Authenticate": "Bearer"},
            )
        request.state.claims = claims

    # --- dispatch + access log ---------------------------------------------- #
    try:
        response = await call_next(request)
    except Exception:  # noqa: BLE001 — convert to structured 500
        logger.bind(request_id=request_id, identity=identity,
                    path=path).exception("unhandled_error")
        return JSONResponse(
            status_code=500,
            content={"detail": "internal error", "request_id": request_id},
            headers={"X-Request-ID": request_id},
        )

    elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    logger.bind(
        request_id=request_id, identity=identity, method=request.method,
        path=path, status=response.status_code, latency_ms=elapsed_ms,
    ).info("request")
    return response


# --------------------------------------------------------------------------- #
# Routers
# --------------------------------------------------------------------------- #
app.include_router(auth.router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(schr.router, prefix="/api/v1/schr", tags=["schr"])
app.include_router(devices.router, prefix="/api/v1/devices", tags=["devices"])
app.include_router(monitoring.router, prefix="/api/v1/monitoring", tags=["monitoring"])
app.include_router(policies.router, prefix="/api/v1/policies", tags=["policies"])
app.include_router(dashboard.router, prefix="/api/v1/dashboard", tags=["dashboard"])
app.include_router(admin.router, prefix="/api/v1/admin", tags=["admin"])
# Read-only ops metrics (D5). Deliberately NOT added to PUBLIC_PREFIXES: it
# reports device identifiers and per-device attack counts, which is exactly the
# reconnaissance an attacker wants. /health and /ready stay public; this needs
# a bearer token like any other operational route.
app.include_router(metrics.router, prefix="/metrics", tags=["metrics"])

# Oversight dashboard shell (§4 T5). Static, data-free, and only mounted when
# ZT_TRIAGE_UI=1 — see the note beside PUBLIC_PREFIXES.
if TRIAGE_UI_ENABLED:
    from fastapi.responses import HTMLResponse

    _TRIAGE_UI = Path(__file__).with_name("static") / "triage_dashboard.html"

    @app.get("/ui/triage", response_class=HTMLResponse, tags=["dashboard"])
    async def triage_ui() -> HTMLResponse:
        """The shell only. No data is embedded; the page fetches everything
        with the operator's own bearer token."""
        return HTMLResponse(_TRIAGE_UI.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# Liveness / readiness (public)
# --------------------------------------------------------------------------- #
@app.get("/health")
async def health():
    """Liveness probe — process is up. Intentionally dependency-free + fast."""
    return {"status": "ok", "service": "ztiot-gateway", "version": "1.0.0"}


@app.get("/ready")
async def ready():
    """Readiness probe — reports dependency health (DB, MQTT, HSM, AI model)."""
    from gateway.startup import readiness_report
    report = readiness_report()
    code = 200 if report["ready"] else 503
    return JSONResponse(status_code=code, content=report)


@app.on_event("startup")
async def _startup():
    logger.bind(event="startup").info("gateway starting")
    import asyncio
    from gateway.startup import crl_startup_check, RENEWAL_RECHECK_S

    async def _renewal_watch():                # a gateway that stays up is checked too (C-07 review)
        while True:
            await asyncio.sleep(RENEWAL_RECHECK_S)
            try:
                await asyncio.to_thread(crl_startup_check)
            except Exception as exc:           # noqa: BLE001 -- warn-only, never kills the loop
                logger.bind(event="crl_startup_check").warning(f"!!! renewal re-check error: {exc}")

    app.state.renewal_watch = asyncio.create_task(_renewal_watch())


@app.on_event("shutdown")
async def _shutdown():
    logger.bind(event="shutdown").info("gateway shutting down")

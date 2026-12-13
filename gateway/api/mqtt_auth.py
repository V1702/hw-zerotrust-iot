"""MQTT broker authentication/authorisation backend (R1).

Served on its own port to the broker only (mosquitto-go-auth, HTTP backend,
``response_mode status``), and backed by the SAME singletons as the HTTPS API:

    POST /mqtt/user       CONNECT: username = device id, password = its JWT.
                          200 iff the token validates (signature, expiry, jti
                          not blacklisted, trust-state lifetime) AND its
                          subject is the username. Otherwise 403.
    POST /mqtt/acl        PUBLISH/SUBSCRIBE: 200 iff the policy engine allows
                          "<verb>:<topic>" for the device -- which consults the
                          device's trust state (DEGRADED denies sensitive
                          actions; QUARANTINED/REVOKED deny everything).
    POST /mqtt/superuser  always 403: no MQTT identity bypasses the ACL.

So a revoked JWT is refused at the broker exactly as it is at the HTTPS API,
because both ask the same AuthEngine. The broker's mTLS listener checks the
client certificate (and the CRL) BEFORE any of this runs.
"""
from __future__ import annotations

from fastapi import FastAPI, Request, Response
from loguru import logger

from gateway.api.dependencies import (get_auth_engine, get_device_registry,
                                      get_policy_engine)

app = FastAPI(title="ztiot-mqtt-auth", docs_url=None, redoc_url=None,
              openapi_url=None)

#: mosquitto access bits as go-auth forwards them
MOSQ_ACL_READ, MOSQ_ACL_WRITE, MOSQ_ACL_SUBSCRIBE = 1, 2, 4


async def _params(request: Request) -> dict:
    if request.headers.get("content-type", "").startswith("application/json"):
        return dict(await request.json())
    return dict(await request.form())


@app.post("/mqtt/user")
async def mqtt_user(request: Request) -> Response:
    p = await _params(request)
    username, token = str(p.get("username", "")), str(p.get("password", ""))
    # NOT certificate-bound (C-20, listed as NOT done): the broker's go-auth backend does
    # not forward the client certificate, so there is nothing to compare. The broker's own
    # mTLS listener checks the certificate and the CRL before this runs. With
    # ZT_CERT_BOUND_TOKENS set the token still verifies here (peer check not requested).
    # tests/unit/test_c20_call_sites.py allow-lists this file by name.
    claims = get_auth_engine().validate_token(token) if token else None
    ok = bool(claims) and claims.get("sub") == username
    logger.info(f"MQTT CONNECT {username!r}: {'ALLOW' if ok else 'DENY'}")
    return Response(status_code=200 if ok else 403)


@app.post("/mqtt/acl")
async def mqtt_acl(request: Request) -> Response:
    p = await _params(request)
    username, topic = str(p.get("username", "")), str(p.get("topic", ""))
    acc = int(p.get("acc", 0))
    verb = "publish" if acc & MOSQ_ACL_WRITE else "subscribe"
    # the trust LEVEL the device authenticated with (hardware/software), as
    # recorded at token issuance; the trust STATE is applied by the engine.
    rec = get_device_registry().get(username)
    level = rec.trust_level if rec is not None else "unknown"
    decision = get_policy_engine().evaluate(username, f"{verb}:{topic}",
                                            {"trust_level": level})
    logger.info(f"MQTT ACL {username!r} {verb}:{topic}: "
                f"{'ALLOW' if decision.allow else 'DENY'} ({decision.reason})")
    return Response(status_code=200 if decision.allow else 403)


@app.post("/mqtt/superuser")
async def mqtt_superuser(request: Request) -> Response:
    return Response(status_code=403)

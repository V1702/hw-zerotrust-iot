"""C-20 step 4: the peer certificate reaches the app through a REAL TLS handshake.

Tests that put the certificate into the scope by hand only prove the app logic. This one
starts uvicorn (the pinned version) on loopback with TLS and ``CERT_OPTIONAL`` -- the
gateway's own setting -- and connects with httpx / websockets and real client
certificates, generated in ``tmp_path`` (nothing committed).

Evidence tier: SW-MEASURED (loopback, in-process). Not a deployment claim (L-17).
"""
from __future__ import annotations

import asyncio
import json
import socket
import ssl
import threading
import time

import httpx
import pytest
import uvicorn

from core.zerotrust import cert_binding as cb
from gateway.api.peer_cert import PEER_CERT_KEY, peer_cert_protocols, peer_cn
from tests.pki_factory import build_test_pki


def der_of_file(path: str) -> bytes:
    return ssl.PEM_cert_to_DER_cert(open(path, encoding="ascii").read())


async def echo_app(scope, receive, send):
    """Reports the thumbprint of whatever certificate the SERVER put in the scope."""
    if scope["type"] == "lifespan":
        while True:
            msg = await receive()
            if msg["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            else:
                await send({"type": "lifespan.shutdown.complete"})
                return
    der = scope.get(PEER_CERT_KEY)
    body = json.dumps({"thumb": cb.x5t_s256(der) if der else None,
                       "cn": peer_cn(der)}).encode()
    if scope["type"] == "websocket":
        await receive()
        await send({"type": "websocket.accept"})
        await send({"type": "websocket.send", "text": body.decode()})
        await send({"type": "websocket.close", "code": 1000})
        return
    await receive()
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})


class _Server(uvicorn.Server):
    def install_signal_handlers(self):      # not the main thread
        pass


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Running:
    def __init__(self, app, pki, hooked: bool, client_ca: str | None = None,
                 production: bool = False):
        self.port = _free_port()
        if production:      # exactly what ``python -m gateway`` passes to uvicorn.run
            from gateway.startup import uvicorn_tls_kwargs
            tls = uvicorn_tls_kwargs()
        else:
            tls = dict(ssl_certfile=pki["gateway_cert"], ssl_keyfile=pki["gateway_key"],
                       ssl_ca_certs=client_ca or pki["ca"], ssl_cert_reqs=ssl.CERT_OPTIONAL,
                       **(peer_cert_protocols() if hooked else {}))
        self.tls = tls
        cfg = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning",
                             lifespan="off", **tls)
        self.server = _Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                return self
            time.sleep(0.05)
        raise RuntimeError("uvicorn did not start")

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=10)

    @property
    def url(self):
        return f"https://localhost:{self.port}"


@pytest.fixture(scope="module")
def pki(throwaway_pki):
    return throwaway_pki


@pytest.fixture(scope="module")
def rogue_pki(tmp_path_factory):
    """A DIFFERENT CA: certificates from it must not complete the handshake."""
    return build_test_pki(tmp_path_factory.mktemp("rogue_pki"))


@pytest.fixture(scope="module")
def hooked(pki):
    with Running(echo_app, pki, hooked=True) as r:
        yield r


def client(pki, who: str | None) -> httpx.Client:
    cert = (pki[f"{who}_cert"], pki[f"{who}_key"]) if who else None
    return httpx.Client(verify=pki["ca"], cert=cert, timeout=10)


# ------------------------------ HTTP --------------------------------------------------
def test_no_client_certificate_means_none_in_the_scope(hooked, pki):
    with client(pki, None) as c:
        assert c.get(hooked.url).json() == {"thumb": None, "cn": None}


def test_each_certificate_is_seen_as_itself(hooked, pki):
    for who in ("device_001", "device_002"):
        with client(pki, who) as c:
            got = c.get(hooked.url).json()
        assert got["thumb"] == cb.x5t_s256(der_of_file(pki[f"{who}_cert"]))
        assert got["cn"] == {"device_001": "ztiot-device-001", "device_002": "ztiot-device-002"}[who]


def test_two_connections_never_see_each_others_certificate(hooked, pki):
    a = cb.x5t_s256(der_of_file(pki["device_001_cert"]))
    b = cb.x5t_s256(der_of_file(pki["device_002_cert"]))
    with client(pki, "device_001") as ca, client(pki, "device_002") as cb_, client(pki, None) as cn:
        for _ in range(3):                  # keep-alive: same connection, many requests
            assert ca.get(hooked.url).json()["thumb"] == a
            assert cb_.get(hooked.url).json()["thumb"] == b
            assert cn.get(hooked.url).json()["thumb"] is None


def test_a_certificate_from_another_ca_does_not_complete_the_handshake(hooked, pki, rogue_pki):
    with pytest.raises((httpx.TransportError, ssl.SSLError)):
        with httpx.Client(verify=pki["ca"], timeout=10,
                          cert=(rogue_pki["device_001_cert"], rogue_pki["device_001_key"])) as c:
            c.get(hooked.url)
    with client(pki, "device_001") as c:    # paired accepts-good, same server
        assert c.get(hooked.url).status_code == 200


def test_a_request_header_cannot_set_the_peer_certificate(hooked, pki):
    forged = {"X-Client-Cert-CN": "ztiot-device-002", PEER_CERT_KEY: "AAAA",
              "ztiot-peer-cert-der": "AAAA"}
    with client(pki, None) as c:
        assert c.get(hooked.url, headers=forged).json() == {"thumb": None, "cn": None}


def test_mutation__without_the_hook_no_request_has_a_certificate(pki):
    """The hook is what supplies the certificate: stock uvicorn gives the app nothing."""
    with Running(echo_app, pki, hooked=False) as plain:
        with client(pki, "device_001") as c:
            assert c.get(plain.url).json() == {"thumb": None, "cn": None}


# ------------------------------ websocket ---------------------------------------------
def _ws_get(url: str, pki, who: str | None):
    import websockets
    ctx = ssl.create_default_context(cafile=pki["ca"])
    if who:
        ctx.load_cert_chain(pki[f"{who}_cert"], pki[f"{who}_key"])

    async def go():
        async with websockets.connect(url.replace("https", "wss"), ssl=ctx) as ws:
            return json.loads(await ws.recv())
    return asyncio.run(go())


def test_the_websocket_scope_carries_the_certificate_too(hooked, pki):
    assert _ws_get(hooked.url, pki, None)["thumb"] is None
    got = _ws_get(hooked.url, pki, "device_001")
    assert got["thumb"] == cb.x5t_s256(der_of_file(pki["device_001_cert"]))


# ------------------------------ unit: the helpers -------------------------------------
def test_peer_cert_der_ignores_anything_that_is_not_bytes():
    from gateway.api.peer_cert import peer_cert_der

    class Conn:
        def __init__(self, v):
            self.scope = {PEER_CERT_KEY: v} if v is not ... else {}

    assert peer_cert_der(Conn(b"\x30\x00")) == b"\x30\x00"
    for bad in (None, "", b"", "text", 7, ...):
        assert peer_cert_der(Conn(bad)) is None


def test_peer_cn_of_garbage_is_none():
    assert peer_cn(None) is None and peer_cn(b"") is None and peer_cn(b"not a cert") is None


# ------------------ the real gateway app, a real handshake, a real login --------------
@pytest.fixture
def gateway_over_tls(pki, tmp_path, monkeypatch):
    """The gateway app behind the hook, with the LAB CA as the client-certificate trust
    anchor (so device certificates issued by the gateway's own IdentityManager are valid
    TLS client certificates) and the throwaway PKI's leaf as the server certificate."""
    import os
    monkeypatch.setenv(cb.FLAG, "1")
    from gateway.api.main import app
    from tests.r2_support import gateway_stack
    stack = gateway_stack()

    def device(name):
        rd = stack.provision(name)
        crt, key = tmp_path / f"{name}.crt", tmp_path / f"{name}.key"
        crt.write_bytes(rd.cert_pem)
        key.write_bytes(rd.device.private_key_pem())
        return rd, (str(crt), str(key))

    with Running(app, pki, hooked=True, client_ca=os.environ["ZT_CA_CHAIN_PATH"]) as srv:
        yield srv, stack, device


def test_full_login_over_a_real_handshake_binds_the_token_and_refuses_a_thief(
        gateway_over_tls, pki):
    from jose import jwt
    from tests.r2_support import http_login
    srv, stack, device = gateway_over_tls
    a, a_cert = device("c20-tls-a")
    b, b_cert = device("c20-tls-b")

    def conn(cert):
        return httpx.Client(base_url=srv.url, verify=pki["ca"], cert=cert, timeout=20)

    # login: no certificate -> refused; own certificate -> a bound token
    with conn(None) as c:
        assert http_login(c, stack, a).status_code == 401
    with conn(b_cert) as c:                       # B's connection, A's cert and PUF proof
        assert http_login(c, stack, a).status_code == 401
    with conn(a_cert) as c:
        r = http_login(c, stack, a)
        assert r.status_code == 200, r.text
        token = r.json()["access_token"]
    der_a = ssl.PEM_cert_to_DER_cert(a.cert_pem.decode())
    assert jwt.get_unverified_claims(token)["cnf"] == {"x5t#S256": cb.x5t_s256(der_a)}

    # use: the owner is accepted; B holding A's token, and a cert-less caller, are not
    h = {"Authorization": f"Bearer {token}"}
    with conn(a_cert) as c:
        assert c.get("/api/v1/devices", headers=h).status_code == 200
    with conn(b_cert) as c:
        assert c.get("/api/v1/devices", headers=h).status_code == 401
        assert c.get("/api/v1/auth/verify", headers=h).status_code == 401
    with conn(None) as c:
        assert c.get("/api/v1/devices", headers=h).status_code == 401
        # a forged header changes nothing
        assert c.get("/api/v1/devices", headers={**h, "X-Client-Cert-CN": a.device_id}
                     ).status_code == 401


# ----------------------- rollback, over the PRODUCTION startup config ------------------
def test_rollback_over_the_production_startup_config(pki, tmp_path, monkeypatch):
    """Flag on -> bound token. Flag unset and restart (``uvicorn_tls_kwargs()`` then has no
    hook) -> that token is REFUSED (a fresh login is required) and a new login is unbound
    and works. Flag on again -> the bound token works again; the unbound one does not.

    The listener is built by ``gateway.startup.uvicorn_tls_kwargs()`` itself, the dict
    ``python -m gateway`` hands to uvicorn, so the startup wiring is covered here."""
    import os
    from jose import jwt
    from gateway.api.main import app
    from tests.r2_support import gateway_stack, http_login

    monkeypatch.setenv("GATEWAY_CA", os.environ["ZT_CA_CHAIN_PATH"])
    monkeypatch.setenv("GATEWAY_CERT", pki["gateway_cert"])
    monkeypatch.setenv("GATEWAY_KEY", pki["gateway_key"])
    stack = gateway_stack()
    rd = stack.provision("c20-rollback")
    crt, key = tmp_path / "rb.crt", tmp_path / "rb.key"
    crt.write_bytes(rd.cert_pem)
    key.write_bytes(rd.device.private_key_pem())
    cert = (str(crt), str(key))

    def serve(flag: str | None):
        if flag is None:
            monkeypatch.delenv(cb.FLAG, raising=False)
        else:
            monkeypatch.setenv(cb.FLAG, flag)
        return Running(app, pki, hooked=False, production=True)

    def conn(srv, c=cert):
        return httpx.Client(base_url=srv.url, verify=pki["ca"], cert=c, timeout=20)

    # 1. flag on: the hook is in the startup kwargs, login binds, the owner is accepted
    with serve("1") as srv:
        assert "http" in srv.tls and "ws" in srv.tls
        with conn(srv) as c:
            r = http_login(c, stack, rd)
            assert r.status_code == 200, r.text
            bound = r.json()["access_token"]
            assert "cnf" in jwt.get_unverified_claims(bound)
            assert c.get("/api/v1/devices", headers={"Authorization": f"Bearer {bound}"}
                         ).status_code == 200

    # 2. ROLLBACK (flag unset, restart): no hook, so the bound token is refused even over
    #    its own certificate; a fresh login works and is unbound
    with serve(None) as srv:
        assert "http" not in srv.tls and "ws" not in srv.tls
        with conn(srv) as c:
            assert c.get("/api/v1/devices", headers={"Authorization": f"Bearer {bound}"}
                         ).status_code == 401
            r = http_login(c, stack, rd)
            assert r.status_code == 200, r.text
            unbound = r.json()["access_token"]
            assert "cnf" not in jwt.get_unverified_claims(unbound)
            assert c.get("/api/v1/devices", headers={"Authorization": f"Bearer {unbound}"}
                         ).status_code == 200

    # 3. flag on again: the bound token works again, the unbound one is refused
    with serve("1") as srv:
        with conn(srv) as c:
            assert c.get("/api/v1/devices", headers={"Authorization": f"Bearer {bound}"}
                         ).status_code == 200
            assert c.get("/api/v1/devices", headers={"Authorization": f"Bearer {unbound}"}
                         ).status_code == 401

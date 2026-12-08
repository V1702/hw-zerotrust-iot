"""The TLS client certificate of the connection a request arrived on (C-20, R7).

uvicorn terminates TLS but does not tell the app who the peer is. These protocol
subclasses read the handshake certificate from the connection's ``ssl_object`` once,
when the connection is made, and put its DER bytes in the ASGI scope under
:data:`PEER_CERT_KEY`. The key is set by the server on every http and websocket
scope, replacing anything already there; a request header cannot reach it.

Used only when the gateway is started from Python (``gateway/__main__.py`` ->
``uvicorn.run(app, **uvicorn_tls_kwargs())``). A launcher that starts uvicorn from the
command line (the Docker image's ``CMD``) gets no hook, so no request there has a peer
certificate and a bound token is refused: fail closed. Switching that launcher is L-17.
"""
from __future__ import annotations

from cryptography import x509
from cryptography.x509.oid import NameOID

#: ASGI scope key. Never read from a header.
PEER_CERT_KEY = "ztiot.peer_cert_der"


def peer_cert_der(conn) -> bytes | None:
    """DER of the handshake certificate of ``conn`` (a Request or WebSocket), or None if
    the connection presented none (or did not come through the hook)."""
    der = conn.scope.get(PEER_CERT_KEY)
    return bytes(der) if isinstance(der, (bytes, bytearray)) and der else None


def peer_cn(der: bytes | None) -> str | None:
    """The subject CN of a handshake certificate, or None."""
    if not der:
        return None
    try:
        attrs = x509.load_der_x509_certificate(der).subject.get_attributes_for_oid(
            NameOID.COMMON_NAME)
    except ValueError:
        return None
    return attrs[0].value if attrs else None


def with_peer_cert(app, der: bytes | None):
    """``app`` wrapped so every http/websocket scope carries ``der`` (``None`` = no cert)
    under :data:`PEER_CERT_KEY`, overwriting whatever was there."""
    async def wrapped(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, PEER_CERT_KEY: der}
        await app(scope, receive, send)
    return wrapped


def _hooked(base):
    class PeerCertProtocol(base):
        def connection_made(self, transport):
            super().connection_made(transport)
            ssl_object = transport.get_extra_info("ssl_object")
            der = ssl_object.getpeercert(binary_form=True) if ssl_object is not None else None
            self.app = with_peer_cert(self.app, der or None)
    PeerCertProtocol.__name__ = f"PeerCert{base.__name__}"
    return PeerCertProtocol


def peer_cert_protocols() -> dict:
    """``uvicorn.Config`` keyword arguments (``http``, ``ws``) selecting the same
    implementations ``auto`` would, wrapped with the peer-certificate hook."""
    try:
        import httptools  # noqa: F401
        from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol as http
    except ImportError:
        from uvicorn.protocols.http.h11_impl import H11Protocol as http
    try:
        import websockets  # noqa: F401
        from uvicorn.protocols.websockets.websockets_impl import WebSocketProtocol as ws
    except ImportError:
        from uvicorn.protocols.websockets.wsproto_impl import WSProtocol as ws
    return {"http": _hooked(http), "ws": _hooked(ws)}

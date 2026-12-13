"""Certificate-bound access tokens (RFC 8705), the R7 half of amendment A-R2-6.

A bearer token is not sender-constrained: whoever copies it is the device. A *bound*
token carries ``cnf = {"x5t#S256": <base64url SHA-256 of the DER certificate>}`` and
is accepted only on a TLS connection whose handshake certificate has that thumbprint.

This module is the single place a thumbprint is computed or compared. It has no
dependency on the gateway, so the auth engine and the transport hook share it.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os

#: Passed as ``peer_cert_der`` to mean "the caller did not look at the connection": the
#: binding is not checked. ``None`` is different -- it means "the connection presented no
#: certificate" and is checked (a bound token is then refused).
UNCHECKED = object()

#: the JWT confirmation claim and its RFC 8705 member name
CNF = "cnf"
X5T = "x5t#S256"

#: off by default: with it unset the gateway behaves exactly as before (L-17 turns it on)
FLAG = "ZT_CERT_BOUND_TOKENS"


_ON = ("1", "true", "yes", "on")
_OFF = ("", "0", "false", "no", "off")


def bound_tokens_enabled() -> bool:
    """Login requires and binds a handshake certificate, and a token without ``cnf`` is
    refused wherever the binding is checked. Read at call time so tests can set it.
    A set but unrecognised value raises: a typo must not silently turn the control off."""
    v = os.environ.get(FLAG, "").strip().lower()
    if v in _ON:
        return True
    if v in _OFF:
        return False
    raise ValueError(f"{FLAG}={v!r} is not one of {_ON + _OFF[1:]}")


def thumbprint_hex(der: bytes) -> str:
    """SHA-256 of the DER certificate, hex (the existing ``cert_thumbprint`` claim)."""
    return hashlib.sha256(der).hexdigest()


def x5t_s256(der: bytes) -> str:
    """RFC 8705 section 3.1: base64url, no padding, of the SHA-256 of the DER."""
    return base64.urlsafe_b64encode(hashlib.sha256(der).digest()).rstrip(b"=").decode("ascii")


def cnf_claim(der: bytes) -> dict:
    return {X5T: x5t_s256(der)}


def matches(claims: dict, peer_cert_der: bytes | None) -> bool:
    """True iff the token is bound and the connection's handshake certificate is the
    one it is bound to. A missing or empty certificate, an unbound token and a
    malformed ``cnf`` are all False."""
    cnf = claims.get(CNF)
    if not isinstance(cnf, dict) or not peer_cert_der:
        return False
    expected = cnf.get(X5T)
    if not isinstance(expected, str) or not expected:
        return False
    return hmac.compare_digest(expected.encode(), x5t_s256(peer_cert_der).encode())

"""§2.7 P3 — revocation is enforced, proven by a POSITIVE CONTROL.

The lesson this file is built around cost two earlier items. §4.8 armed a
triage band, measured 0 of 183 offline and 0 of 123 live, and could not say
whether that zero meant "nothing qualified" or "the producer was dead" — there
was no positive control. Item (4c)'s gate C4 was given teeth for the same
reason: an admissibility check that accepts everything proves nothing.

So the central test here does not assert "revocation checking ran". It revokes
``device_002``, and in the **same test**, over real TLS 1.3 loopback
handshakes, asserts:

  * ``device_001`` — not revoked — still completes the handshake, **and**
  * ``device_002`` — revoked — is REJECTED, with the rejection reason captured.

and a third arm, which is the one that makes the first two mean anything:

  * with revocation checking OFF, ``device_002`` **connects**. The rejection is
    caused by the CRL, not by something incidental about that certificate.

A test where nothing is revoked, or where the revoked leaf was never shown to
be otherwise acceptable, is not evidence.
"""
import socket
import ssl
import threading

import pytest

from core.zerotrust.mtls_config import (
    CRLUnavailableError, MTLSConfig, PKI_CRL_ENV, apply_crl_checking,
    resolve_trust_anchor)
from tests.pki_factory import build_test_pki


@pytest.fixture(scope="module")
def revoked_pki(tmp_path_factory):
    """A PKI in which device_002 — and only device_002 — is revoked."""
    return build_test_pki(tmp_path_factory.mktemp("crl_pki"),
                          revoked=("device_002",))


def _handshake(pki, leaf: str, crl_path):
    """One real TLS 1.3 mTLS handshake. Returns (connected, client_err, server_err).

    The server context is the product under test: built by MTLSConfig with the
    CRL applied exactly as production would apply it.
    """
    cfg = MTLSConfig()
    server_ctx = cfg.generate_ssl_context(
        pki["ca"], pki["gateway_cert"], pki["gateway_key"],
        server_side=True, crl_path=crl_path)
    client_ctx = cfg.generate_ssl_context(
        pki["ca"], pki[f"{leaf}_cert"], pki[f"{leaf}_key"],
        server_side=False, crl_path=None)

    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    holder: dict = {}

    def serve():
        try:
            raw, _ = listener.accept()
            try:
                tls = server_ctx.wrap_socket(raw, server_side=True)
                tls.recv(16)
                tls.sendall(b"ack")
                tls.close()
            finally:
                raw.close()
        except Exception as exc:                              # noqa: BLE001
            holder["server_err"] = f"{type(exc).__name__}: {exc}"

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()

    connected, client_err = False, None
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            with client_ctx.wrap_socket(
                    sock, server_hostname="gateway.ztiot.local") as tls:
                tls.sendall(b"hello")
                connected = tls.recv(16) == b"ack"
    except Exception as exc:                                  # noqa: BLE001
        client_err = f"{type(exc).__name__}: {exc}"
    finally:
        thread.join(timeout=10)
        listener.close()
    return connected, client_err, holder.get("server_err")


# --------------------------------------------------------------------------- #
# THE proof
# --------------------------------------------------------------------------- #
def test_revoked_device_is_rejected_while_unrevoked_device_still_connects(revoked_pki):
    """PC4. Both arms, one CRL, one test."""
    ok_connected, ok_client_err, ok_server_err = _handshake(
        revoked_pki, "device_001", revoked_pki["crl"])
    assert ok_connected, (
        f"unrevoked device_001 must still connect; client={ok_client_err} "
        f"server={ok_server_err}")
    assert ok_server_err is None, ok_server_err

    bad_connected, bad_client_err, bad_server_err = _handshake(
        revoked_pki, "device_002", revoked_pki["crl"])
    assert not bad_connected, "REVOKED device_002 completed the handshake"
    # The rejection reason, captured rather than assumed. The server is where
    # the verification happens, so that is where the reason is authoritative;
    # the client sees either a clean 'certificate revoked' alert or a reset,
    # depending on how fast the peer tears the connection down.
    assert bad_server_err is not None and "revoked" in bad_server_err.lower(), (
        f"expected a revocation failure on the server, got {bad_server_err!r} "
        f"(client saw {bad_client_err!r})")


def test_without_crl_checking_the_revoked_device_connects(revoked_pki):
    """The control that makes the test above evidence rather than coincidence.

    Same certificate, same CA, same code path — only the CRL is withheld. If
    this ever fails, device_002 is being refused for some reason OTHER than
    revocation and the proof above is worthless."""
    connected, client_err, server_err = _handshake(
        revoked_pki, "device_002", crl_path=None)
    assert connected, (
        f"device_002 must be acceptable when revocation is off, otherwise the "
        f"revocation test proves nothing; client={client_err} server={server_err}")


# --------------------------------------------------------------------------- #
# The switch itself
# --------------------------------------------------------------------------- #
def test_crl_is_off_by_default(monkeypatch):
    monkeypatch.delenv(PKI_CRL_ENV, raising=False)
    assert resolve_trust_anchor()["crl"] is None


def test_the_env_var_arms_it(monkeypatch, revoked_pki):
    monkeypatch.setenv(PKI_CRL_ENV, revoked_pki["crl"])
    assert resolve_trust_anchor()["crl"] == revoked_pki["crl"]


def test_a_blank_env_var_is_treated_as_unset(monkeypatch):
    """A path, not a boolean: '' and '   ' must mean off, not a file named ''."""
    monkeypatch.setenv(PKI_CRL_ENV, "   ")
    assert resolve_trust_anchor()["crl"] is None


def test_generate_ssl_context_picks_the_crl_up_from_the_environment(
        monkeypatch, revoked_pki):
    """End to end through the env var, not just the keyword argument."""
    monkeypatch.setenv(PKI_CRL_ENV, revoked_pki["crl"])
    ctx = MTLSConfig().generate_ssl_context(
        revoked_pki["ca"], revoked_pki["gateway_cert"],
        revoked_pki["gateway_key"], server_side=True)
    assert ctx.verify_flags & ssl.VERIFY_CRL_CHECK_LEAF


def test_an_unloadable_crl_is_fatal_not_a_warning(tmp_path):
    """Fail closed. A CRL that silently fails to load leaves the gateway
    accepting revoked certificates while the config says revocation is on."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with pytest.raises(CRLUnavailableError):
        apply_crl_checking(ctx, str(tmp_path / "does-not-exist.crl.pem"))


def test_a_malformed_crl_is_fatal(tmp_path):
    bad = tmp_path / "garbage.crl.pem"
    bad.write_text("-----BEGIN X509 CRL-----\nnot base64 at all\n"
                   "-----END X509 CRL-----\n", encoding="utf-8")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with pytest.raises(CRLUnavailableError):
        apply_crl_checking(ctx, str(bad))


def test_no_crl_leaves_the_verify_flags_untouched():
    """Unset must be byte-identical to before §2.7."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    before = ctx.verify_flags
    assert apply_crl_checking(ctx, None) is False
    assert ctx.verify_flags == before


def test_an_empty_crl_arms_checking_without_revoking_anything(tmp_path):
    """'Revocation is enforced' and 'this leaf is revoked' are separate claims.
    An empty CRL must still arm the check — otherwise a fleet with nothing yet
    revoked would silently run unprotected."""
    pki = build_test_pki(tmp_path / "empty_crl", revoked=())
    connected, client_err, server_err = _handshake(pki, "device_002", pki["crl"])
    assert connected, f"client={client_err} server={server_err}"

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    assert apply_crl_checking(ctx, pki["crl"]) is True
    assert ctx.verify_flags & ssl.VERIFY_CRL_CHECK_LEAF

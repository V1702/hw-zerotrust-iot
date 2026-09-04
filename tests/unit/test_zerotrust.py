"""Unit tests — zero-trust auth, identity manager, mTLS, policy, micro-seg.

Covers Phase 3 (Tasks 3.1-3.3) plus the pre-existing policy/segmentation
modules so the whole ``core/zerotrust`` package stays above 85% coverage.
"""
from __future__ import annotations

import socket
import ssl
import threading
import time
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from jose import jwt

from core.zerotrust.auth_engine import AuthEngine, TOKEN_TTL_SECONDS
from core.zerotrust.identity_manager import IdentityManager
from core.zerotrust.mtls_config import MTLSConfig, ALPN_PROTOCOL

CERTS = Path(__file__).resolve().parents[2] / "certs"


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def idm() -> IdentityManager:
    return IdentityManager()


def _ec_public_pem() -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    return key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo)


# --------------------------------------------------------------------------- #
# Task 3.1 — IdentityManager: certificate issuance + verification
# --------------------------------------------------------------------------- #
def test_create_root_ca(idm):
    ca = idm.create_root_ca("ztiot-unit-ca")
    assert ca.ca_name == "ztiot-unit-ca"
    assert b"CERTIFICATE" in ca.cert_pem
    assert b"PUBLIC KEY" in ca.public_key_pem
    assert ca.serial > 0


def test_issue_and_verify_certificate(idm):
    cert = idm.issue_device_certificate("dev_issue_001", _ec_public_pem(), 365)
    assert b"CERTIFICATE" in cert.to_pem()
    assert len(cert.thumbprint) == 64
    result = idm.verify_certificate(cert.to_pem())
    assert result.is_valid
    assert result.device_id == "dev_issue_001"
    assert bool(result) is True
    assert "dev_issue_001" in str(result)


def test_verify_rejects_garbage(idm):
    result = idm.verify_certificate(b"not a certificate")
    assert not result.is_valid
    assert "parse_error" in result.reason


def test_verify_rejects_foreign_cert(idm):
    """A cert signed by a different CA must fail signature verification."""
    other = IdentityManager()
    foreign = other.issue_device_certificate("foreign", _ec_public_pem(), 365)
    result = idm.verify_certificate(foreign.to_pem())
    assert not result.is_valid
    assert "bad_signature" in result.reason


def test_revocation_flow(idm):
    cert = idm.issue_device_certificate("dev_revoke", _ec_public_pem(), 365)
    assert idm.check_revocation_status(cert.to_pem()) is False
    assert idm.verify_certificate(cert.to_pem()).is_valid
    assert idm.revoke_certificate("dev_revoke", "keyCompromise") is True
    assert idm.check_revocation_status(cert.to_pem()) is True
    assert idm.verify_certificate(cert.to_pem()).reason == "revoked"
    # revoking an unknown device returns False
    assert idm.revoke_certificate("nope", "x") is False


def test_certificate_chain(idm):
    idm.issue_device_certificate("dev_chain", _ec_public_pem(), 365)
    chain = idm.get_certificate_chain("dev_chain")
    assert len(chain) == 2
    assert chain[0].device_id == "dev_chain"
    assert chain[-1].is_ca is True


def test_renew_certificate(idm):
    first = idm.issue_device_certificate("dev_renew", _ec_public_pem(), 30)
    renewed = idm.renew_certificate("dev_renew")
    assert renewed.device_id == "dev_renew"
    assert renewed.serial != first.serial
    with pytest.raises(KeyError):
        idm.renew_certificate("unknown_device")


def test_create_device_csr(idm):
    csr = idm.create_device_csr("dev_csr", b"puf-raw-fingerprint")
    assert b"CERTIFICATE REQUEST" in csr.csr_pem
    assert b"PRIVATE KEY" in csr.key_pem
    assert len(csr.puf_fingerprint) == 64
    # CSR self-signature must validate
    parsed = x509.load_pem_x509_csr(csr.csr_pem)
    assert parsed.is_signature_valid


def test_ocsp_and_crl(idm):
    cert = idm.issue_device_certificate("dev_ocsp", _ec_public_pem(), 365)
    assert idm.ocsp_response(cert.to_pem())["certStatus"] == "good"
    idm.revoke_certificate("dev_ocsp", "superseded")
    assert idm.ocsp_response(cert.to_pem())["certStatus"] == "revoked"
    crl_pem = idm.generate_crl()
    crl = x509.load_pem_x509_crl(crl_pem)
    assert crl.get_revoked_certificate_by_serial_number(cert.serial) is not None


def test_certificate_pinning(idm):
    cert = idm.issue_device_certificate("dev_pin", _ec_public_pem(), 365)
    other = idm.issue_device_certificate("dev_pin2", _ec_public_pem(), 365)
    thumb = idm.pin_certificate("dev_pin", cert.to_pem())
    assert len(thumb) == 64
    assert idm.verify_pin("dev_pin", cert.to_pem()) is True
    assert idm.verify_pin("dev_pin", other.to_pem()) is False
    # unpinned device is not enforced
    assert idm.verify_pin("never_pinned", cert.to_pem()) is True
    assert idm.verify_pin("dev_pin", b"garbage") is False


def test_audit_trail(idm):
    idm.issue_device_certificate("dev_audit", _ec_public_pem(), 365)
    log = idm.get_audit_log()
    assert any(e["event"] == "cert_issued" and e["device_id"] == "dev_audit"
               for e in log)


def test_identity_manager_from_existing_ca():
    src = IdentityManager()
    ca_cert = src.get_ca_cert_pem()
    ca_key = src._ca_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption())
    loaded = IdentityManager(ca_key_pem=ca_key, ca_cert_pem=ca_cert)
    assert loaded.get_ca_cert_pem() == ca_cert


def test_legacy_issue_and_verify(idm):
    cert_pem, key_pem = idm.issue_device_cert("dev_legacy")
    assert b"CERTIFICATE" in cert_pem and b"PRIVATE KEY" in key_pem
    cert = x509.load_pem_x509_certificate(cert_pem)
    der = cert.public_bytes(serialization.Encoding.DER)
    assert idm.verify_device_cert(der) == "dev_legacy"
    assert idm.verify_device_cert(b"garbage") is None


# --------------------------------------------------------------------------- #
# Task 3.2 — AuthEngine: JWT generation/validation, expiry, rate limit, audit
# --------------------------------------------------------------------------- #
@pytest.fixture()
def auth() -> AuthEngine:
    return AuthEngine()


def test_jwt_generation_and_validation(auth):
    token = auth._generate_jwt("dev_jwt", {"trust_level": "hardware"})
    assert isinstance(token, str) and len(token) > 50
    claims = auth.validate_token(token)
    assert claims is not None
    assert claims["sub"] == "dev_jwt"
    assert claims["iss"] == "ztiot-gateway"
    assert claims["aud"] == "ztiot-devices"
    assert claims["trust_level"] == "hardware"
    assert claims["exp"] - claims["iat"] == TOKEN_TTL_SECONDS
    assert "jti" in claims and "device_fingerprint" in claims


def test_token_expiry_enforced(auth):
    """An expired JWT (exp in the past) must not validate."""
    now = int(time.time())
    expired = jwt.encode(
        {"sub": "dev_exp", "iss": "ztiot-gateway", "aud": "ztiot-devices",
         "iat": now - 2000, "exp": now - 1000, "jti": "expired-jti"},
        auth._priv_pem, algorithm="RS256")
    assert auth.validate_token(expired) is None


def test_token_bad_signature_rejected(auth):
    other = AuthEngine()
    token = other._generate_jwt("dev_x", {"trust_level": "software"})
    # Signed by a different key -> our engine must reject it.
    assert auth.validate_token(token) is None


def test_authenticate_device_hardware(auth):
    tok = auth.authenticate_device(
        "dev_auth", b"-----BEGIN CERTIFICATE-----\nx\n",
        challenge_response=b"resp", puf_response=b"puf-bytes")
    assert tok is not None
    assert tok.trust_level == "hardware"
    assert tok.expires_in == TOKEN_TTL_SECONDS
    sess = auth.get_device_session("dev_auth")
    assert sess is not None and sess.trust_level == "hardware"
    assert auth.enforce_continuous_verification("dev_auth") is True


def test_authenticate_rejects_invalid_cert():
    idm = IdentityManager()
    auth = AuthEngine(identity_manager=idm)
    # Cert that the identity manager will reject (not issued by its CA).
    tok = auth.authenticate_device(
        "dev_badcert", b"-----BEGIN CERTIFICATE-----\nbad\n",
        challenge_response=b"resp", puf_response=b"puf")
    assert tok is None


def test_authenticate_challenge_response(auth):
    nonce = auth.issue_challenge("dev_chal")
    # Wrong response fails.
    assert auth.authenticate_device(
        "dev_chal", b"cert", challenge_response=b"wrong",
        puf_response=b"puf") is None
    # Correct response (SHA-256 of nonce) succeeds.
    import hashlib
    auth.issue_challenge("dev_chal2")
    auth._challenges["dev_chal2"] = hashlib.sha256(nonce).digest()
    tok = auth.authenticate_device(
        "dev_chal2", b"cert",
        challenge_response=hashlib.sha256(nonce).digest(),
        puf_response=b"puf")
    assert tok is not None


def test_rate_limiting(auth):
    # 3 attempts allowed, 4th blocked within the window.
    for _ in range(3):
        assert auth._rate_limit_check("dev_rl") is True
        auth._record_attempt("dev_rl")
    assert auth._rate_limit_check("dev_rl") is False
    # authenticate_device should now refuse this device.
    assert auth.authenticate_device(
        "dev_rl", b"cert", b"resp", b"puf") is None


def test_refresh_and_revoke_token(auth):
    tok = auth.authenticate_device("dev_rt", b"cert", b"resp", b"puf")
    refreshed = auth.refresh_token(tok.token)
    assert refreshed is not None and refreshed.device_id == "dev_rt"
    assert auth.refresh_token("garbage.token.value") is None
    # Revoke and ensure the revoked token no longer validates.
    assert auth.revoke_token(refreshed.token) is True
    assert auth.validate_token(refreshed.token) is None
    assert auth.revoke_token("garbage") is False


def test_continuous_verification_failure(auth):
    assert auth.enforce_continuous_verification("no_session") is False
    auth.authenticate_device("dev_cv", b"cert", b"resp", b"puf")
    # Force the session stale -> re-verification required.
    auth._sessions["dev_cv"].last_verified = time.time() - 10_000
    assert auth.enforce_continuous_verification("dev_cv") is False


def test_auth_event_logging(auth):
    auth.log_auth_event("dev_log", "custom_event", True)
    log = auth.get_audit_log()
    assert log[-1]["device_id"] == "dev_log"
    assert log[-1]["event"] == "custom_event"
    assert log[-1]["success"] is True


def test_legacy_revoke(auth):
    auth.authenticate_device("dev_legacy_rev", b"cert", b"resp", b"puf")
    auth.revoke("dev_legacy_rev")
    assert auth.get_device_session("dev_legacy_rev") is None


def test_expired_session_dropped(auth):
    auth.authenticate_device("dev_sess", b"cert", b"resp", b"puf")
    auth._sessions["dev_sess"].expires_at = time.time() - 1
    assert auth.get_device_session("dev_sess") is None


# --------------------------------------------------------------------------- #
# Task 3.3 — MTLSConfig: context build, validation, device id, pinning
# --------------------------------------------------------------------------- #
def test_mtls_device_config():
    cfg = MTLSConfig()
    desc = cfg.create_device_tls_config("dev_mtls")
    assert desc["min_version"] == "TLSv1.3"
    assert desc["client_cert_required"] is True
    assert ALPN_PROTOCOL in desc["alpn"]
    assert desc["pinned"] is False


def test_mtls_pinning_descriptor():
    cfg = MTLSConfig()
    thumb = cfg.pin_device("crit_dev", b"\x01\x02\x03")
    assert len(thumb) == 64
    desc = cfg.create_device_tls_config("crit_dev")
    assert desc["pinned"] is True and desc["pin"] == thumb


def test_cn_from_peercert_helper():
    cert = {"subject": ((("commonName", "ztiot-device-007"),),)}
    assert MTLSConfig._cn_from_peercert(cert) == "ztiot-device-007"
    assert MTLSConfig._cn_from_peercert(None) == ""
    assert MTLSConfig._cn_from_peercert({"subject": ()}) == ""


def test_mtls_handshake_simulation(throwaway_pki):
    """Real TLS 1.3 mutual handshake over loopback.

    §2.7 P2: this used the **dev PKI** without labelling itself a dev-PKI test,
    so under ``ZT_PKI_STRICT=1`` the context factory correctly refused the
    self-signed ZTIOT root and the test failed. That single failure is why five
    documents recorded the flag as "regresses the suite" and "inadmissible on
    invariant 9".

    The flag was right and the test was under-specified. It now runs against an
    ephemeral, genuinely non-development CA (``tests/pki_factory.py``), so the
    handshake is proven **whether or not strict mode is on** — more coverage
    than before, not less. Every assertion below is unchanged; the leaf CNs are
    minted to match the dev PKI's so they carry over verbatim.

    The dev-PKI path is still covered, deliberately, by
    ``tests/security/test_tls_verification.py`` (which clears the flag in an
    autouse fixture and says so).
    """
    cfg = MTLSConfig()
    ca_chain = throwaway_pki["ca"]
    # P4.8: crl_path EXPLICITLY OFF, and this is F14b's blast radius rather
    # than a detail. ZT_PKI_CRL is a GLOBAL that names ONE CRL, and an omitted
    # crl_path inherits it. This handshake runs on a THROWAWAY CA, so once the
    # flag was promoted host-wide these contexts armed VERIFY_CRL_CHECK_LEAF
    # with the deployed CRL -- issuer CN=ZTIOT Intermediate CA -- which covers
    # nothing in this PKI, and the handshake died on `unable to get certificate
    # CRL`. That is a CRL mismatch, not a revocation, and a test that accepted
    # it either way would be measuring the host's configuration.
    #
    # Explicit OFF rather than passing throwaway_pki["crl"]: arming revocation
    # here would add a time dependency (the factory's CRL is valid for 24 h) to
    # a test whose subject is the TLS 1.3 mTLS handshake, and revocation has
    # its own dedicated suite in tests/security/test_crl_revocation.py.
    server_ctx = cfg.generate_ssl_context(
        ca_chain, throwaway_pki["gateway_cert"], throwaway_pki["gateway_key"],
        server_side=True, crl_path=None)
    client_ctx = cfg.generate_ssl_context(
        ca_chain, throwaway_pki["device_001_cert"],
        throwaway_pki["device_001_key"], server_side=False, crl_path=None)

    assert server_ctx.minimum_version == ssl.TLSVersion.TLSv1_3
    assert server_ctx.verify_mode == ssl.CERT_REQUIRED

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    host, port = listener.getsockname()

    server_holder = {}

    def serve():
        raw, _ = listener.accept()
        try:
            tls = server_ctx.wrap_socket(raw, server_side=True)
            server_holder["device_id"] = cfg.get_device_id_from_cert(tls)
            server_holder["valid"] = cfg.validate_client_certificate(tls)
            server_holder["alpn"] = tls.selected_alpn_protocol()
            tls.recv(16)          # complete TLS 1.3 post-handshake client auth
            tls.sendall(b"ack")
            tls.close()
        except Exception as exc:  # noqa: BLE001
            server_holder["error"] = repr(exc)
        finally:
            raw.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()

    raw = socket.create_connection((host, port), timeout=5)
    tls = client_ctx.wrap_socket(raw, server_hostname="gateway.ztiot.local")
    assert tls.version() == "TLSv1.3"
    tls.sendall(b"hello")
    assert tls.recv(16) == b"ack"
    tls.close()
    t.join(timeout=5)
    listener.close()

    assert server_holder.get("error") is None, server_holder.get("error")
    assert server_holder["valid"] is True
    assert server_holder["device_id"] == "ztiot-device-001"
    assert server_holder["alpn"] == ALPN_PROTOCOL


# --------------------------------------------------------------------------- #
# policy_engine + micro_seg (Phase 4 API — kept covered for the whole package)
# --------------------------------------------------------------------------- #
def test_policy_allow(policy_engine):
    d = policy_engine.evaluate("sensor_001", "publish:sensors/room1/temperature",
                               {"trust_level": "hardware"})
    assert d["allow"] is True


def test_policy_deny_command(policy_engine):
    d = policy_engine.evaluate("sensor_001", "publish:commands/reboot",
                               {"trust_level": "hardware"})
    assert d["allow"] is False


def test_policy_deny_unknown(policy_engine):
    d = policy_engine.evaluate("unknown_dev", "admin:system",
                               {"trust_level": "unknown"})
    assert d["allow"] is False


def test_policy_crud_and_audit():
    from core.zerotrust.policy_engine import PolicyEngine, Policy
    eng = PolicyEngine(policy_file=None)
    assert eng.add_policy(Policy(id="P1", name="p", device_type="sensor",
                                 trust_level=["hardware"],
                                 allowed_actions=["publish:telemetry/#"])) is True
    eng.register_device("sensor_42", "sensor")
    d = eng.evaluate("sensor_42", "publish:telemetry/x", {"trust_level": "hardware"})
    assert d["allow"] is True
    assert eng.get_audit_log()
    assert eng.remove_policy("P1") is True


def test_micro_seg_lifecycle():
    from core.zerotrust.micro_seg import MicroSegmentation, QUARANTINE_SEGMENT
    seg = MicroSegmentation()
    seg.create_segment("seg_unit", "10.77.0.0/24", [])
    assert seg.assign_device("dev_001", "seg_unit") is True
    assert seg.get_device_segment("dev_001").id == "seg_unit"
    assert seg.apply_segmentation_rules("dev_001") is True
    assert any("iptables" in r for r in seg.get_device_rules("dev_001"))
    seg.isolate_device("dev_001", "unit test")
    assert seg.get_device_segment("dev_001").id == QUARANTINE_SEGMENT


def test_micro_seg_isolate_and_restore():
    from core.zerotrust.micro_seg import MicroSegmentation, QUARANTINE_SEGMENT
    seg = MicroSegmentation()
    seg.assign_device("dev_iso", "segment_sensor")
    seg.isolate("dev_iso")  # legacy alias
    assert seg.get_device_segment("dev_iso").id == QUARANTINE_SEGMENT
    assert seg.restore_device("dev_iso") is True
    assert seg.get_device_segment("dev_iso").id == "segment_sensor"

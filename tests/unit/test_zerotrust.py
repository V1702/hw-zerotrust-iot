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
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from jose import jwt

from core.zerotrust.auth_engine import AuthEngine, TOKEN_TTL_SECONDS
from core.zerotrust.identity_manager import IdentityManager
from core.zerotrust.mtls_config import MTLSConfig, ALPN_PROTOCOL

CERTS = Path(__file__).resolve().parents[2] / "certs"


# --------------------------------------------------------------------------- #
# Fixtures (R2: a real stack -- lab PKI, HSM-backed CA, PUF enrolment, SCHR)
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def mrig(tmp_path_factory):
    from tests.r2_support import Rig
    return Rig(tmp_path_factory.mktemp("zt_unit_rig"))


@pytest.fixture(scope="module")
def idm(mrig) -> IdentityManager:
    return mrig.identity


def _issue(mrig, device_id: str, days: int = 365):
    """Enrol a fresh emulated device and certify it through the real proof path."""
    rd = mrig.provision(device_id, issue_cert=False)
    nonce = mrig.registry.challenge(device_id, "enrol")
    cert = mrig.identity.issue_device_certificate(
        device_id, rd.device.public_key_pem(), rd.device.enrolment_proof(nonce), days)
    rd.cert_pem, rd.serial = cert.cert_pem, cert.serial
    return rd, cert


# --------------------------------------------------------------------------- #
# Task 3.1 — IdentityManager: certificate issuance + verification
# --------------------------------------------------------------------------- #
def test_identity_manager_does_not_create_a_ca():
    """R2 item 0: no signer / ledger / registry -> it refuses to exist."""
    with pytest.raises(TypeError):
        IdentityManager(None, None, None)
    assert not hasattr(IdentityManager, "create_root_ca")
    # RESTORED/ADAPTED (R2 audit) from test_create_root_ca / test_legacy_issue_and_verify:
    # the CA is IMPORTED, not created, and no method hands a device a private key
    assert not hasattr(IdentityManager, "issue_device_cert")


def test_the_ca_is_the_imported_intermediate(mrig):
    """Adapted from test_identity_manager_from_existing_ca / test_create_root_ca: the
    manager's CA certificate IS the intermediate on disk -- PEM, CA flag, positive serial."""
    pem = mrig.identity.get_ca_cert_pem()
    cert = x509.load_pem_x509_certificate(pem)
    on_disk = x509.load_pem_x509_certificate(mrig.paths["intermediate"].read_bytes())
    assert cert.fingerprint(hashes.SHA256()) == on_disk.fingerprint(hashes.SHA256())
    assert b"CERTIFICATE" in pem and cert.serial_number > 0
    assert cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is True


def test_issue_and_verify_certificate(mrig):
    rd, cert = _issue(mrig, "dev_issue_001")
    assert b"CERTIFICATE" in cert.to_pem()
    assert len(cert.thumbprint) == 64
    result = mrig.identity.verify_certificate(cert.to_pem())
    assert result.is_valid
    assert result.device_id == "dev_issue_001"
    assert bool(result) is True
    assert "dev_issue_001" in str(result)


def test_issued_certificate_chains_to_the_one_hierarchy(mrig):
    """Signed by the INTERMEDIATE (through the HSM), which the root signed."""
    rd, cert = _issue(mrig, "dev_hier_001")
    leaf = x509.load_pem_x509_certificate(cert.to_pem())
    inter = x509.load_pem_x509_certificate(mrig.identity.get_ca_cert_pem())
    root = x509.load_pem_x509_certificate(mrig.paths["root"].read_bytes())
    leaf.verify_directly_issued_by(inter)
    inter.verify_directly_issued_by(root)
    assert leaf.issuer == inter.subject and inter.issuer == root.subject


def test_verify_rejects_garbage(idm):
    result = idm.verify_certificate(b"not a certificate")
    assert not result.is_valid
    assert "parse_error" in result.reason


def test_verify_rejects_foreign_cert(mrig, tmp_path):
    """A cert signed by a different hierarchy must fail signature verification."""
    from tests.r2_support import Rig
    other = Rig(tmp_path)
    foreign, fcert = _issue(other, "foreign")
    result = mrig.identity.verify_certificate(fcert.to_pem())
    assert not result.is_valid
    assert "bad_signature" in result.reason


def test_revocation_flow(mrig):
    rd, cert = _issue(mrig, "dev_revoke")
    assert mrig.identity.check_revocation_status(cert.to_pem()) is False
    assert mrig.identity.verify_certificate(cert.to_pem()).is_valid
    assert mrig.identity.revoke_certificate("dev_revoke", "keyCompromise") is True
    assert mrig.identity.check_revocation_status(cert.to_pem()) is True
    assert mrig.identity.verify_certificate(cert.to_pem()).reason == "revoked"
    # revoking an unknown device returns False
    assert mrig.identity.revoke_certificate("nope", "x") is False


def test_certificate_chain(mrig):
    _issue(mrig, "dev_chain")
    chain = mrig.identity.get_certificate_chain("dev_chain")
    assert len(chain) == 2
    assert chain[0].device_id == "dev_chain"
    assert chain[-1].is_ca is True


def test_renew_certificate(mrig):
    rd, first = _issue(mrig, "dev_renew", 30)
    renewed = mrig.identity.renew_certificate("dev_renew")
    assert renewed.device_id == "dev_renew"
    assert renewed.serial != first.serial
    with pytest.raises(KeyError):
        mrig.identity.renew_certificate("unknown_device")


def test_create_device_csr(idm):
    csr = idm.create_device_csr("dev_csr", b"puf-raw-fingerprint")
    assert b"CERTIFICATE REQUEST" in csr.csr_pem
    assert b"PRIVATE KEY" in csr.key_pem
    assert len(csr.puf_fingerprint) == 64
    # R2: the CSR carries the COMMITMENT, never a hash of the bare fingerprint
    import hashlib
    assert csr.puf_fingerprint == hashlib.sha256(b"puf-raw-fingerprint" + b"dev_csr").hexdigest()
    # CSR self-signature must validate
    parsed = x509.load_pem_x509_csr(csr.csr_pem)
    assert parsed.is_signature_valid


def test_ocsp_and_crl(mrig):
    rd, cert = _issue(mrig, "dev_ocsp")
    assert mrig.identity.ocsp_response(cert.to_pem())["certStatus"] == "good"
    mrig.identity.revoke_certificate("dev_ocsp", "superseded")
    assert mrig.identity.ocsp_response(cert.to_pem())["certStatus"] == "revoked"
    crl_pem = mrig.identity.generate_crl()
    crl = x509.load_pem_x509_crl(crl_pem)
    assert crl.get_revoked_certificate_by_serial_number(cert.serial) is not None
    # signed by the intermediate, through the HSM
    inter = x509.load_pem_x509_certificate(mrig.identity.get_ca_cert_pem())
    assert crl.is_signature_valid(inter.public_key())
    assert crl.issuer == inter.subject


def test_certificate_pinning(mrig):
    _, cert = _issue(mrig, "dev_pin")
    _, other = _issue(mrig, "dev_pin2")
    idm = mrig.identity
    thumb = idm.pin_certificate("dev_pin", cert.to_pem())
    assert len(thumb) == 64
    assert idm.verify_pin("dev_pin", cert.to_pem()) is True
    assert idm.verify_pin("dev_pin", other.to_pem()) is False
    # unpinned device is not enforced
    assert idm.verify_pin("never_pinned", cert.to_pem()) is True
    assert idm.verify_pin("dev_pin", b"garbage") is False


def test_audit_trail(mrig):
    _issue(mrig, "dev_audit")
    log = mrig.identity.get_audit_log()
    assert any(e["event"] == "cert_issued" and e["device_id"] == "dev_audit"
               for e in log)


def test_verify_device_cert_der(mrig):
    rd, cert = _issue(mrig, "dev_der")
    der = x509.load_pem_x509_certificate(cert.to_pem()).public_bytes(
        serialization.Encoding.DER)
    assert mrig.identity.verify_device_cert(der) == "dev_der"
    assert mrig.identity.verify_device_cert(b"garbage") is None


# --------------------------------------------------------------------------- #
# Task 3.2 — AuthEngine: JWT generation/validation, expiry, rate limit, audit
# --------------------------------------------------------------------------- #
@pytest.fixture()
def auth() -> AuthEngine:
    """A bare engine: enough for token mechanics (no verifier wired)."""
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


def test_authenticate_device_hardware(mrig):
    rd = mrig.provision("dev_auth")
    assert mrig.submit(rd).accepted                       # a valid fresh SCHR ...
    tok = mrig.login(rd)                                  # ... plus a valid PUF proof
    assert tok is not None
    assert tok.trust_level == "hardware"
    assert tok.expires_in == TOKEN_TTL_SECONDS
    sess = mrig.auth.get_device_session("dev_auth")
    assert sess is not None and sess.trust_level == "hardware"
    assert mrig.auth.enforce_continuous_verification("dev_auth") is True
    claims = mrig.auth.validate_token(tok.token)
    assert claims["schr_counter"] >= 1 and len(claims["config_digest"]) == 64


def test_authenticate_without_a_fresh_schr_is_software_only(mrig):
    rd = mrig.provision("dev_auth_sw")
    tok = mrig.login(rd)
    assert tok is not None and tok.trust_level == "software"


def test_authenticate_rejects_invalid_cert(mrig):
    nonce = mrig.auth.issue_challenge("dev_auth")
    tok = mrig.auth.authenticate_device(
        "dev_auth", b"-----BEGIN CERTIFICATE-----\nbad\n", nonce, b"\x00" * 16)
    assert tok is None
    assert mrig.auth.get_audit_log(1)[-1]["event"] == "cert_invalid"   # R2 audit: the REASON


def test_authenticate_puf_challenge_response(mrig):
    """Wrong / empty / nonce-only responses fail; the real proof succeeds, once."""
    import hashlib
    rd = mrig.provision("dev_chal")
    nonce = mrig.auth.issue_challenge("dev_chal")
    assert mrig.auth.authenticate_device(
        "dev_chal", rd.cert_pem, nonce, b"wrong" * 3 + b"!") is None
    assert mrig.auth.authenticate_device("dev_chal", rd.cert_pem, nonce, b"") is None
    # the pre-R2 forgery: SHA-256(nonce) -- anyone holding the nonce can compute it
    assert mrig.auth.authenticate_device(
        "dev_chal", rd.cert_pem, nonce, hashlib.sha256(nonce).digest()[:16]) is None
    good = rd.device.puf_proof(rd.cert_pem, nonce)
    mrig.auth._reset_attempts("dev_chal")       # 3 failures in 5 min would lock it out
    assert mrig.auth.authenticate_device("dev_chal", rd.cert_pem, nonce, good) is not None
    # replay of the very same proof: the nonce is spent
    assert mrig.auth.authenticate_device("dev_chal", rd.cert_pem, nonce, good) is None


def test_rate_limiting(auth):
    # 3 attempts allowed, 4th blocked within the window.
    for _ in range(3):
        assert auth._rate_limit_check("dev_rl") is True
        auth._record_attempt("dev_rl")
    assert auth._rate_limit_check("dev_rl") is False
    # authenticate_device should now refuse this device.
    assert auth.authenticate_device("dev_rl", b"cert", b"\x00" * 16, b"\x00" * 16) is None


def test_refresh_and_revoke_token(mrig):
    rd = mrig.provision("dev_rt")
    tok = mrig.logged_in_hardware(rd)
    # a refresh needs an SCHR NEWER than the token
    assert mrig.auth.refresh_token(tok.token) is None
    assert mrig.submit(rd).accepted
    refreshed = mrig.auth.refresh_token(tok.token)
    assert refreshed is not None and refreshed.device_id == "dev_rt"
    assert mrig.auth.refresh_token("garbage.token.value") is None
    # Revoke and ensure the revoked token no longer validates.
    assert mrig.auth.revoke_token(refreshed.token) is True
    assert mrig.auth.validate_token(refreshed.token) is None
    assert mrig.auth.revoke_token("garbage") is False


def test_continuous_verification_failure(mrig):
    assert mrig.auth.enforce_continuous_verification("no_session") is False
    rd = mrig.provision("dev_cv")
    mrig.logged_in_hardware(rd)
    # Force the session stale -> re-verification required.
    mrig.auth._sessions["dev_cv"].last_verified = time.time() - 10_000
    assert mrig.auth.enforce_continuous_verification("dev_cv") is False


def test_auth_event_logging(auth):
    auth.log_auth_event("dev_log", "custom_event", True)
    log = auth.get_audit_log()
    assert log[-1]["device_id"] == "dev_log"
    assert log[-1]["event"] == "custom_event"
    assert log[-1]["success"] is True


def test_revoke_device_drops_the_session(mrig):
    rd = mrig.provision("dev_legacy_rev")
    mrig.logged_in_hardware(rd)
    mrig.auth.revoke_device("dev_legacy_rev")
    assert mrig.auth.get_device_session("dev_legacy_rev") is None


def test_expired_session_dropped(mrig):
    rd = mrig.provision("dev_sess")
    mrig.logged_in_hardware(rd)
    mrig.auth._sessions["dev_sess"].expires_at = time.time() - 1
    assert mrig.auth.get_device_session("dev_sess") is None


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

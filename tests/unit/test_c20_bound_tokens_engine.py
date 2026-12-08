"""C-20 step 3: the auth engine binds tokens to the handshake certificate (RFC 8705).

Every refusal is paired with an accepts-good case. Every guard has its OWN mutation
switch (a monkeypatch of that one rule), and the mutation test shows the refused input
getting through when only that rule is off -- so each refusal test can fail.

Evidence tier: SW-MEASURED (unit tests on the real engine, real CA, real HSM sim token).
Nothing here is a deployment claim; deployment is L-17.
"""
from __future__ import annotations

import ssl

import pytest
from jose import jwt

from core.zerotrust import cert_binding as cb
from core.zerotrust.auth_engine import AuthEngine
from tests.r2_support import Rig


def der_of(pem: bytes) -> bytes:
    return ssl.PEM_cert_to_DER_cert(pem.decode())


@pytest.fixture(scope="module")
def rig(tmp_path_factory):
    return Rig(tmp_path_factory.mktemp("c20_engine"))


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(cb.FLAG, "1")


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(cb.FLAG, raising=False)


def login(rig, rd, peer=cb.UNCHECKED):
    nonce = rig.auth.issue_challenge(rd.device_id)
    return rig.auth.authenticate_device(
        rd.device_id, rd.cert_pem, nonce, rd.device.puf_proof(rd.cert_pem, nonce),
        peer_cert_der=peer)


def claims_of(rig, tok):
    return jwt.get_unverified_claims(tok.token)


def new_device(rig, name):
    rd = rig.provision(f"c20-{name}")
    return rd, der_of(rd.cert_pem)


# =========================== login: bind, and refuse without the cert ==================
def test_login_with_the_matching_handshake_cert_issues_a_bound_token(rig, flag_on):
    rd, der = new_device(rig, "login-ok")
    tok = login(rig, rd, der)
    assert tok is not None
    claims = claims_of(rig, tok)
    assert claims["cnf"] == {"x5t#S256": cb.x5t_s256(der)}
    # one digest, two encodings: the legacy hex claim is the same SHA-256
    assert claims["cert_thumbprint"] == cb.thumbprint_hex(der)


def test_login_without_a_handshake_cert_is_refused_when_the_flag_is_on(rig, flag_on):
    rd, der = new_device(rig, "login-nocert")
    assert login(rig, rd, None) is None
    assert login(rig, rd, cb.UNCHECKED) is None        # "did not look" is not "fine"
    assert login(rig, rd, b"") is None
    assert login(rig, rd, der) is not None             # paired accepts-good


def test_login_over_another_devices_handshake_cert_is_refused(rig, flag_on):
    rd, der = new_device(rig, "login-a")
    other, other_der = new_device(rig, "login-b")
    assert login(rig, rd, other_der) is None           # B's connection, A's cert + proof
    assert login(rig, rd, der) is not None


def test_a_valid_handshake_cert_that_is_not_the_presented_cert_is_refused(rig, flag_on):
    """Same CA, same device id, different certificate: the handshake proves possession of
    ITS key, not of the cert_pem in the body. Thumbprints must be equal."""
    rd, _ = new_device(rig, "login-reissued")
    nonce = rig.registry.challenge(rd.device_id, "enrol")
    proof = rd.device.enrolment_proof(nonce)
    second = rig.identity.issue_device_certificate(
        rd.device_id, rd.device.public_key_pem(), proof, validity_days=30)
    assert second.cert_pem != rd.cert_pem
    assert login(rig, rd, der_of(second.cert_pem)) is None
    assert login(rig, rd, der_of(rd.cert_pem)) is not None


def test_flag_off_login_is_exactly_what_it_was(rig, flag_off):
    rd, der = new_device(rig, "login-off")
    for peer in (cb.UNCHECKED, None, der, b"whatever"):
        tok = login(rig, rd, peer)
        assert tok is not None
        assert "cnf" not in claims_of(rig, tok)


# ============================ validate_token: every point that accepts a bearer ========
@pytest.fixture
def bound(rig, flag_on):
    rd, der = new_device(rig, "bound")
    tok = login(rig, rd, der)
    other, other_der = new_device(rig, "bound-other")
    return rd, der, other_der, tok


def test_a_bound_token_is_accepted_only_on_its_certificate(bound, rig):
    rd, der, other_der, tok = bound
    assert rig.auth.validate_token(tok.token, peer_cert_der=der)["sub"] == rd.device_id
    assert rig.auth.validate_token(tok.token, peer_cert_der=other_der) is None   # copied token
    assert rig.auth.validate_token(tok.token, peer_cert_der=None) is None        # no cert
    assert rig.auth.validate_token(tok.token, peer_cert_der=b"") is None


def test_a_cnf_token_is_enforced_even_with_the_flag_off(bound, rig, monkeypatch):
    rd, der, other_der, tok = bound
    monkeypatch.delenv(cb.FLAG, raising=False)
    assert rig.auth.validate_token(tok.token, peer_cert_der=der) is not None
    assert rig.auth.validate_token(tok.token, peer_cert_der=other_der) is None


def test_unchecked_keeps_the_legacy_behaviour_for_internal_callers(bound, rig):
    rd, der, other_der, tok = bound
    assert rig.auth.validate_token(tok.token) is not None        # default: not checked
    assert rig.auth.validate_token(tok.token, peer_cert_der=cb.UNCHECKED) is not None


def test_an_unbound_token_is_refused_where_checked_when_the_flag_is_on(rig, flag_on):
    legacy = rig.auth._generate_jwt("c20-legacy", {"trust_level": "software"})
    assert rig.auth.validate_token(legacy, peer_cert_der=b"any-cert") is None
    assert rig.auth.validate_token(legacy, peer_cert_der=None) is None


def test_an_unbound_token_is_accepted_when_the_flag_is_off(rig, flag_off):
    legacy = rig.auth._generate_jwt("c20-legacy2", {"trust_level": "software"})
    assert rig.auth.validate_token(legacy, peer_cert_der=None)["sub"] == "c20-legacy2"
    assert rig.auth.validate_token(legacy, peer_cert_der=b"any-cert")["sub"] == "c20-legacy2"


# ================================ refresh ==============================================
def refreshable(rig, name):
    """A bound token whose device has a newer valid SCHR (so refresh is allowed)."""
    rd, der = new_device(rig, name)
    assert rig.submit(rd).accepted
    tok = login(rig, rd, der)
    assert rig.submit(rd).accepted                     # an SCHR NEWER than the token
    return rd, der, tok


def test_refresh_carries_the_binding_forward(rig, flag_on):
    rd, der, tok = refreshable(rig, "refresh-ok")
    new = rig.auth.refresh_token(tok.token, peer_cert_der=der)
    assert new is not None
    assert claims_of(rig, new)["cnf"] == {"x5t#S256": cb.x5t_s256(der)}


def test_refresh_from_another_certificate_is_refused(rig, flag_on):
    rd, der, tok = refreshable(rig, "refresh-steal")
    thief_der = der_of(new_device(rig, "refresh-thief")[0].cert_pem)
    assert rig.auth.refresh_token(tok.token, peer_cert_der=thief_der) is None
    assert rig.auth.refresh_token(tok.token, peer_cert_der=None) is None
    assert rig.auth.refresh_token(tok.token, peer_cert_der=der) is not None


# ============================== relogin pool + revoke ==================================
def test_relogin_claims_need_the_certificate_the_token_is_bound_to(bound, rig):
    rd, der, other_der, tok = bound
    assert rig.auth.relogin_claims(tok.token, peer_cert_der=der)["sub"] == rd.device_id
    assert rig.auth.relogin_claims(tok.token, peer_cert_der=other_der) is None
    assert rig.auth.relogin_claims(tok.token, peer_cert_der=None) is None


def test_relogin_after_certificate_rotation_falls_back_to_the_source_pool(rig, flag_on):
    """DECISION (A-R2-6 / C-20): after a leaf rotation the OLD bound token does not match
    the NEW certificate, so it no longer opens the device's own login pool; the device
    logs in again through the per-source pool. Security over availability: a copied
    expired token must never open the pool. The login itself still works (PUF + cert)."""
    rd, der = new_device(rig, "rotate")
    old = login(rig, rd, der)
    nonce = rig.registry.challenge(rd.device_id, "enrol")
    second = rig.identity.issue_device_certificate(
        rd.device_id, rd.device.public_key_pem(), rd.device.enrolment_proof(nonce),
        validity_days=30)
    new_der = der_of(second.cert_pem)
    assert rig.auth.relogin_claims(old.token, peer_cert_der=new_der) is None   # old token, new cert
    nonce = rig.auth.issue_challenge(rd.device_id, "198.51.100.7")             # the source pool
    again = rig.auth.authenticate_device(
        rd.device_id, second.cert_pem, nonce, rd.device.puf_proof(second.cert_pem, nonce),
        source="198.51.100.7", peer_cert_der=new_der)
    assert again is not None
    assert claims_of(rig, again)["cnf"] == {"x5t#S256": cb.x5t_s256(new_der)}


def test_revoke_needs_the_certificate_the_token_is_bound_to(bound, rig):
    """A thief revoking the device's token is a denial of service."""
    rd, der, other_der, tok = bound
    assert rig.auth.revoke_token(tok.token, peer_cert_der=other_der) is False
    assert rig.auth.revoke_token(tok.token, peer_cert_der=None) is False
    assert rig.auth.validate_token(tok.token, peer_cert_der=der) is not None   # still alive
    assert rig.auth.revoke_token(tok.token, peer_cert_der=der) is True
    assert rig.auth.validate_token(tok.token, peer_cert_der=der) is None


# ======================= mutation controls: ONE rule off at a time =====================
# Each shows the refused input being ACCEPTED when only that rule is disabled.
def test_certless_attempts_do_not_lock_the_device_out(rig, flag_on):
    """A missing handshake cert is not a guess at the PUF proof, so it must not spend the
    device's 3-attempts-per-5-minutes budget (else anyone could lock a device out)."""
    rd, der = new_device(rig, "nolockout")
    for _ in range(6):
        assert login(rig, rd, None) is None
    assert login(rig, rd, der) is not None             # paired accepts-good: not locked out


def test_mutation__certless_attempts_lock_the_device_out_when_the_presence_rule_is_off(
        rig, flag_on, monkeypatch):
    rd, der = new_device(rig, "mut-presence")
    monkeypatch.setattr(AuthEngine, "_login_peer_present", lambda self, peer: True)
    for _ in range(4):
        assert login(rig, rd, None) is None            # still refused (equality rule), but counted
    assert login(rig, rd, der) is None                 # the legitimate device is now rate-limited


def test_mutation__login_over_another_cert_when_the_equality_rule_is_off(rig, flag_on, monkeypatch):
    rd, der = new_device(rig, "mut-equal")
    _, other_der = new_device(rig, "mut-equal-b")
    assert login(rig, rd, other_der) is None
    monkeypatch.setattr(AuthEngine, "_login_peer_is_cert", lambda self, peer, thumb: True)
    assert login(rig, rd, other_der) is not None


def test_mutation__a_stolen_token_when_the_match_rule_is_off(bound, rig, monkeypatch):
    rd, der, other_der, tok = bound
    assert rig.auth.validate_token(tok.token, peer_cert_der=other_der) is None
    monkeypatch.setattr(AuthEngine, "_bound_matches", lambda self, claims, peer: True)
    assert rig.auth.validate_token(tok.token, peer_cert_der=other_der) is not None


def test_mutation__an_unbound_token_when_the_must_be_bound_rule_is_off(rig, flag_on, monkeypatch):
    legacy = rig.auth._generate_jwt("c20-legacy3", {"trust_level": "software"})
    assert rig.auth.validate_token(legacy, peer_cert_der=b"x") is None
    monkeypatch.setattr(AuthEngine, "_unbound_allowed", lambda self, claims: True)
    assert rig.auth.validate_token(legacy, peer_cert_der=b"x") is not None


def test_mutation__refresh_drops_the_binding_when_the_carry_rule_is_off(rig, flag_on, monkeypatch):
    rd, der, tok = refreshable(rig, "mut-carry")
    monkeypatch.setattr(AuthEngine, "_carried_cnf", lambda self, claims: {})
    new = rig.auth.refresh_token(tok.token, peer_cert_der=der)
    assert new is not None and "cnf" not in claims_of(rig, new)    # an unbound token escapes


def test_mutation__relogin_for_a_stolen_token_when_its_rule_is_off(bound, rig, monkeypatch):
    rd, der, other_der, tok = bound
    assert rig.auth.relogin_claims(tok.token, peer_cert_der=other_der) is None
    monkeypatch.setattr(AuthEngine, "_relogin_binding_ok", lambda self, claims, peer: True)
    assert rig.auth.relogin_claims(tok.token, peer_cert_der=other_der) is not None


def test_mutation__a_thief_can_revoke_when_the_revoke_rule_is_off(bound, rig, monkeypatch):
    rd, der, other_der, tok = bound
    monkeypatch.setattr(AuthEngine, "_revoke_binding_ok", lambda self, claims, peer: True)
    assert rig.auth.revoke_token(tok.token, peer_cert_der=other_der) is True

"""Device authentication engine with continuous re-verification (Task 3.2).

Implements zero-trust device authentication:

  * X.509 + PUF proof (R2: AES-CMAC under the device's PUF-derived key, over a
    verifier-issued single-use nonce -- nothing is accepted by default, and the
    response is not a function of the nonce alone) based
    device authentication
  * RS256-signed JWT issuance (15-minute expiry, device fingerprint in claims)
  * token validation / refresh / revocation
  * trust_level "hardware" only with a valid PUF proof AND a valid fresh SCHR
    (R2); the JWT carries schr_counter + config_digest, and a refresh needs an
    SCHR newer than the token
  * continuous verification (sessions must re-attest periodically)
  * rate limiting (max 3 attempts / 5 min) and full auth-event audit logging

JWTs are signed with an RSA private key held by the gateway and verified with
the matching public key.  The :mod:`python-jose` library (already a project
dependency) provides the JOSE/JWT primitives.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from jose import jwt
from jose.exceptions import JWTError
from loguru import logger

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from core.hsm.hsm_interface import HSMError
from core.zerotrust import cert_binding
from core.zerotrust.cert_binding import UNCHECKED
from core.zerotrust.nonce_store import scoped
from core.zerotrust.puf_registry import NotEnrolled

ISSUER = "ztiot-gateway"
AUDIENCE = "ztiot-devices"
TOKEN_TTL_SECONDS = 900           # 15 minutes
RATE_LIMIT_MAX = 3                # attempts ...
RATE_LIMIT_WINDOW = 300           # ... per 5 minutes
#: how long after its exp a GENUINE bearer still identifies its device for the
#: re-login path only (``relogin_claims``): /auth/challenge and /auth/device
RELOGIN_GRACE_S = 24 * 3600
CONTINUOUS_REVERIFY_SECONDS = 300  # re-attest every 5 minutes


@dataclass
class AuthToken:
    """A freshly issued authentication token."""

    token: str
    jti: str
    device_id: str
    trust_level: str
    expires_in: int = TOKEN_TTL_SECONDS
    issued_at: float = field(default_factory=time.time)


@dataclass
class Session:
    """Server-side view of an authenticated device."""

    device_id: str
    jti: str
    trust_level: str
    created_at: float = field(default_factory=time.time)
    last_verified: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + TOKEN_TTL_SECONDS)

    @property
    def expired(self) -> bool:
        return time.time() >= self.expires_at


class AuthEngine:
    """Continuous-verification device authentication + JWT issuance."""

    MAX_ATTEMPTS = RATE_LIMIT_MAX

    def __init__(self, puf_registry=None, policy_engine=None,
                 identity_manager=None, signing_key_pem: bytes | None = None,
                 trust_states=None, schr_service=None):
        #: R1: the per-device TrustStateMachine. When set, a device it knows
        #: gets a credential lifetime from its trust state (capped at
        #: validation, so it also shortens tokens issued earlier) and no token
        #: at all in QUARANTINED / QUARANTINED_PENDING / REVOKED.
        self._trust = trust_states
        #: R2: the verifier's PUF enrolment + proof checker, and the SCHR
        #: service. Without a registry NO device can authenticate (there is
        #: nothing to verify a proof against); without an SCHR service no token
        #: can be "hardware" and none can be refreshed.
        self._puf = puf_registry
        self._schr = schr_service
        self._policy = policy_engine
        self._identity = identity_manager

        # RSA keypair used to sign/verify RS256 JWTs.
        if signing_key_pem:
            self._priv = serialization.load_pem_private_key(signing_key_pem, None)
        else:
            self._priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self._priv_pem = self._priv.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption())
        self._pub_pem = self._priv.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo)

        self._sessions: dict[str, Session] = {}        # device_id -> Session
        self._revoked_jti: set[str] = set()
        self._device_jtis: dict[str, set[str]] = {}    # device_id -> issued jtis
        self._attempts: dict[tuple[str, str], list[float]] = {}   # (device_id, source) -> attempt timestamps
        self._audit: list[dict] = []

    # --------------------------- public API -------------------------------- #
    def authenticate_device(self, device_id: str, cert_pem: bytes,
                            puf_nonce: bytes, puf_response: bytes,
                            source: str = "",
                            peer_cert_der: bytes | None = UNCHECKED) -> AuthToken | None:
        """Authenticate a device: certificate + PUF proof over a nonce THIS
        engine issued to it (``issue_challenge``).

        Returns None -- and says why only in the audit log -- when the
        certificate is invalid, was issued to another device, or carries a PUF
        commitment other than the enrolled one; when the PUF proof is wrong,
        empty, replayed, or for an unknown device; when the HSM is unavailable
        (fail closed); or when the device is rate-limited or denied by its
        trust state. ``trust_level`` is "hardware" iff a valid fresh SCHR also
        exists, else "software".

        ``peer_cert_der`` is the certificate the TLS handshake of THIS connection
        presented (``None`` = none; ``UNCHECKED`` = the caller did not look). With
        ``ZT_CERT_BOUND_TOKENS`` set it is required, must be the certificate in
        ``cert_pem``, and the token is bound to it (RFC 8705 ``cnf``, C-20). With the
        flag unset it is ignored and the token is as before."""
        if not self._rate_limit_check(device_id, source):
            self.log_auth_event(device_id, "rate_limited", False)
            logger.error(f"Auth rate-limited: device={device_id}")
            return None

        bind = cert_binding.bound_tokens_enabled()
        # a missing handshake cert is not a guess at the PUF proof: it is refused
        # before the attempt counter, so certificate-less traffic cannot lock a device out
        if bind and not self._login_peer_present(peer_cert_der):
            self.log_auth_event(device_id, "peer_cert_missing", False)
            return None

        self._record_attempt(device_id, source)

        if self._trust is not None and self._trust_denies(device_id):
            self.log_auth_event(device_id, "trust_state_denied", False)
            logger.error(f"Auth refused: device={device_id} trust state "
                         f"{self._trust.state(device_id).value}")
            return None

        # 1. certificate: CA chain, validity, revocation, PUF binding, and it
        #    must be THIS device's certificate
        if self._identity is None or self._puf is None:
            self.log_auth_event(device_id, "no_verifier_configured", False)
            return None
        result = self._identity.verify_certificate(cert_pem)
        if not result.is_valid or result.device_id != device_id:
            self.log_auth_event(device_id, "cert_invalid", False)
            return None
        cert_thumb = bytes.fromhex(result.thumbprint)
        # 1b. the connection's handshake certificate IS this certificate (a completed
        #     handshake alone proves nothing about revocation: the listener has no CRL)
        if bind and not self._login_peer_is_cert(peer_cert_der, result.thumbprint):
            self.log_auth_event(device_id, "peer_cert_mismatch", False)
            return None

        # 2. PUF proof over the nonce we issued to this device
        try:
            puf_ok = self._puf.verify_puf_proof(device_id, cert_thumb, puf_nonce,
                                                puf_response, scope=source)
        except HSMError as exc:
            self.log_auth_event(device_id, "hsm_unavailable", False)
            logger.error(f"Auth refused (fail closed): HSM unavailable: {exc}")
            return None
        if not puf_ok:
            self.log_auth_event(device_id, "puf_proof_failed", False)
            return None

        # 3. hardware trust needs a valid FRESH SCHR as well
        schr = self._schr.fresh(device_id) if self._schr is not None else None
        trust_level = "hardware" if schr is not None else "software"
        token = self._generate_jwt(device_id, {
            "trust_level": trust_level,
            "device_fingerprint": self._puf.commitment(device_id).hex(),
            "cert_thumbprint": result.thumbprint,
            "schr_counter": schr.counter if schr else -1,
            "config_digest": schr.config_digest if schr else "",
            **({cert_binding.CNF: cert_binding.cnf_claim(peer_cert_der)} if bind else {}),
        })
        claims = self.validate_token(token)
        jti = claims["jti"] if claims else uuid.uuid4().hex
        self._sessions[device_id] = Session(device_id=device_id, jti=jti,
                                             trust_level=trust_level)
        self._reset_attempts(device_id, source)
        self.log_auth_event(device_id, "authenticated", True)
        logger.info(f"Auth success: device={device_id} trust={trust_level}")
        return AuthToken(token=token, jti=jti, device_id=device_id,
                         trust_level=trust_level)

    # ---- certificate binding (C-20): one rule per method, so each can be switched off alone
    @staticmethod
    def _login_peer_present(peer) -> bool:
        return isinstance(peer, (bytes, bytearray)) and len(peer) > 0

    @staticmethod
    def _login_peer_is_cert(peer, thumbprint_hex: str) -> bool:
        return isinstance(peer, (bytes, bytearray)) and \
            cert_binding.thumbprint_hex(bytes(peer)) == thumbprint_hex

    @staticmethod
    def _bound_matches(claims: dict, peer) -> bool:
        return cert_binding.matches(claims, peer)

    @staticmethod
    def _unbound_allowed(claims: dict) -> bool:
        return not cert_binding.bound_tokens_enabled()

    @staticmethod
    def _carried_cnf(claims: dict) -> dict:
        return {cert_binding.CNF: claims[cert_binding.CNF]} if claims.get(cert_binding.CNF) else {}

    def _binding_ok(self, claims: dict, peer) -> bool:
        """A token that carries ``cnf`` is accepted only on its certificate, whatever the
        flag says; one that does not is accepted only while the flag is unset.
        ``UNCHECKED`` = the caller did not look at the connection (internal use)."""
        if peer is UNCHECKED:
            return True
        if claims.get(cert_binding.CNF) is not None:
            return self._bound_matches(claims, peer)
        return self._unbound_allowed(claims)

    # the re-login and revoke paths each get their own switch (mutation controls)
    def _relogin_binding_ok(self, claims: dict, peer) -> bool:
        return self._binding_ok(claims, peer)

    def _revoke_binding_ok(self, claims: dict, peer) -> bool:
        return self._binding_ok(claims, peer)

    def validate_token(self, token: str, *, peer_cert_der=UNCHECKED):
        """Validate a JWT. Returns its claims dict or ``None`` if invalid.

        ``peer_cert_der`` (C-20): the handshake certificate of the connection the token
        arrived on, ``None`` if it presented none. Pass it at every point that accepts a
        bearer from the network; the default ``UNCHECKED`` is for internal callers only."""
        try:
            claims = jwt.decode(
                token, self._pub_pem, algorithms=["RS256"],
                audience=AUDIENCE, issuer=ISSUER)
        except JWTError as exc:
            logger.debug(f"Token validation failed: {exc}")
            return None
        if claims.get("jti") in self._revoked_jti:
            logger.debug("Token rejected: jti revoked")
            return None
        sub = claims.get("sub", "")
        if self._trust is not None and self._trust.known(sub):
            if self._trust_denies(sub):
                logger.debug(f"Token rejected: {sub} trust state denies all")
                return None
            if time.time() - float(claims.get("iat", 0)) > self._trust.credential_lifetime_s(sub):
                logger.debug(f"Token rejected: older than the {sub} trust-state lifetime")
                return None
        if not self._binding_ok(claims, peer_cert_der):
            logger.debug(f"Token rejected: not bound to this connection's certificate ({sub})")
            return None
        return claims

    def relogin_claims(self, token: str, *, peer_cert_der=UNCHECKED):
        """Claims of a GENUINE bearer -- valid or expired up to ``RELOGIN_GRACE_S`` --
        for the RE-LOGIN path only (A-R2-6). It proves the caller is the device the
        token was issued to (or holds that device's token), so the device's own login
        nonce pool and attempt counter are reachable through it and through nothing
        else: an attacker on the device's source address cannot spend them. It is
        never a bearer: :meth:`validate_token` still refuses an expired token for
        every other route. ``None`` if the signature, audience or issuer is wrong, the
        jti is blacklisted, the token is too old, or the device's trust state denies
        all (a REVOKED device has no way back through this)."""
        if not token:
            return None
        try:
            claims = jwt.decode(token, self._pub_pem, algorithms=["RS256"],
                                audience=AUDIENCE, issuer=ISSUER,
                                options={"verify_exp": False})
        except JWTError:
            return None
        if claims.get("jti") in self._revoked_jti or not claims.get("sub"):
            return None
        if time.time() - float(claims.get("exp", 0)) > RELOGIN_GRACE_S:
            return None
        if self._trust is not None and self._trust_denies(claims["sub"]):
            return None
        # a token bound to another certificate opens nothing here: after a leaf rotation
        # the old token falls back to the per-source pool (decision recorded under C-20)
        if not self._relogin_binding_ok(claims, peer_cert_der):
            return None
        return claims

    def _trust_denies(self, device_id: str) -> bool:
        from core.zerotrust.trust_state import DENY_ALL
        return self._trust.known(device_id) and self._trust.state(device_id) in DENY_ALL

    def revoke_device(self, device_id: str) -> list[str]:
        """Blacklist EVERY outstanding jti issued to ``device_id``; drop its
        session. Returns the jtis blacklisted. (R1: the legacy ``revoke`` only
        knew the session's latest jti, so an earlier still-valid token
        survived a revoke.)"""
        jtis = sorted(self._device_jtis.get(device_id, set()) - self._revoked_jti)
        self._revoked_jti.update(jtis)
        self._sessions.pop(device_id, None)
        self.log_auth_event(device_id, "device_revoked", True)
        logger.warning(f"Device credentials revoked: {device_id} ({len(jtis)} jti)")
        return jtis

    def is_jti_revoked(self, jti: str) -> bool:
        return jti in self._revoked_jti

    def device_jtis(self, device_id: str) -> set[str]:
        return set(self._device_jtis.get(device_id, set()))

    def refresh_token(self, token: str, *, peer_cert_der=UNCHECKED) -> AuthToken | None:
        """Issue a new token from a currently valid one -- ONLY if a valid fresh
        SCHR NEWER than the token exists (R2). A device that has stopped
        reporting cannot keep a credential alive by refreshing it."""
        claims = self.validate_token(token, peer_cert_der=peer_cert_der)
        if not claims:
            return None
        device_id = claims["sub"]
        if self._schr is None or not self._schr.newer_than(
                device_id, int(claims.get("schr_counter", -1))):
            self.log_auth_event(device_id, "refresh_refused_no_newer_schr", False)
            return None
        schr = self._schr.fresh(device_id)
        new_token = self._generate_jwt(device_id, {
            "trust_level": "hardware",
            "device_fingerprint": claims.get("device_fingerprint", ""),
            "cert_thumbprint": claims.get("cert_thumbprint", ""),
            "schr_counter": schr.counter,
            "config_digest": schr.config_digest,
            **self._carried_cnf(claims),
        })
        new_claims = self.validate_token(new_token)
        jti = new_claims["jti"] if new_claims else uuid.uuid4().hex
        sess = self._sessions.get(device_id)
        if sess:
            sess.jti = jti
            sess.trust_level = "hardware"
            sess.last_verified = time.time()
            sess.expires_at = time.time() + TOKEN_TTL_SECONDS
        self.log_auth_event(device_id, "token_refreshed", True)
        return AuthToken(token=new_token, jti=jti, device_id=device_id,
                         trust_level="hardware")

    def revoke_token(self, token: str, *, peer_cert_der=UNCHECKED) -> bool:
        """Revoke a token by blacklisting its jti. A token bound to a certificate can be
        revoked only over that certificate (a thief revoking it would be a denial of
        service)."""
        try:
            claims = jwt.decode(
                token, self._pub_pem, algorithms=["RS256"],
                audience=AUDIENCE, issuer=ISSUER,
                options={"verify_exp": False})
        except JWTError:
            return False
        jti = claims.get("jti")
        if not jti:
            return False
        if not self._revoke_binding_ok(claims, peer_cert_der):
            return False
        self._revoked_jti.add(jti)
        device_id = claims.get("sub", "?")
        self._sessions.pop(device_id, None)
        self.log_auth_event(device_id, "token_revoked", True)
        logger.warning(f"Token revoked: device={device_id} jti={jti}")
        return True

    def get_device_session(self, device_id: str) -> Session | None:
        sess = self._sessions.get(device_id)
        if sess and sess.expired:
            self._sessions.pop(device_id, None)
            return None
        return sess

    def enforce_continuous_verification(self, device_id: str) -> bool:
        """Return ``True`` if the device's session is still trustworthy.

        A session that has not re-attested within ``CONTINUOUS_REVERIFY_SECONDS``
        (or that has expired / been revoked) fails verification and is dropped.
        """
        sess = self._sessions.get(device_id)
        if not sess:
            return False
        if sess.expired or sess.jti in self._revoked_jti:
            self._sessions.pop(device_id, None)
            self.log_auth_event(device_id, "continuous_verify_failed", False)
            return False
        if time.time() - sess.last_verified > CONTINUOUS_REVERIFY_SECONDS:
            self.log_auth_event(device_id, "reverify_required", False)
            return False
        return True

    # --------------------------- internals --------------------------------- #
    def _generate_jwt(self, device_id: str, claims: dict) -> str:
        """Build and RS256-sign a JWT for ``device_id`` (15-min expiry)."""
        now = int(time.time())
        ttl = TOKEN_TTL_SECONDS
        if self._trust is not None and self._trust.known(device_id):
            ttl = min(ttl, self._trust.credential_lifetime_s(device_id))
        payload = {
            "sub": device_id,
            "iss": ISSUER,
            "aud": AUDIENCE,
            "iat": now,
            "exp": now + ttl,
            "jti": uuid.uuid4().hex,
            "device_fingerprint": claims.get("device_fingerprint", ""),
            "cert_thumbprint": claims.get("cert_thumbprint", ""),
            "trust_level": claims.get("trust_level", "unknown"),
        }
        # allow callers to attach extra non-reserved claims
        for k, v in claims.items():
            payload.setdefault(k, v)
        self._device_jtis.setdefault(device_id, set()).add(payload["jti"])
        return jwt.encode(payload, self._priv_pem, algorithm="RS256")

    def _rate_limit_check(self, device_id: str, source: str = "") -> bool:
        """Return ``True`` if (device, source) is under the attempt limit. The limit
        is per SOURCE too: counted per device alone, three bad attempts from anyone
        would lock the real device out of logging in for five minutes."""
        now = time.time()
        key = (device_id, source)
        window = [t for t in self._attempts.get(key, [])
                  if now - t < RATE_LIMIT_WINDOW]
        self._attempts[key] = window
        return len(window) < RATE_LIMIT_MAX

    def log_auth_event(self, device_id: str, event: str, success: bool) -> None:
        entry = {"ts": time.time(), "device_id": device_id,
                 "event": event, "success": success}
        self._audit.append(entry)
        level = "info" if success else "warning"
        getattr(logger, level)(f"AUTH {event}: device={device_id} success={success}")

    # ----------------------------- helpers --------------------------------- #
    def issue_challenge(self, device_id: str, source: str = "") -> bytes:
        """A fresh 128-bit single-use challenge from the HSM RNG for an ENROLLED
        device. Raises :class:`NotEnrolled` for an unknown one (the HTTP route
        answers that with a decoy so enrolment is not enumerable)."""
        if self._puf is None:
            raise NotEnrolled(device_id)
        return self._puf.challenge(device_id, scoped("auth", source))

    def get_audit_log(self, limit: int = 100) -> list[dict]:
        return self._audit[-limit:]

    @property
    def public_key_pem(self) -> bytes:
        return self._pub_pem

    def _record_attempt(self, device_id: str, source: str = "") -> None:
        self._attempts.setdefault((device_id, source), []).append(time.time())

    def _reset_attempts(self, device_id: str, source: str | None = None) -> None:
        """Clear the device's attempts: one source, or (default) every source."""
        for key in [k for k in self._attempts if k[0] == device_id
                    and (source is None or k[1] == source)]:
            self._attempts[key] = []

    # ----------------- back-compat (ai_defense response engine) ------------ #
    def revoke(self, device_id: str) -> None:
        """Legacy name for ``revoke_device``."""
        self.revoke_device(device_id)

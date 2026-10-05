"""Device authentication engine with continuous re-verification (Task 3.2).

Implements zero-trust device authentication:

  * X.509 + PUF + challenge-response based device authentication
  * RS256-signed JWT issuance (15-minute expiry, device fingerprint in claims)
  * token validation / refresh / revocation
  * continuous verification (sessions must re-attest periodically)
  * rate limiting (max 3 attempts / 5 min) and full auth-event audit logging

JWTs are signed with an RSA private key held by the gateway and verified with
the matching public key.  The :mod:`python-jose` library (already a project
dependency) provides the JOSE/JWT primitives.
"""
from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass, field

from jose import jwt
from jose.exceptions import JWTError
from loguru import logger

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = "ztiot-gateway"
AUDIENCE = "ztiot-devices"
TOKEN_TTL_SECONDS = 900           # 15 minutes
RATE_LIMIT_MAX = 3                # attempts ...
RATE_LIMIT_WINDOW = 300           # ... per 5 minutes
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

    def __init__(self, hsm=None, puf_engine=None, policy_engine=None,
                 identity_manager=None, signing_key_pem: bytes | None = None,
                 trust_states=None):
        self._hsm = hsm
        #: R1: the per-device TrustStateMachine. When set, a device it knows
        #: gets a credential lifetime from its trust state (capped at
        #: validation, so it also shortens tokens issued earlier) and no token
        #: at all in QUARANTINED / QUARANTINED_PENDING / REVOKED.
        self._trust = trust_states
        self._puf = puf_engine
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
        self._attempts: dict[str, list[float]] = {}    # device_id -> attempt timestamps
        self._challenges: dict[str, bytes] = {}        # device_id -> expected response
        self._audit: list[dict] = []

    # --------------------------- public API -------------------------------- #
    def authenticate_device(self, device_id: str, cert_pem: bytes,
                            challenge_response: bytes,
                            puf_response: bytes) -> AuthToken | None:
        """Authenticate a device from its cert + challenge + PUF response."""
        if not self._rate_limit_check(device_id):
            self.log_auth_event(device_id, "rate_limited", False)
            logger.error(f"Auth rate-limited: device={device_id}")
            return None

        self._record_attempt(device_id)

        if self._trust is not None and self._trust_denies(device_id):
            self.log_auth_event(device_id, "trust_state_denied", False)
            logger.error(f"Auth refused: device={device_id} trust state "
                         f"{self._trust.state(device_id).value}")
            return None

        # 1. certificate validity (if an identity manager is wired in)
        cert_ok = True
        cert_thumb = self._thumbprint(cert_pem)
        if self._identity is not None:
            result = self._identity.verify_certificate(cert_pem)
            cert_ok = bool(result.is_valid)
        if not cert_ok:
            self.log_auth_event(device_id, "cert_invalid", False)
            return None

        # 2. challenge-response
        if not self._verify_challenge_response(device_id, challenge_response):
            self.log_auth_event(device_id, "challenge_failed", False)
            return None

        # 3. PUF response -> decides hardware vs software trust
        puf_ok = self._verify_puf(device_id, puf_response)
        trust_level = "hardware" if puf_ok else ("software" if cert_ok else "unknown")
        if trust_level == "unknown":
            self.log_auth_event(device_id, "untrusted", False)
            return None

        fingerprint = hashlib.sha256(puf_response).hexdigest() if puf_response else ""
        token = self._generate_jwt(device_id, {
            "trust_level": trust_level,
            "device_fingerprint": fingerprint,
            "cert_thumbprint": cert_thumb,
        })
        claims = self.validate_token(token)
        jti = claims["jti"] if claims else uuid.uuid4().hex
        self._sessions[device_id] = Session(device_id=device_id, jti=jti,
                                             trust_level=trust_level)
        self._reset_attempts(device_id)
        self.log_auth_event(device_id, "authenticated", True)
        logger.info(f"Auth success: device={device_id} trust={trust_level}")
        return AuthToken(token=token, jti=jti, device_id=device_id,
                         trust_level=trust_level)

    def validate_token(self, token: str):
        """Validate a JWT. Returns its claims dict or ``None`` if invalid."""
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

    def refresh_token(self, token: str) -> AuthToken | None:
        """Issue a new token from a currently valid one."""
        claims = self.validate_token(token)
        if not claims:
            return None
        device_id = claims["sub"]
        new_token = self._generate_jwt(device_id, {
            "trust_level": claims.get("trust_level", "software"),
            "device_fingerprint": claims.get("device_fingerprint", ""),
            "cert_thumbprint": claims.get("cert_thumbprint", ""),
        })
        new_claims = self.validate_token(new_token)
        jti = new_claims["jti"] if new_claims else uuid.uuid4().hex
        sess = self._sessions.get(device_id)
        if sess:
            sess.jti = jti
            sess.last_verified = time.time()
            sess.expires_at = time.time() + TOKEN_TTL_SECONDS
        self.log_auth_event(device_id, "token_refreshed", True)
        return AuthToken(token=new_token, jti=jti, device_id=device_id,
                         trust_level=claims.get("trust_level", "software"))

    def revoke_token(self, token: str) -> bool:
        """Revoke a token by blacklisting its jti."""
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

    def _verify_challenge_response(self, device_id: str, response: bytes) -> bool:
        """Verify a device's challenge response.

        If a challenge was issued via :meth:`issue_challenge`, the response must
        match the expected value (constant-time compare).  Otherwise any
        non-empty response is accepted (dev stub).
        """
        expected = self._challenges.pop(device_id, None)
        if expected is not None:
            return secrets.compare_digest(expected, response)
        return bool(response)

    def _verify_puf(self, device_id: str, puf_response: bytes) -> bool:
        if not puf_response:
            return False
        if self._puf is not None and hasattr(self._puf, "verify"):
            try:
                return bool(self._puf.verify(device_id, puf_response))
            except Exception:  # noqa: BLE001
                return False
        return True

    def _rate_limit_check(self, device_id: str) -> bool:
        """Return ``True`` if the device is under the attempt limit."""
        now = time.time()
        window = [t for t in self._attempts.get(device_id, [])
                  if now - t < RATE_LIMIT_WINDOW]
        self._attempts[device_id] = window
        return len(window) < RATE_LIMIT_MAX

    def log_auth_event(self, device_id: str, event: str, success: bool) -> None:
        entry = {"ts": time.time(), "device_id": device_id,
                 "event": event, "success": success}
        self._audit.append(entry)
        level = "info" if success else "warning"
        getattr(logger, level)(f"AUTH {event}: device={device_id} success={success}")

    # ----------------------------- helpers --------------------------------- #
    def issue_challenge(self, device_id: str) -> bytes:
        """Issue a fresh challenge; the expected response is its SHA-256."""
        nonce = secrets.token_bytes(32)
        self._challenges[device_id] = hashlib.sha256(nonce).digest()
        return nonce

    def get_audit_log(self, limit: int = 100) -> list[dict]:
        return self._audit[-limit:]

    @property
    def public_key_pem(self) -> bytes:
        return self._pub_pem

    def _record_attempt(self, device_id: str) -> None:
        self._attempts.setdefault(device_id, []).append(time.time())

    def _reset_attempts(self, device_id: str) -> None:
        self._attempts[device_id] = []

    @staticmethod
    def _thumbprint(cert_pem: bytes) -> str:
        return hashlib.sha256(cert_pem or b"").hexdigest()

    # ----------------- back-compat (ai_defense response engine) ------------ #
    def revoke(self, device_id: str) -> None:
        """Legacy name for ``revoke_device``."""
        self.revoke_device(device_id)

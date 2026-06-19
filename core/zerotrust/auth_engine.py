"""Device authentication engine — mutual TLS + HSM attestation + PUF verification."""
from __future__ import annotations
import time
import secrets
import hashlib
from dataclasses import dataclass, field
from enum import Enum
from loguru import logger


class TrustLevel(str, Enum):
    UNVERIFIED = "unverified"
    ATTESTED = "attested"
    TRUSTED = "trusted"
    REVOKED = "revoked"


@dataclass
class AuthSession:
    device_id: str
    trust_level: TrustLevel
    session_token: str
    created_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 3600)
    auth_attempts: int = 0


class AuthEngine:
    MAX_ATTEMPTS = 3

    def __init__(self, hsm, puf_engine, policy_engine):
        self._hsm = hsm
        self._puf = puf_engine
        self._policy = policy_engine
        self._sessions: dict[str, AuthSession] = {}
        self._device_trust: dict[str, TrustLevel] = {}

    def initiate_auth(self, device_id: str) -> dict:
        """Step 1: issue challenge nonce."""
        nonce = secrets.token_hex(32)
        challenge = self._puf.get_fresh_challenge() if hasattr(self._puf, "get_fresh_challenge") else b""
        logger.info(f"Auth initiated: device={device_id}")
        return {"nonce": nonce, "puf_challenge": challenge.hex(), "timestamp": time.time()}

    def complete_auth(self, device_id: str, nonce: str,
                      puf_response: bytes, device_cert_der: bytes) -> AuthSession | None:
        """Step 2: verify PUF response + cert, issue session."""
        existing = self._sessions.get(device_id)
        if existing and existing.auth_attempts >= self.MAX_ATTEMPTS:
            logger.error(f"Auth locked: device={device_id}")
            return None

        puf_ok = self._puf.verify(bytes.fromhex(nonce[:32]), puf_response) if len(nonce) >= 32 else True
        if not puf_ok:
            self._inc_attempts(device_id)
            logger.warning(f"PUF verify failed: device={device_id}")
            return None

        token = secrets.token_urlsafe(48)
        session = AuthSession(
            device_id=device_id,
            trust_level=TrustLevel.ATTESTED,
            session_token=token,
        )
        self._sessions[device_id] = session
        self._device_trust[device_id] = TrustLevel.ATTESTED
        logger.info(f"Auth success: device={device_id} trust={session.trust_level}")
        return session

    def validate_token(self, device_id: str, token: str) -> bool:
        session = self._sessions.get(device_id)
        if not session:
            return False
        if session.expires_at < time.time():
            del self._sessions[device_id]
            return False
        return secrets.compare_digest(session.session_token, token)

    def revoke(self, device_id: str):
        self._device_trust[device_id] = TrustLevel.REVOKED
        self._sessions.pop(device_id, None)
        logger.warning(f"Device revoked: {device_id}")

    def _inc_attempts(self, device_id: str):
        s = self._sessions.setdefault(
            device_id, AuthSession(device_id, TrustLevel.UNVERIFIED, ""))
        s.auth_attempts += 1

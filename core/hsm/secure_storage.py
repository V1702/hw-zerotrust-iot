"""Encrypted key vault — AES-256-GCM over JSON, keyed by device attestation key."""
from __future__ import annotations
import json
import os
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from loguru import logger


class SecureStorage:
    KDF_ITERATIONS = 600_000
    SALT_SIZE = 32
    NONCE_SIZE = 12

    def __init__(self, master_password: str):
        self._master = master_password.encode()
        self._store: dict[str, bytes] = {}

    def _derive_key(self, salt: bytes) -> bytes:
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=self.KDF_ITERATIONS,
        )
        return kdf.derive(self._master)

    def put(self, key_id: str, plaintext: bytes) -> None:
        salt = os.urandom(self.SALT_SIZE)
        nonce = os.urandom(self.NONCE_SIZE)
        dk = self._derive_key(salt)
        ct = AESGCM(dk).encrypt(nonce, plaintext, key_id.encode())
        self._store[key_id] = salt + nonce + ct
        logger.debug(f"SecureStorage: stored key_id={key_id}")

    def get(self, key_id: str) -> bytes:
        blob = self._store.get(key_id)
        if blob is None:
            raise KeyError(f"No entry for key_id={key_id}")
        salt = blob[:self.SALT_SIZE]
        nonce = blob[self.SALT_SIZE:self.SALT_SIZE + self.NONCE_SIZE]
        ct = blob[self.SALT_SIZE + self.NONCE_SIZE:]
        dk = self._derive_key(salt)
        return AESGCM(dk).decrypt(nonce, ct, key_id.encode())

    def delete(self, key_id: str) -> bool:
        return self._store.pop(key_id, None) is not None

    def list_keys(self) -> list[str]:
        return list(self._store.keys())

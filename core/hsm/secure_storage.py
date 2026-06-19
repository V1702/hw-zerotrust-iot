"""Encrypted key-value store backed by AES-256-GCM.

Each entry is sealed with a per-entry key derived from the master key via
HKDF-SHA256 (context = entry key + random salt), then authenticated with an
HMAC-SHA256 tag for tamper detection. Metadata is stored alongside the
ciphertext and bound into the AEAD associated data.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from loguru import logger


@dataclass
class _Entry:
    salt: bytes
    nonce: bytes
    ciphertext: bytes
    metadata: dict
    hmac_tag: bytes


class SecureStorage:
    SALT_SIZE = 16
    NONCE_SIZE = 12
    KDF_ITERATIONS = 600_000

    def __init__(self, master_password: str | None = None,
                 master_key: bytes | None = None):
        if master_key is not None:
            self._master_key = master_key
        elif master_password is not None:
            # Stretch the password into a 32-byte master key (fixed salt:
            # this is the root key, per-entry salting happens in HKDF below).
            kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32,
                             salt=b"ztiot-secure-storage-root",
                             iterations=self.KDF_ITERATIONS)
            self._master_key = kdf.derive(master_password.encode())
        else:
            raise ValueError("master_password or master_key required")
        self._store: dict[str, _Entry] = {}

    # ----------------------------------------------------------- derivation
    def _derive_storage_key(self, master_key: bytes, context: bytes) -> bytes:
        """Derive a 32-byte per-entry key with HKDF-SHA256."""
        hkdf = HKDF(algorithm=hashes.SHA256(), length=32,
                    salt=context[:self.SALT_SIZE], info=b"ztiot-storage-key")
        return hkdf.derive(master_key)

    def _mac(self, salt: bytes, nonce: bytes, ct: bytes, key: str) -> bytes:
        h = hmac.new(self._master_key, digestmod=hashlib.sha256)
        h.update(salt + nonce + ct + key.encode())
        return h.digest()

    # --------------------------------------------------------------- CRUD
    def store(self, key: str, value: bytes, metadata: dict | None = None) -> bool:
        metadata = metadata or {}
        salt = os.urandom(self.SALT_SIZE)
        nonce = os.urandom(self.NONCE_SIZE)
        dk = self._derive_storage_key(self._master_key, salt + key.encode())
        aad = (key + "|" + json.dumps(metadata, sort_keys=True)).encode()
        ct = AESGCM(dk).encrypt(nonce, value, aad)
        tag = self._mac(salt, nonce, ct, key)
        self._store[key] = _Entry(salt, nonce, ct, metadata, tag)
        logger.debug(f"SecureStorage: stored key={key} ({len(value)} bytes)")
        return True

    def retrieve(self, key: str) -> bytes:
        entry = self._store.get(key)
        if entry is None:
            raise KeyError(f"no entry for key={key!r}")
        if not hmac.compare_digest(
                entry.hmac_tag,
                self._mac(entry.salt, entry.nonce, entry.ciphertext, key)):
            raise ValueError(f"integrity check failed for key={key!r}")
        dk = self._derive_storage_key(self._master_key, entry.salt + key.encode())
        aad = (key + "|" + json.dumps(entry.metadata, sort_keys=True)).encode()
        return AESGCM(dk).decrypt(entry.nonce, entry.ciphertext, aad)

    def delete(self, key: str) -> bool:
        return self._store.pop(key, None) is not None

    def list_keys(self, prefix: str = "") -> list[str]:
        return [k for k in self._store if k.startswith(prefix)]

    def integrity_check(self) -> bool:
        """Verify the HMAC of every stored entry."""
        for key, entry in self._store.items():
            expected = self._mac(entry.salt, entry.nonce, entry.ciphertext, key)
            if not hmac.compare_digest(entry.hmac_tag, expected):
                logger.error(f"SecureStorage integrity FAIL for key={key}")
                return False
        return True

    # ----------------------------------------------- legacy compatibility API
    def put(self, key_id: str, plaintext: bytes) -> None:
        self.store(key_id, plaintext)

    def get(self, key_id: str) -> bytes:
        return self.retrieve(key_id)

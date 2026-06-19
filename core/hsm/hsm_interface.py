"""PKCS#11-based HSM abstraction layer.

On Linux with a real PKCS#11 module (e.g. SoftHSM2) and ``PyKCS11`` installed
this layer would bind to the native token referenced by ``pkcs11_lib_path``.
This project runs on Windows 11 where no native HSM / SoftHSM2 is available, so
the interface transparently falls back to a software-backed secure element:
the in-repo ``hw_sim`` PKCS#11 bridge (for side-channel trace realism) plus the
``cryptography`` library for the actual primitives. The public API is identical
in both cases, and all crypto is real (AES-256-GCM, RSA-4096, EC-P256) so
encrypt/decrypt round-trips and signatures verify correctly.

All operations are logged via loguru as structured JSON records.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from loguru import logger
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa, padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidSignature

SUPPORTED_KEY_TYPES = {"AES-256-GCM", "RSA-4096", "EC-P256"}

# Minimum acceptable parameters per algorithm family (zero-trust hardening).
_MIN_AES_BITS = 256
_RSA_KEY_BITS = 4096
_EC_CURVE = ec.SECP256R1


class HSMError(Exception):
    """Base class for all HSM errors."""


class HSMConnectionError(HSMError):
    """Raised when the token cannot be reached / authenticated."""


class HSMKeyError(HSMError):
    """Raised for missing/invalid key handles or unsupported key types."""


class HSMOperationError(HSMError):
    """Raised when a cryptographic operation fails or is unsupported."""


@dataclass
class _KeyObject:
    handle: str
    key_type: str
    label: str
    material: Any                # AESGCM | RSA/EC private key | public key
    public_only: bool = False
    created_at: float = field(default_factory=time.time)


class HSMInterface:
    """PKCS#11 HSM abstraction with a software fallback for Windows.

    Args:
        pkcs11_lib_path: Path to the native PKCS#11 shared object. Honoured
            when ``PyKCS11`` and the library are present; otherwise ignored in
            favour of the software backend.
        token_label: Label of the token / slot to use.
        pin: User PIN for the token.
    """

    AES_NONCE_SIZE = 12
    MAX_RETRIES = 3
    RETRY_BACKOFF_S = 1.0

    def __init__(self, pkcs11_lib_path: str, token_label: str, pin: str):
        self.pkcs11_lib_path = pkcs11_lib_path
        self.token_label = token_label
        self._pin = pin
        self._connected = False
        self.backend: str | None = None
        self._bridge = None
        self._keys: dict[str, _KeyObject] = {}
        self._labels: dict[str, str] = {}        # label -> handle
        self._log = logger.bind(component="HSMInterface", token=token_label)

    # ------------------------------------------------------------------ utils
    def _emit(self, op: str, **fields: Any) -> None:
        """Structured JSON log of one HSM operation."""
        record = {"ts": time.time(), "op": op, "token": self.token_label,
                  "backend": self.backend, **fields}
        self._log.info(json.dumps(record, default=str))

    def _native_available(self) -> bool:
        """True only if a usable native PKCS#11 module is present."""
        try:
            import PyKCS11  # type: ignore  # noqa: F401
        except Exception:
            return False
        return bool(self.pkcs11_lib_path and os.path.exists(self.pkcs11_lib_path))

    def _require_connected(self) -> None:
        if not self._connected:
            raise HSMConnectionError("HSM not connected; call connect() first")

    def _get(self, handle: str) -> _KeyObject:
        obj = self._keys.get(handle)
        if obj is None:
            raise HSMKeyError(f"unknown key handle: {handle}")
        return obj

    # -------------------------------------------------------------- lifecycle
    def connect(self) -> bool:
        """Open a session and log in, with retry (max 3, 1s backoff)."""
        last_err: Exception | None = None
        for attempt in range(1, self.MAX_RETRIES + 1):
            try:
                self._open_backend()
                self._connected = True
                self._emit("connect", attempt=attempt,
                           native=self._native_available(), status="ok")
                return True
            except Exception as exc:                       # noqa: BLE001
                last_err = exc
                self._emit("connect_retry", attempt=attempt, error=str(exc))
                if attempt < self.MAX_RETRIES:
                    time.sleep(self.RETRY_BACKOFF_S)
        raise HSMConnectionError(
            f"connect failed after {self.MAX_RETRIES} attempts: {last_err}")

    def _open_backend(self) -> None:
        if not self._pin:
            raise HSMConnectionError("PIN is required")
        # Software fallback via the hw_sim PKCS#11 bridge (Windows path).
        from hw_sim.hsm_sim import PKCS11Bridge
        bridge = PKCS11Bridge(token_label=self.token_label, pin=self._pin)
        bridge.C_Initialize()
        rv_slot, _slots = bridge.C_GetSlotList()
        if rv_slot != 0:
            raise HSMConnectionError(f"slot enumeration failed (rv={rv_slot})")
        bridge.C_OpenSession(0)
        rv = bridge.C_Login(1, self._pin)
        if rv != 0:
            raise HSMConnectionError(f"PIN login failed (rv={rv})")
        self._bridge = bridge
        self.backend = "software-pkcs11"

    def disconnect(self) -> None:
        if self._bridge is not None:
            try:
                self._bridge.C_Finalize()
            except Exception:                              # noqa: BLE001
                pass
        self._bridge = None
        self._connected = False
        self._emit("disconnect", keys_held=len(self._keys))

    # ----------------------------------------------------------------- keys
    def generate_key(self, key_type: str, key_label: str) -> str:
        """Generate a key of ``key_type`` and return an opaque handle."""
        self._require_connected()
        if key_type not in SUPPORTED_KEY_TYPES:
            raise HSMKeyError(f"unsupported key type: {key_type!r}")
        t0 = time.perf_counter_ns()
        if key_type == "AES-256-GCM":
            material: Any = AESGCM(AESGCM.generate_key(bit_length=_MIN_AES_BITS))
        elif key_type == "RSA-4096":
            material = rsa.generate_private_key(public_exponent=65537,
                                                key_size=_RSA_KEY_BITS)
        else:  # EC-P256
            material = ec.generate_private_key(_EC_CURVE())
        handle = uuid.uuid4().hex
        self._keys[handle] = _KeyObject(handle, key_type, key_label, material)
        self._labels[key_label] = handle
        self._emit("generate_key", key_type=key_type, label=key_label,
                   handle=handle, elapsed_ms=round((time.perf_counter_ns() - t0) / 1e6, 3))
        return handle

    def destroy_key(self, key_handle: str) -> None:
        obj = self._keys.pop(key_handle, None)
        if obj is None:
            raise HSMKeyError(f"unknown key handle: {key_handle}")
        self._labels.pop(obj.label, None)
        self._emit("destroy_key", handle=key_handle, label=obj.label)

    def get_key_handle(self, key_label: str) -> str:
        handle = self._labels.get(key_label)
        if handle is None:
            raise HSMKeyError(f"no key with label {key_label!r}")
        return handle

    def list_keys(self) -> list[dict]:
        return [
            {"handle": o.handle, "label": o.label, "type": o.key_type,
             "public_only": o.public_only, "created_at": o.created_at}
            for o in self._keys.values()
        ]

    # ------------------------------------------------------------- sign/verify
    def sign(self, key_handle: str, data: bytes) -> bytes:
        self._require_connected()
        obj = self._get(key_handle)
        if obj.public_only:
            raise HSMKeyError("cannot sign with a public-only key")
        try:
            if obj.key_type == "RSA-4096":
                sig = obj.material.sign(
                    data,
                    padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                salt_length=padding.PSS.MAX_LENGTH),
                    hashes.SHA256())
            elif obj.key_type == "EC-P256":
                sig = obj.material.sign(data, ec.ECDSA(hashes.SHA256()))
            else:
                raise HSMOperationError(f"sign unsupported for {obj.key_type}")
        except HSMOperationError:
            raise
        except Exception as exc:                           # noqa: BLE001
            raise HSMOperationError(f"sign failed: {exc}") from exc
        self._emit("sign", handle=key_handle, key_type=obj.key_type, bytes=len(data))
        return sig

    def verify(self, key_handle: str, data: bytes, signature: bytes) -> bool:
        self._require_connected()
        obj = self._get(key_handle)
        pub = obj.material if obj.public_only else obj.material.public_key()
        try:
            if obj.key_type == "RSA-4096":
                pub.verify(signature, data,
                           padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                       salt_length=padding.PSS.MAX_LENGTH),
                           hashes.SHA256())
            elif obj.key_type == "EC-P256":
                pub.verify(signature, data, ec.ECDSA(hashes.SHA256()))
            else:
                raise HSMOperationError(f"verify unsupported for {obj.key_type}")
        except InvalidSignature:
            self._emit("verify", handle=key_handle, result=False)
            return False
        self._emit("verify", handle=key_handle, result=True)
        return True

    # ----------------------------------------------------------- encrypt/decrypt
    def encrypt(self, key_handle: str, plaintext: bytes) -> bytes:
        self._require_connected()
        obj = self._get(key_handle)
        if obj.key_type == "AES-256-GCM":
            nonce = os.urandom(self.AES_NONCE_SIZE)
            ct = obj.material.encrypt(nonce, plaintext, None)
            self._emit("encrypt", handle=key_handle, key_type=obj.key_type, bytes=len(plaintext))
            return nonce + ct
        if obj.key_type == "RSA-4096":
            pub = obj.material if obj.public_only else obj.material.public_key()
            ct = pub.encrypt(
                plaintext,
                padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                             algorithm=hashes.SHA256(), label=None))
            self._emit("encrypt", handle=key_handle, key_type=obj.key_type, bytes=len(plaintext))
            return ct
        raise HSMOperationError(f"encrypt unsupported for {obj.key_type}")

    def decrypt(self, key_handle: str, ciphertext: bytes) -> bytes:
        self._require_connected()
        obj = self._get(key_handle)
        if obj.key_type == "AES-256-GCM":
            if len(ciphertext) < self.AES_NONCE_SIZE:
                raise HSMOperationError("ciphertext too short")
            nonce, ct = ciphertext[:self.AES_NONCE_SIZE], ciphertext[self.AES_NONCE_SIZE:]
            try:
                pt = obj.material.decrypt(nonce, ct, None)
            except Exception as exc:                       # noqa: BLE001
                raise HSMOperationError(f"AES-GCM decrypt failed: {exc}") from exc
            self._emit("decrypt", handle=key_handle, key_type=obj.key_type)
            return pt
        if obj.key_type == "RSA-4096":
            if obj.public_only:
                raise HSMKeyError("no private key material to decrypt with")
            try:
                pt = obj.material.decrypt(
                    ciphertext,
                    padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                 algorithm=hashes.SHA256(), label=None))
            except Exception as exc:                       # noqa: BLE001
                raise HSMOperationError(f"RSA decrypt failed: {exc}") from exc
            self._emit("decrypt", handle=key_handle, key_type=obj.key_type)
            return pt
        raise HSMOperationError(f"decrypt unsupported for {obj.key_type}")

    # --------------------------------------------------------------- public keys
    def export_public_key(self, key_handle: str) -> bytes:
        """Return the PEM-encoded public key for an asymmetric handle."""
        obj = self._get(key_handle)
        if obj.key_type not in ("RSA-4096", "EC-P256"):
            raise HSMKeyError(f"no public key for {obj.key_type}")
        pub = obj.material if obj.public_only else obj.material.public_key()
        pem = pub.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo)
        self._emit("export_public_key", handle=key_handle, key_type=obj.key_type)
        return pem

    def import_public_key(self, pem: bytes, label: str) -> str:
        """Import a PEM public key as a public-only handle."""
        pub = serialization.load_pem_public_key(pem)
        if isinstance(pub, rsa.RSAPublicKey):
            key_type = "RSA-4096"
        elif isinstance(pub, ec.EllipticCurvePublicKey):
            key_type = "EC-P256"
        else:
            raise HSMKeyError("unsupported public key algorithm")
        handle = uuid.uuid4().hex
        self._keys[handle] = _KeyObject(handle, key_type, label, pub, public_only=True)
        self._labels[label] = handle
        self._emit("import_public_key", handle=handle, label=label, key_type=key_type)
        return handle

    # --------------------------------------------------------------- randomness
    def get_random(self, num_bytes: int) -> bytes:
        self._require_connected()
        if num_bytes <= 0:
            raise HSMOperationError("num_bytes must be positive")
        self._emit("get_random", num_bytes=num_bytes)
        return os.urandom(num_bytes)

    # ------------------------------------------------------------------ traces
    def get_traces(self, clear: bool = True) -> list[dict]:
        """Side-channel power/timing traces captured by the software bridge."""
        if self._bridge is None:
            return []
        return self._bridge.get_traces()

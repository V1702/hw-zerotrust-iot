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

import functools
import json
import os
import threading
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

#: Key types that exist only by IMPORT (R2): the CA's signing key and the
#: per-device HKDF-derived authenticator keys. Never produced by generate_key.
KEY_RSA_SIGNER = "RSA-PKCS1-SHA256"     # imported RSA private key, sign-only
KEY_AES_CMAC = "AES-256-CMAC"           # imported 32-byte AES key, CMAC-only
KEY_AES_CTR = "AES-256-CTR"             # imported 32-byte AES key, CTR keystream only (SCHR v3 enc)
CTR_LABEL_PREFIX = "ztiot-schr-v3-enc:"  # how a token-resident CTR key is recognised on re-open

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


class HSMBackendUnavailableError(HSMError):
    """The *requested* backend cannot be opened.

    Deliberately its own class, and deliberately fatal. The one thing this
    error must never do is degrade into the software backend: an operator who
    asked for ``pkcs11`` and silently got ``sim`` would see a green readiness
    report describing a hardware root of trust that does not exist. Failing
    loudly is the entire point of Workstream D3.
    """


#: Backend selector. Unset means ``sim`` — byte-identical to pre-D3 behaviour.
HSM_BACKEND_ENV = "ZT_HSM_BACKEND"
#: Filesystem path to a native PKCS#11 module, used only by the ``pkcs11`` backend.
HSM_PKCS11_LIB_ENV = "ZT_HSM_PKCS11_LIB"

BACKEND_SIM = "sim"
BACKEND_PKCS11 = "pkcs11"
VALID_BACKENDS = (BACKEND_SIM, BACKEND_PKCS11)

#: Which selectors are a software emulation of a token rather than a real one.
#: Reported verbatim in the readiness payload so nobody has to infer it.
_EMULATED = {BACKEND_SIM: True, BACKEND_PKCS11: False}


def resolve_backend(explicit: str | None = None) -> str:
    """Resolve the HSM backend selector: argument > environment > ``sim``.

    An unrecognised value is an error, not a silent fall back to ``sim`` —
    a typo'd ``ZT_HSM_BACKEND=pkcs-11`` must not quietly serve emulation.
    """
    value = explicit if explicit is not None else os.environ.get(HSM_BACKEND_ENV)
    if value is None or value.strip() == "":
        return BACKEND_SIM
    normalised = value.strip().lower()
    if normalised not in VALID_BACKENDS:
        raise HSMBackendUnavailableError(
            f"unknown {HSM_BACKEND_ENV}={value!r}; expected one of "
            f"{', '.join(VALID_BACKENDS)}")
    return normalised


def backend_is_emulated(backend: str) -> bool:
    """True when *backend* is a software emulation of a hardware token."""
    return _EMULATED.get(backend, True)


@dataclass
class _KeyObject:
    handle: str
    key_type: str
    label: str
    material: Any                # AESGCM | RSA/EC private key | public key
    public_only: bool = False
    created_at: float = field(default_factory=time.time)
    #: native-pkcs11 only: the token object handles (secret key, or the
    #: private + public pair). ``material`` is None for such keys — the key
    #: lives on the token and never in this process.
    p11_objects: list = field(default_factory=list)


def _synchronised(fn):
    """Serialise a method on the instance's re-entrant lock.

    One PKCS#11 session is one stateful conversation with the token; two threads
    interleaving calls on it (the SCHR verifier computing a CMAC while the
    staleness monitor rotates a session key) corrupt it. R2 serves both from one
    process, so every operation that touches the session takes this lock."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    return wrapper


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

    def __init__(self, pkcs11_lib_path: str, token_label: str, pin: str,
                 backend: str | None = None):
        self.pkcs11_lib_path = pkcs11_lib_path
        self.token_label = token_label
        self._pin = pin
        self._connected = False
        self._backend_override = backend
        #: Selector actually resolved at connect() time: "sim" | "pkcs11".
        self.backend_selector: str | None = None
        self.backend: str | None = None
        self._bridge = None
        self._keys: dict[str, _KeyObject] = {}
        self._labels: dict[str, str] = {}        # label -> handle
        self._lock = threading.RLock()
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
    @_synchronised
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
            except HSMBackendUnavailableError:
                # A misconfigured or absent backend is not a transient fault:
                # retrying a missing PKCS#11 module twice more just delays the
                # answer, and re-wrapping it as HSMConnectionError below would
                # hide which backend failed. Propagate the named error as-is.
                self._emit("connect_backend_unavailable", attempt=attempt,
                           backend=self.backend_selector, status="fatal")
                raise
            except Exception as exc:                       # noqa: BLE001
                last_err = exc
                self._emit("connect_retry", attempt=attempt, error=str(exc))
                if attempt < self.MAX_RETRIES:
                    time.sleep(self.RETRY_BACKOFF_S)
        raise HSMConnectionError(
            f"connect failed after {self.MAX_RETRIES} attempts: {last_err}")

    def _open_backend(self) -> None:
        # The PIN check lives in each opener, not here. For `pkcs11` a missing
        # module must be reported ahead of a missing PIN: it is the more
        # fundamental fault, it is what the operator has to fix first, and
        # surfacing "PIN is required" instead would send them down the wrong
        # path (and get retried three times as if it were transient).
        selector = resolve_backend(self._backend_override)
        self.backend_selector = selector
        if selector == BACKEND_PKCS11:
            self._open_native_pkcs11()          # raises rather than degrading
        else:
            self._open_software_bridge()

    def _open_software_bridge(self) -> None:
        """The default: hw_sim's PKCS#11 bridge + `cryptography` primitives.

        Unchanged from pre-D3, including the ``software-pkcs11`` backend string
        that ``tests/unit/test_hsm.py`` pins.
        """
        if not self._pin:
            raise HSMConnectionError("PIN is required")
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

    def _open_native_pkcs11(self) -> None:
        """Bind a REAL PKCS#11 token. Expected to be unavailable on this host.

        Every failure path here raises ``HSMBackendUnavailableError``. None of
        them falls back to the software bridge — see that class's docstring.
        """
        lib_path = self.pkcs11_lib_path or os.environ.get(HSM_PKCS11_LIB_ENV)
        try:
            import PyKCS11                                   # noqa: PLC0415
        except ImportError as exc:
            raise HSMBackendUnavailableError(
                f"{HSM_BACKEND_ENV}={BACKEND_PKCS11} requires the PyKCS11 package, "
                f"which is not installed ({exc}). Install it and set "
                f"{HSM_PKCS11_LIB_ENV} to the PKCS#11 module, or unset "
                f"{HSM_BACKEND_ENV} to use the software backend explicitly. "
                f"See docs/HSM_HARDWARE_BRINGUP.md.") from exc

        if not lib_path:
            raise HSMBackendUnavailableError(
                f"{HSM_BACKEND_ENV}={BACKEND_PKCS11} requires a PKCS#11 module path; "
                f"set {HSM_PKCS11_LIB_ENV} (or pass pkcs11_lib_path). "
                f"See docs/HSM_HARDWARE_BRINGUP.md.")
        if not os.path.exists(lib_path):
            raise HSMBackendUnavailableError(
                f"PKCS#11 module not found at {lib_path!r} "
                f"(from {HSM_PKCS11_LIB_ENV} or pkcs11_lib_path). "
                f"See docs/HSM_HARDWARE_BRINGUP.md.")
        if not self._pin:
            raise HSMConnectionError("PIN is required")

        try:
            pkcs11 = PyKCS11.PyKCS11Lib()
            pkcs11.load(lib_path)
            slots = pkcs11.getSlotList(tokenPresent=True)
            slot = next(
                (s for s in slots
                 if pkcs11.getTokenInfo(s).label.strip() == self.token_label),
                None)
            if slot is None:
                raise HSMBackendUnavailableError(
                    f"no PKCS#11 token labelled {self.token_label!r} in "
                    f"{lib_path!r} (slots present: {list(slots)})")
            session = pkcs11.openSession(
                slot, PyKCS11.CKF_SERIAL_SESSION | PyKCS11.CKF_RW_SESSION)
            session.login(self._pin)
        except HSMBackendUnavailableError:
            raise
        except Exception as exc:                              # noqa: BLE001
            raise HSMBackendUnavailableError(
                f"native PKCS#11 open failed for {lib_path!r}: "
                f"{type(exc).__name__}: {exc}") from exc

        self._bridge = session
        self.backend = "native-pkcs11"

    @_synchronised
    def disconnect(self) -> None:
        if self._bridge is not None:
            if self.backend == "native-pkcs11":
                self._bridge.logout()
                self._bridge.closeSession()
            else:
                self._bridge.C_Finalize()
        if self.backend == "native-pkcs11":
            # object handles belong to the session just closed; they are found
            # again BY LABEL from the token on the next connect
            self._keys.clear()
            self._labels.clear()
        self._bridge = None
        self._connected = False
        self._emit("disconnect", keys_held=len(self._keys))

    # ----------------------------------------------------------------- keys
    @_synchronised
    def generate_key(self, key_type: str, key_label: str) -> str:
        """Generate a key of ``key_type`` and return an opaque handle."""
        self._require_connected()
        if key_type not in SUPPORTED_KEY_TYPES:
            raise HSMKeyError(f"unsupported key type: {key_type!r}")
        t0 = time.perf_counter_ns()
        if self.backend == "native-pkcs11":
            handle = uuid.uuid4().hex
            objs = self._p11_generate(key_type, key_label, bytes.fromhex(handle))
            self._keys[handle] = _KeyObject(handle, key_type, key_label, None,
                                            p11_objects=objs)
            self._labels[key_label] = handle
            self._emit("generate_key", key_type=key_type, label=key_label,
                       handle=handle, on_token=True,
                       elapsed_ms=round((time.perf_counter_ns() - t0) / 1e6, 3))
            return handle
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

    @_synchronised
    def destroy_key(self, key_handle: str) -> None:
        obj = self._keys.get(key_handle)
        if obj is None:
            raise HSMKeyError(f"unknown key handle: {key_handle}")
        for o in obj.p11_objects:            # on the token first: if this
            self._bridge.destroyObject(o)    # raises, the key is NOT gone
        self._keys.pop(key_handle)
        if self._labels.get(obj.label) == key_handle:
            self._labels.pop(obj.label)
        self._emit("destroy_key", handle=key_handle, label=obj.label)

    def get_key_handle(self, key_label: str) -> str:
        handle = self._labels.get(key_label)
        if handle is None:
            raise HSMKeyError(f"no key with label {key_label!r}")
        return handle

    @_synchronised
    def list_keys(self) -> list[dict]:
        """Keys held. On native-pkcs11 this READS THE TOKEN (C_FindObjects),
        so it reports what is really there, not what this process believes."""
        if self.backend == "native-pkcs11":
            return self._p11_list()
        return [
            {"handle": o.handle, "label": o.label, "type": o.key_type,
             "public_only": o.public_only, "created_at": o.created_at}
            for o in self._keys.values()
        ]

    # ------------------------------------------------------------- sign/verify
    @_synchronised
    def sign(self, key_handle: str, data: bytes) -> bytes:
        self._require_connected()
        obj = self._get(key_handle)
        self._require_in_process(obj)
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

    @_synchronised
    def verify(self, key_handle: str, data: bytes, signature: bytes) -> bool:
        self._require_connected()
        obj = self._get(key_handle)
        self._require_in_process(obj)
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
    @_synchronised
    def encrypt(self, key_handle: str, plaintext: bytes) -> bytes:
        self._require_connected()
        obj = self._get(key_handle)
        self._require_in_process(obj)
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

    @_synchronised
    def decrypt(self, key_handle: str, ciphertext: bytes) -> bytes:
        self._require_connected()
        obj = self._get(key_handle)
        self._require_in_process(obj)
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
    @_synchronised
    def export_public_key(self, key_handle: str) -> bytes:
        """Return the PEM-encoded public key for an asymmetric handle."""
        obj = self._get(key_handle)
        self._require_in_process(obj)
        if obj.key_type not in ("RSA-4096", "EC-P256"):
            raise HSMKeyError(f"no public key for {obj.key_type}")
        pub = obj.material if obj.public_only else obj.material.public_key()
        pem = pub.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo)
        self._emit("export_public_key", handle=key_handle, key_type=obj.key_type)
        return pem

    @_synchronised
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


    # ------------------------------------------------- R2: imported keys, CMAC
    @_synchronised
    def find_key(self, label: str) -> str | None:
        """Handle of the key labelled ``label``, or None. On native-pkcs11 this
        READS THE TOKEN, so a key imported by an earlier process is found --
        the token, not this process, is the source of truth."""
        self._require_connected()
        handle = self._labels.get(label)
        if handle is not None:
            return handle
        if self.backend != "native-pkcs11":
            return None
        import PyKCS11 as P                                   # noqa: PLC0415
        try:
            found = self._bridge.findObjects([(P.CKA_TOKEN, P.CK_TRUE),
                                              (P.CKA_LABEL, label)])
        except P.PyKCS11Error as exc:
            raise HSMOperationError(f"token search failed: {exc}") from exc
        for o in found:
            cls, ktype, kid = self._bridge.getAttributeValue(
                o, [P.CKA_CLASS, P.CKA_KEY_TYPE, P.CKA_ID])
            if cls == P.CKO_PRIVATE_KEY and ktype == P.CKK_RSA:
                kt = KEY_RSA_SIGNER
            elif cls == P.CKO_SECRET_KEY and ktype == P.CKK_AES:
                (can_sign,) = self._bridge.getAttributeValue(o, [P.CKA_SIGN])
                kt = (KEY_AES_CMAC if can_sign else
                      KEY_AES_CTR if label.startswith(CTR_LABEL_PREFIX) else "AES-256-GCM")
            else:
                continue
            handle = bytes(kid).hex()
            self._keys[handle] = _KeyObject(handle, kt, label, None, p11_objects=[o])
            self._labels[label] = handle
            return handle
        return None

    @_synchronised
    def import_rsa_signing_key(self, pem: bytes, label: str) -> str:
        """Import an RSA private key as a SIGN-ONLY object (the CA key).

        On native-pkcs11 the key is created on the token as sensitive and
        non-extractable; afterwards this process signs THROUGH the token and
        holds no copy. Idempotent by label: an existing key is returned, never
        silently replaced."""
        self._require_connected()
        existing = self.find_key(label)
        if existing is not None:
            return existing
        try:
            key = serialization.load_pem_private_key(pem, None)
        except ValueError as exc:
            raise HSMKeyError(f"not a loadable unencrypted PEM private key: {exc}") from exc
        if not isinstance(key, rsa.RSAPrivateKey):
            raise HSMKeyError("import_rsa_signing_key needs an RSA private key")
        handle = uuid.uuid4().hex
        if self.backend == "native-pkcs11":
            import PyKCS11 as P                               # noqa: PLC0415

            def b(x: int) -> bytes:
                return x.to_bytes((x.bit_length() + 7) // 8, "big")
            n = key.private_numbers()
            tmpl = [(P.CKA_CLASS, P.CKO_PRIVATE_KEY), (P.CKA_KEY_TYPE, P.CKK_RSA),
                    (P.CKA_TOKEN, P.CK_TRUE), (P.CKA_LABEL, label),
                    (P.CKA_ID, bytes.fromhex(handle)), (P.CKA_PRIVATE, P.CK_TRUE),
                    (P.CKA_SENSITIVE, P.CK_TRUE), (P.CKA_EXTRACTABLE, P.CK_FALSE),
                    (P.CKA_SIGN, P.CK_TRUE), (P.CKA_DECRYPT, P.CK_FALSE),
                    (P.CKA_MODULUS, b(n.public_numbers.n)),
                    (P.CKA_PUBLIC_EXPONENT, b(n.public_numbers.e)),
                    (P.CKA_PRIVATE_EXPONENT, b(n.d)), (P.CKA_PRIME_1, b(n.p)),
                    (P.CKA_PRIME_2, b(n.q)), (P.CKA_EXPONENT_1, b(n.dmp1)),
                    (P.CKA_EXPONENT_2, b(n.dmq1)), (P.CKA_COEFFICIENT, b(n.iqmp))]
            obj = self._bridge.createObject(tmpl)
            self._keys[handle] = _KeyObject(handle, KEY_RSA_SIGNER, label, None,
                                            p11_objects=[obj])
        else:
            self._keys[handle] = _KeyObject(handle, KEY_RSA_SIGNER, label, key)
        self._labels[label] = handle
        self._emit("import_rsa_signing_key", handle=handle, label=label,
                   on_token=self.backend == "native-pkcs11")
        return handle

    @_synchronised
    def sign_pkcs1_sha256(self, key_handle: str, data: bytes) -> bytes:
        """RSASSA-PKCS1-v1_5 / SHA-256 over ``data`` (what an X.509 / CRL
        ``sha256WithRSAEncryption`` signature is). Hashing happens inside the
        token on native-pkcs11 (CKM_SHA256_RSA_PKCS)."""
        self._require_connected()
        obj = self._get(key_handle)
        if obj.key_type != KEY_RSA_SIGNER:
            raise HSMOperationError(f"{obj.key_type} key cannot PKCS#1 sign")
        try:
            if obj.material is None:
                import PyKCS11 as P                           # noqa: PLC0415
                sig = bytes(self._bridge.sign(
                    obj.p11_objects[0], data,
                    P.Mechanism(P.CKM_SHA256_RSA_PKCS, None)))
            else:
                sig = obj.material.sign(data, padding.PKCS1v15(), hashes.SHA256())
        except Exception as exc:                           # noqa: BLE001
            raise HSMOperationError(f"PKCS#1 sign failed: {exc}") from exc
        self._emit("sign_pkcs1_sha256", handle=key_handle, bytes=len(data))
        return sig

    @_synchronised
    def import_secret_key(self, raw: bytes, label: str, usage: str = "cmac") -> str:
        """Import a 32-byte AES key as a non-extractable object of ONE usage: ``cmac``
        (the per-device HKDF-derived authenticators; sign only) or ``ctr`` (the SCHR v3
        decryption key; encrypt-only, so it yields keystream and can never CMAC, and a
        ``cmac`` key can never yield keystream). Idempotent by label: an existing key
        under the label is returned, never overwritten -- re-enrolment must destroy the
        old one first."""
        self._require_connected()
        if len(raw) != 32:
            raise HSMKeyError("CMAC keys are 32 bytes (AES-256)")
        if usage not in ("cmac", "ctr"):
            raise HSMKeyError(f"unknown secret-key usage {usage!r}")
        if (usage == "ctr") != label.startswith(CTR_LABEL_PREFIX):
            raise HSMKeyError(f"a {usage} key must{'' if usage == 'ctr' else ' not'} carry the "
                              f"{CTR_LABEL_PREFIX!r} label prefix")
        ktype = KEY_AES_CTR if usage == "ctr" else KEY_AES_CMAC
        existing = self.find_key(label)
        if existing is not None:
            return existing
        handle = uuid.uuid4().hex
        if self.backend == "native-pkcs11":
            import PyKCS11 as P                               # noqa: PLC0415
            tmpl = [(P.CKA_CLASS, P.CKO_SECRET_KEY), (P.CKA_KEY_TYPE, P.CKK_AES),
                    (P.CKA_TOKEN, P.CK_TRUE), (P.CKA_LABEL, label),
                    (P.CKA_ID, bytes.fromhex(handle)), (P.CKA_VALUE, raw),
                    (P.CKA_SENSITIVE, P.CK_TRUE), (P.CKA_EXTRACTABLE, P.CK_FALSE),
                    (P.CKA_SIGN, usage == "cmac"), (P.CKA_VERIFY, usage == "cmac"),
                    (P.CKA_ENCRYPT, usage == "ctr"), (P.CKA_DECRYPT, P.CK_FALSE)]
            obj = self._bridge.createObject(tmpl)
            self._keys[handle] = _KeyObject(handle, ktype, label, None, p11_objects=[obj])
        else:
            self._keys[handle] = _KeyObject(handle, ktype, label, bytes(raw))
        self._labels[label] = handle
        self._emit("import_secret_key", handle=handle, label=label,
                   on_token=self.backend == "native-pkcs11")
        return handle

    @_synchronised
    def cmac(self, key_handle: str, data: bytes) -> bytes:
        """AES-256-CMAC tag (16 bytes). Compute only: the CALLER compares, in
        constant time (``hmac.compare_digest``). The key never leaves the token
        on native-pkcs11 (CKM_AES_CMAC)."""
        self._require_connected()
        obj = self._get(key_handle)
        if obj.key_type != KEY_AES_CMAC:
            raise HSMOperationError(f"{obj.key_type} key cannot CMAC")
        try:
            if obj.material is None:
                import PyKCS11 as P                           # noqa: PLC0415
                tag = bytes(self._bridge.sign(
                    obj.p11_objects[0], data, P.Mechanism(P.CKM_AES_CMAC, None)))
            else:
                from cryptography.hazmat.primitives.cmac import CMAC
                from cryptography.hazmat.primitives.ciphers import algorithms
                c = CMAC(algorithms.AES(obj.material))
                c.update(data)
                tag = c.finalize()
        except Exception as exc:                           # noqa: BLE001
            raise HSMOperationError(f"CMAC failed: {exc}") from exc
        return tag

    @_synchronised
    def ctr_keystream(self, key_handle: str, counter_blocks: bytes) -> bytes:
        """AES-256 of each 16-byte counter block (the CTR keystream). CTR keys only; the
        caller XORs. On native-pkcs11 the key never leaves the token (CKM_AES_ECB)."""
        self._require_connected()
        obj = self._get(key_handle)
        if obj.key_type != KEY_AES_CTR:
            raise HSMOperationError(f"{obj.key_type} key cannot produce keystream")
        if not counter_blocks or len(counter_blocks) % 16:
            raise HSMOperationError("counter blocks are a non-empty multiple of 16 bytes")
        try:
            if obj.material is None:
                import PyKCS11 as P                           # noqa: PLC0415
                ks = bytes(self._bridge.encrypt(obj.p11_objects[0], counter_blocks,
                                                P.Mechanism(P.CKM_AES_ECB, None)))
            else:
                from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
                e = Cipher(algorithms.AES(obj.material), modes.ECB()).encryptor()
                ks = e.update(counter_blocks) + e.finalize()
        except Exception as exc:                           # noqa: BLE001
            raise HSMOperationError(f"CTR keystream failed: {exc}") from exc
        return ks

    # ------------------------------------------------------- native token ops
    def _require_in_process(self, obj: _KeyObject) -> None:
        if obj.material is None:
            raise HSMOperationError(
                f"{obj.key_type} key {obj.label!r} lives on the PKCS#11 token; "
                f"only generate/destroy/list are implemented on native-pkcs11 (R1)")

    def _p11_generate(self, key_type: str, label: str, key_id: bytes) -> list:
        import PyKCS11 as P                                   # noqa: PLC0415
        s = self._bridge
        common = [(P.CKA_TOKEN, P.CK_TRUE), (P.CKA_LABEL, label), (P.CKA_ID, key_id)]
        if key_type == "AES-256-GCM":
            tmpl = common + [(P.CKA_CLASS, P.CKO_SECRET_KEY),
                             (P.CKA_KEY_TYPE, P.CKK_AES), (P.CKA_VALUE_LEN, 32),
                             (P.CKA_SENSITIVE, P.CK_TRUE),
                             (P.CKA_EXTRACTABLE, P.CK_FALSE),
                             (P.CKA_ENCRYPT, P.CK_TRUE), (P.CKA_DECRYPT, P.CK_TRUE)]
            return [s.generateKey(tmpl, P.Mechanism(P.CKM_AES_KEY_GEN, None))]
        if key_type == "EC-P256":
            ec_params = bytes.fromhex("06082a8648ce3d030107")   # prime256v1 OID
            pub = common + [(P.CKA_CLASS, P.CKO_PUBLIC_KEY),
                            (P.CKA_EC_PARAMS, ec_params), (P.CKA_VERIFY, P.CK_TRUE)]
            prv = common + [(P.CKA_CLASS, P.CKO_PRIVATE_KEY),
                            (P.CKA_SENSITIVE, P.CK_TRUE),
                            (P.CKA_EXTRACTABLE, P.CK_FALSE), (P.CKA_SIGN, P.CK_TRUE)]
            pu, pr = s.generateKeyPair(pub, prv, P.Mechanism(P.CKM_EC_KEY_PAIR_GEN, None))
            return [pr, pu]
        raise HSMKeyError(f"{key_type} generation is not implemented on native-pkcs11")

    def _p11_list(self) -> list[dict]:
        import PyKCS11 as P                                   # noqa: PLC0415
        s = self._bridge
        out: dict[str, dict] = {}
        for o in s.findObjects([(P.CKA_TOKEN, P.CK_TRUE)]):
            cls, label, kid = s.getAttributeValue(o, [P.CKA_CLASS, P.CKA_LABEL, P.CKA_ID])
            handle = bytes(kid).hex()
            ent = out.setdefault(handle, {"handle": handle, "label": label,
                                          "classes": [], "public_only": False})
            ent["classes"].append(P.CKO[cls])
            known = self._keys.get(handle)
            ent["type"] = known.key_type if known else "unknown"
            ent["created_at"] = known.created_at if known else None
        return list(out.values())

    # --------------------------------------------------------------- randomness
    @_synchronised
    def get_random(self, num_bytes: int) -> bytes:
        self._require_connected()
        if num_bytes <= 0:
            raise HSMOperationError("num_bytes must be positive")
        self._emit("get_random", num_bytes=num_bytes)
        if self.backend == "native-pkcs11":
            # R2: the token's own RNG (C_GenerateRandom), not the host's. The
            # PUF/SCHR nonces are drawn from here.
            return bytes(self._bridge.generateRandom(num_bytes))
        return os.urandom(num_bytes)

    # ------------------------------------------------------------------ traces
    def get_traces(self, clear: bool = True) -> list[dict]:
        """Side-channel power/timing traces captured by the software bridge."""
        if self._bridge is None:
            return []
        return self._bridge.get_traces()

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

    def disconnect(self) -> None:
        if self._bridge is not None:
            if self.backend == "native-pkcs11":
                self._bridge.logout()
                self._bridge.closeSession()
            else:
                self._bridge.C_Finalize()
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

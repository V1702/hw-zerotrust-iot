"""
PKCS#11 bridge over ATECC608ASim.
Exposes C_Initialize / C_GetSlotList / C_OpenSession / C_Login /
C_GenerateKey / C_EncryptInit / C_Encrypt / C_SignInit / C_Sign /
C_Finalize semantics via Python so the rest of the system can use
the standard PKCS#11 vocabulary without a native HSM present.
"""

import json
from .atecc608a_sim import ATECC608ASim

CKR_OK = 0
CKR_NOT_INITIALIZED = 0x00000191
CKR_USER_NOT_LOGGED_IN = 0x00000101
CKR_GENERAL_ERROR = 0x00000005


class PKCS11Bridge:
    def __init__(self, token_label: str = "ztiot_token", pin: str = "123456"):
        self._hsm: ATECC608ASim | None = None
        self._token_label = token_label
        self._pin = pin
        self._session_open = False

    def C_Initialize(self) -> int:
        self._hsm = ATECC608ASim(self._token_label, self._pin)
        return CKR_OK

    def C_GetSlotList(self) -> tuple[int, list[int]]:
        if not self._hsm:
            return CKR_NOT_INITIALIZED, []
        return CKR_OK, [0]

    def C_OpenSession(self, slot_id: int = 0) -> tuple[int, int]:
        if not self._hsm:
            return CKR_NOT_INITIALIZED, -1
        self._session_open = True
        return CKR_OK, 1  # session handle = 1

    def C_Login(self, session_handle: int, pin: str) -> int:
        if not self._hsm or not self._session_open:
            return CKR_NOT_INITIALIZED
        ok = self._hsm.login(pin)
        return CKR_OK if ok else CKR_USER_NOT_LOGGED_IN

    def C_GenerateKey(self, session_handle: int, slot_id: int,
                      key_type: str, label: str) -> int:
        if not self._hsm:
            return CKR_NOT_INITIALIZED
        try:
            self._hsm.generate_key(slot_id, key_type, label)
            return CKR_OK
        except Exception:
            return CKR_GENERAL_ERROR

    def C_Encrypt(self, session_handle: int, slot_id: int,
                  plaintext: bytes) -> tuple[int, bytes]:
        if not self._hsm:
            return CKR_NOT_INITIALIZED, b""
        try:
            ct = self._hsm.aes_encrypt(slot_id, plaintext)
            return CKR_OK, ct
        except Exception:
            return CKR_GENERAL_ERROR, b""

    def C_Sign(self, session_handle: int, slot_id: int,
               data: bytes) -> tuple[int, bytes]:
        if not self._hsm:
            return CKR_NOT_INITIALIZED, b""
        try:
            sig = self._hsm.ecdsa_sign(slot_id, data)
            return CKR_OK, sig
        except Exception:
            return CKR_GENERAL_ERROR, b""

    def C_Finalize(self) -> int:
        self._session_open = False
        self._hsm = None
        return CKR_OK

    def get_traces(self) -> list[dict]:
        if not self._hsm:
            return []
        return self._hsm.get_traces()

    def show_slots(self) -> str:
        if not self._hsm:
            return "HSM not initialized"
        return self._hsm.show_slots()

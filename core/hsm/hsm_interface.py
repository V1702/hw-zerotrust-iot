"""PKCS#11 HSM abstraction — wraps Python bridge on Windows, native lib on Linux."""
from __future__ import annotations
import os
from typing import Protocol, runtime_checkable


@runtime_checkable
class HSMInterface(Protocol):
    def login(self, pin: str) -> bool: ...
    def generate_key(self, slot_id: int, key_type: str, label: str) -> bool: ...
    def aes_encrypt(self, slot_id: int, plaintext: bytes) -> bytes: ...
    def ecdsa_sign(self, slot_id: int, data: bytes) -> bytes: ...
    def get_traces(self, clear: bool = True) -> list[dict]: ...


def get_hsm(token_label: str = "ztiot_token", pin: str = "123456") -> object:
    """Factory: returns platform-appropriate HSM implementation."""
    from hw_sim.hsm_sim import PKCS11Bridge
    bridge = PKCS11Bridge(token_label=token_label, pin=pin)
    bridge.C_Initialize()
    bridge.C_OpenSession(0)
    bridge.C_Login(1, pin)
    return bridge

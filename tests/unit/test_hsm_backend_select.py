"""Workstream D3 — HSM backend selection, and the refusal to fake hardware.

Before D3, ``check_hsm()`` reported ``backend: "pkcs11-bridge"`` unconditionally.
The root of trust was software-emulated and the readiness report did not say so.

The load-bearing assertion in this file is ``test_pkcs11_without_a_library_
raises_and_does_NOT_fall_back``: a silent downgrade to the software backend
would produce a green readiness report claiming a hardware root of trust that
does not exist. Every other test here supports that one.
"""
import os

import pytest

from core.hsm.hsm_interface import (
    BACKEND_PKCS11, BACKEND_SIM, HSMBackendUnavailableError, HSMError,
    HSMInterface, HSM_BACKEND_ENV, HSM_PKCS11_LIB_ENV, backend_is_emulated,
    resolve_backend)
from gateway.startup import check_hsm


@pytest.fixture(autouse=True)
def _clean_backend_env(monkeypatch):
    """Neither flag is set on this host; keep it that way inside tests."""
    monkeypatch.delenv(HSM_BACKEND_ENV, raising=False)
    monkeypatch.delenv(HSM_PKCS11_LIB_ENV, raising=False)


# --------------------------------------------------------------------------- #
# Resolution
# --------------------------------------------------------------------------- #
def test_unset_resolves_to_sim():
    assert resolve_backend() == BACKEND_SIM


def test_empty_string_resolves_to_sim(monkeypatch):
    monkeypatch.setenv(HSM_BACKEND_ENV, "   ")
    assert resolve_backend() == BACKEND_SIM


@pytest.mark.parametrize("value", ["sim", "SIM", " Sim "])
def test_sim_is_case_and_space_insensitive(monkeypatch, value):
    monkeypatch.setenv(HSM_BACKEND_ENV, value)
    assert resolve_backend() == BACKEND_SIM


@pytest.mark.parametrize("value", ["pkcs11", "PKCS11", " pkcs11 "])
def test_pkcs11_is_case_and_space_insensitive(monkeypatch, value):
    monkeypatch.setenv(HSM_BACKEND_ENV, value)
    assert resolve_backend() == BACKEND_PKCS11


def test_an_explicit_argument_beats_the_environment(monkeypatch):
    monkeypatch.setenv(HSM_BACKEND_ENV, "pkcs11")
    assert resolve_backend("sim") == BACKEND_SIM


@pytest.mark.parametrize("typo", ["pkcs-11", "pkcs11-bridge", "hardware", "none"])
def test_an_unknown_selector_is_an_error_not_a_fallback(monkeypatch, typo):
    """A typo must never quietly serve emulation."""
    monkeypatch.setenv(HSM_BACKEND_ENV, typo)
    with pytest.raises(HSMBackendUnavailableError) as excinfo:
        resolve_backend()
    assert typo in str(excinfo.value)


def test_emulation_flag_is_per_backend():
    assert backend_is_emulated(BACKEND_SIM) is True
    assert backend_is_emulated(BACKEND_PKCS11) is False


def test_the_error_is_named_and_is_an_hsm_error():
    assert HSMBackendUnavailableError.__name__ == "HSMBackendUnavailableError"
    assert issubclass(HSMBackendUnavailableError, HSMError)


# --------------------------------------------------------------------------- #
# The default path is untouched
# --------------------------------------------------------------------------- #
def test_default_backend_is_the_software_bridge_exactly_as_before():
    hsm = HSMInterface(pkcs11_lib_path="", token_label="ztiot-token", pin="123456")
    assert hsm.connect() is True
    try:
        assert hsm.backend == "software-pkcs11"     # pinned by tests/unit/test_hsm.py
        assert hsm.backend_selector == BACKEND_SIM
    finally:
        hsm.disconnect()


def test_sim_still_does_real_crypto():
    """The backend is emulated; the cryptography is not."""
    hsm = HSMInterface(pkcs11_lib_path="", token_label="ztiot-token", pin="123456")
    hsm.connect()
    try:
        handle = hsm.generate_key("AES-256-GCM", "d3-roundtrip")
        blob = hsm.encrypt(handle, b"workstream D3")
        assert hsm.decrypt(handle, blob) == b"workstream D3"
    finally:
        hsm.disconnect()


# --------------------------------------------------------------------------- #
# The gate: pkcs11 must fail loudly, never degrade
# --------------------------------------------------------------------------- #
def test_pkcs11_without_a_library_raises_and_does_NOT_fall_back(monkeypatch):
    """THE D3 gate.

    Whether PyKCS11 is installed or not, requesting `pkcs11` with no usable
    module must raise the named error -- and must leave the interface
    unconnected on the software backend rather than silently opening it.
    """
    monkeypatch.setenv(HSM_BACKEND_ENV, "pkcs11")
    monkeypatch.delenv(HSM_PKCS11_LIB_ENV, raising=False)
    hsm = HSMInterface(pkcs11_lib_path="", token_label="ztiot-token", pin="123456")

    with pytest.raises(HSMBackendUnavailableError):
        hsm.connect()

    assert hsm.backend != "software-pkcs11", "silently fell back to emulation"
    assert hsm.backend is None
    assert hsm._connected is False


def test_pkcs11_with_a_nonexistent_library_path_raises(monkeypatch, tmp_path):
    monkeypatch.setenv(HSM_BACKEND_ENV, "pkcs11")
    missing = str(tmp_path / "no-such-module.so")
    monkeypatch.setenv(HSM_PKCS11_LIB_ENV, missing)
    hsm = HSMInterface(pkcs11_lib_path="", token_label="ztiot-token", pin="123456")
    with pytest.raises(HSMBackendUnavailableError):
        hsm.connect()
    assert hsm.backend is None


def test_the_unavailable_error_names_the_variable_and_the_doc(monkeypatch):
    """An operator must be able to act on the message alone."""
    monkeypatch.setenv(HSM_BACKEND_ENV, "pkcs11")
    hsm = HSMInterface(pkcs11_lib_path="", token_label="ztiot-token", pin="123456")
    with pytest.raises(HSMBackendUnavailableError) as excinfo:
        hsm.connect()
    message = str(excinfo.value)
    assert HSM_PKCS11_LIB_ENV in message or "PyKCS11" in message
    assert "docs/HSM_HARDWARE_BRINGUP.md" in message


def test_backend_unavailable_is_not_retried(monkeypatch):
    """connect() retries 3x with a 1s backoff. A missing module is not a
    transient fault, so it must be raised on the first attempt."""
    monkeypatch.setenv(HSM_BACKEND_ENV, "pkcs11")
    hsm = HSMInterface(pkcs11_lib_path="", token_label="ztiot-token", pin="123456")

    calls = {"n": 0}
    original = HSMInterface._open_native_pkcs11

    def counting(self):
        calls["n"] += 1
        return original(self)

    monkeypatch.setattr(HSMInterface, "_open_native_pkcs11", counting)
    with pytest.raises(HSMBackendUnavailableError):
        hsm.connect()
    assert calls["n"] == 1, f"retried a configuration fault {calls['n']} times"


# --------------------------------------------------------------------------- #
# Readiness reporting
# --------------------------------------------------------------------------- #
def test_readiness_on_this_host_reports_sim_and_emulated_true():
    """Gate D3: this host is honest about being emulated."""
    report = check_hsm()
    assert report["name"] == "hsm"
    assert report["ok"] is True
    assert report["backend"] == "sim"
    assert report["emulated"] is True


def test_readiness_points_at_the_limitation_doc():
    assert "HSM_HARDWARE_BRINGUP" in check_hsm()["detail"]


def test_readiness_never_claims_hardware_while_emulating():
    """The regression this task exists to prevent."""
    report = check_hsm()
    assert report["backend"] != "pkcs11-bridge"     # the old misleading string
    assert not (report["ok"] and report["emulated"] is False)


def test_readiness_fails_closed_when_pkcs11_is_requested_but_absent(monkeypatch):
    monkeypatch.setenv(HSM_BACKEND_ENV, "pkcs11")
    report = check_hsm()
    assert report["ok"] is False
    assert report["backend"] == "pkcs11"
    assert report["emulated"] is False
    assert report["error_type"] == "HSMBackendUnavailableError"


def test_readiness_rejects_an_invalid_selector(monkeypatch):
    monkeypatch.setenv(HSM_BACKEND_ENV, "pkcs-11")
    report = check_hsm()
    assert report["ok"] is False
    assert report["backend"] == "invalid"


def test_the_bringup_doc_exists_and_states_the_limitation():
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "docs", "HSM_HARDWARE_BRINGUP.md")
    assert os.path.exists(path)
    text = open(path, encoding="utf-8").read()
    assert "Limitation: software-emulated root of trust" in text
    assert HSM_BACKEND_ENV in text and HSM_PKCS11_LIB_ENV in text

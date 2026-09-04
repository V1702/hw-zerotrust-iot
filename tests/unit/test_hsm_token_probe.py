"""E2 — ``probe_token``: the pre-flight that must run BEFORE ``ZT_HSM_BACKEND``.

``ZT_HSM_BACKEND=pkcs11`` is fail-closed by design (D3), so pointing it at a
host with no token is measured to cost ``HSMBackendUnavailableError``, a
not-ready gateway, and 1 failed + 25 errors in the targeted suite. The probe
exists so an operator can learn the answer *without* paying that, and these
tests pin the properties that make it safe to run on a serving host:

* **it never logs in**, so it cannot decrement a token's PIN retry counter —
  the one irreversible thing a naive probe could do, and the reason a
  "just call connect() and see" pre-flight would be unacceptable;
* **it never arms anything** — the environment is unchanged after a probe;
* **each stage is named separately**, because "PyKCS11 is not installed" and
  "the token is not plugged in" have different fixes and a single boolean
  would conflate them.

The later stages are exercised against an injected fake ``PyKCS11``. That is
not a shortcut around a missing token: the probe's contract is *what it reports
for a given module's answers*, and the fake is how each answer gets tested at
all on a host that has no module to give real ones. The stage this host reaches
for real — ``package`` — is tested against reality, unfaked.
"""
import os
import sys
import types

import pytest

from core.hsm.hsm_interface import HSM_BACKEND_ENV, HSM_PKCS11_LIB_ENV
from core.hsm.token_probe import (DEFAULT_TOKEN_LABEL, STAGES, probe_token,
                                  render)


class _FakeTokenInfo:
    def __init__(self, label):
        self.label = label


class _FakeLib:
    """The smallest object that answers what the probe asks a PKCS#11 module."""

    def __init__(self, slots=(), labels=(), load_exc=None, slots_exc=None):
        self._slots, self._labels = list(slots), list(labels)
        self._load_exc, self._slots_exc = load_exc, slots_exc
        self.logins = []

    def load(self, path):
        if self._load_exc:
            raise self._load_exc

    def getSlotList(self, tokenPresent=False):              # noqa: N802
        if self._slots_exc:
            raise self._slots_exc
        return self._slots

    def getTokenInfo(self, slot):                           # noqa: N802
        return _FakeTokenInfo(self._labels[self._slots.index(slot)])

    def openSession(self, *a, **k):                         # noqa: N802
        raise AssertionError("the probe must never open a session")


@pytest.fixture
def fake_pykcs11(monkeypatch):
    """Install a fake ``PyKCS11`` and hand back a setter for the lib it yields."""
    holder = {}

    def install(lib):
        holder["lib"] = lib
        module = types.ModuleType("PyKCS11")
        module.__version__ = "0.0-fake"
        module.PyKCS11Lib = lambda: holder["lib"]
        monkeypatch.setitem(sys.modules, "PyKCS11", module)
        return module

    return install


@pytest.fixture
def a_real_file(tmp_path):
    path = tmp_path / "fake_pkcs11.dll"
    path.write_bytes(b"not a real module, only a real file")
    return str(path)


# --------------------------------------------------------------------------- #
# The stage this host actually reaches, unfaked
# --------------------------------------------------------------------------- #
def test_no_pykcs11_installed_is_reported_as_the_package_stage(monkeypatch):
    """On a host with no token this is the honest answer, not a defect."""
    monkeypatch.setitem(sys.modules, "PyKCS11", None)
    result = probe_token()
    assert result["usable"] is False
    assert result["blocked_at"] == "package"
    assert result["pykcs11_installed"] is False
    assert "requirements-hsm.txt" in result["next_step"]


def test_the_probe_never_raises_and_never_logs_in(monkeypatch, fake_pykcs11,
                                                  a_real_file):
    """``openSession`` on the fake asserts; reaching it would fail this test."""
    fake_pykcs11(_FakeLib(slots=[0], labels=[DEFAULT_TOKEN_LABEL]))
    result = probe_token(lib_path=a_real_file)
    assert result["usable"] is True
    assert result["logged_in"] is False
    assert "does not log in" in result["PROBE_DOES_NOT_LOG_IN"].lower() or \
        "no PIN" in result["PROBE_DOES_NOT_LOG_IN"]


def test_the_probe_arms_nothing(monkeypatch, fake_pykcs11, a_real_file):
    """A pre-flight that changed the configuration would not be a pre-flight."""
    monkeypatch.delenv(HSM_BACKEND_ENV, raising=False)
    fake_pykcs11(_FakeLib(slots=[0], labels=[DEFAULT_TOKEN_LABEL]))
    probe_token(lib_path=a_real_file)
    assert os.environ.get(HSM_BACKEND_ENV) is None
    assert os.environ.get(HSM_PKCS11_LIB_ENV) is None or \
        os.environ.get(HSM_PKCS11_LIB_ENV) != a_real_file


# --------------------------------------------------------------------------- #
# One stage per failure, never one boolean
# --------------------------------------------------------------------------- #
def test_a_missing_lib_path_is_its_own_stage(monkeypatch, fake_pykcs11):
    monkeypatch.delenv(HSM_PKCS11_LIB_ENV, raising=False)
    fake_pykcs11(_FakeLib())
    result = probe_token()
    assert result["blocked_at"] == "lib_path"
    assert result["pykcs11_installed"] is True, (
        "the package stage passed, so it must be reported as passed")


def test_a_lib_path_that_does_not_exist_says_so(monkeypatch, fake_pykcs11):
    fake_pykcs11(_FakeLib())
    result = probe_token(lib_path="C:/nope/absent_pkcs11.dll")
    assert result["blocked_at"] == "lib_path"
    assert "no such file" in result["error"]


def test_a_module_that_will_not_load_is_the_lib_load_stage(fake_pykcs11,
                                                           a_real_file):
    """The Windows case worth naming: right file, wrong architecture."""
    fake_pykcs11(_FakeLib(load_exc=OSError("[WinError 193] not a valid Win32 app")))
    result = probe_token(lib_path=a_real_file)
    assert result["blocked_at"] == "lib_load"
    assert "WinError 193" in result["error"]
    assert "architecture" in result["next_step"]


def test_no_token_present_is_the_slots_stage(fake_pykcs11, a_real_file):
    fake_pykcs11(_FakeLib(slots=[], labels=[]))
    result = probe_token(lib_path=a_real_file)
    assert result["blocked_at"] == "slots"
    assert result["n_slots_with_token"] == 0


def test_a_wrong_label_lists_the_labels_it_did_find(fake_pykcs11, a_real_file):
    """The actionable half: an operator cannot fix a label they cannot see."""
    fake_pykcs11(_FakeLib(slots=[0, 1], labels=["someone-elses", "yubi-1"]))
    result = probe_token(lib_path=a_real_file, token_label="ztiot-token")
    assert result["blocked_at"] == "token_label"
    assert result["labels_found"] == ["someone-elses", "yubi-1"]
    assert result["n_slots_with_token"] == 2


def test_the_wanted_label_is_found_among_several(fake_pykcs11, a_real_file):
    fake_pykcs11(_FakeLib(slots=[0, 1], labels=["other", "ztiot-token"]))
    result = probe_token(lib_path=a_real_file, token_label="ztiot-token")
    assert result["usable"] is True
    assert result["blocked_at"] is None


def test_every_blocked_stage_carries_a_next_step(fake_pykcs11, a_real_file):
    """A verdict with no next step is a verdict an operator cannot act on."""
    cases = {
        "lib_load": _FakeLib(load_exc=OSError("boom")),
        "slots": _FakeLib(slots=[], labels=[]),
        "token_label": _FakeLib(slots=[0], labels=["wrong"]),
    }
    for expected_stage, lib in cases.items():
        fake_pykcs11(lib)
        result = probe_token(lib_path=a_real_file, token_label="ztiot-token")
        assert result["blocked_at"] == expected_stage, result
        assert result["blocked_at"] in STAGES
        assert result["next_step"], result


def test_render_puts_the_next_step_last_and_warns_against_arming(
        fake_pykcs11, a_real_file):
    fake_pykcs11(_FakeLib(slots=[], labels=[]))
    text = render(probe_token(lib_path=a_real_file))
    assert "NOT usable" in text
    assert f"DO NOT arm {HSM_BACKEND_ENV}" in text
    assert text.strip().splitlines()[-1].strip().startswith("next step")


def test_render_of_a_usable_token_gives_the_two_variable_arm_command(
        fake_pykcs11, a_real_file):
    fake_pykcs11(_FakeLib(slots=[0], labels=[DEFAULT_TOKEN_LABEL]))
    text = render(probe_token(lib_path=a_real_file))
    assert "USABLE" in text
    assert HSM_BACKEND_ENV in text and HSM_PKCS11_LIB_ENV in text, (
        "arming is TWO variables and the command must show both")
    assert "never presents a PIN" in text

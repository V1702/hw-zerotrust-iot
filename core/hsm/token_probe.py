"""E2 — is there a usable PKCS#11 token? Answered BEFORE arming the backend.

WHY THIS EXISTS
===============
``ZT_HSM_BACKEND=pkcs11`` is a **fail-closed** switch, and correctly so: every
failure path in :meth:`HSMInterface._open_native_pkcs11` raises rather than
degrading to the software bridge, because an operator who asked for hardware
and silently got emulation reads a green readiness report describing a root of
trust that does not exist (D3). The cost of that correctness is that the switch
is **unforgiving to point at**: armed on a host with no token it is measured to
give ``HSMBackendUnavailableError``, ``gateway --check`` not ready, and **1
failed + 25 errors** in the targeted suite.

So the only safe order is **probe, then arm** — and until now there was no
probe. The same asymmetry as the webhook destination
(:func:`core.ai_defense.alert_webhook.probe_destination`): the configuration
can be checked for well-formedness without telling you whether it will *work*,
and the check that matters can only be made by trying.

This module is that try, and it is deliberately **read-only and non-fatal**:

* it never sets ``ZT_HSM_BACKEND``, so running it cannot break a serving host;
* it never logs in, so it cannot decrement a token's PIN retry counter — the
  one irreversible thing a naive probe could do. **A probe that could brick a
  YubiHSM by getting the PIN wrong three times is not a pre-flight check.**
  What it reports is whether a module loads and whether a labelled token is
  *present*; the login is left to the real ``connect()``;
* every stage is reported separately, because "PyKCS11 is not installed" and
  "the token is not plugged in" are different problems with different fixes,
  and a single boolean would conflate them.

READING THE RESULT
------------------
``usable`` is true only when a module loaded AND a token with the wanted label
was present. Anything else names the **first** stage that failed in
``blocked_at`` and says what to do in ``next_step``. On a host with no token at
all — this project's host as of 2026-09-05 — the answer is
``blocked_at: "package"``, which is the honest state and not a defect.
"""
from __future__ import annotations

import os
import time

from core.hsm.hsm_interface import (BACKEND_PKCS11, HSM_BACKEND_ENV,
                                    HSM_PKCS11_LIB_ENV)

#: Default token label, matching ``HSM_TOKEN_LABEL``'s default in the interface.
DEFAULT_TOKEN_LABEL = "ztiot-token"

#: The stages, in the order they are attempted. Each is a different problem.
STAGES = ("package", "lib_path", "lib_load", "slots", "token_label")

_NEXT_STEP = {
    "package": ("pip install -r requirements-hsm.txt  (PyKCS11 is NOT in the "
                "default install: it is only needed by the pkcs11 backend, and "
                "a host with no token must not be made to carry it)"),
    "lib_path": (f"set {HSM_PKCS11_LIB_ENV} to the vendor's PKCS#11 module — "
                 f"a .dll on Windows, a .so on Linux. See "
                 f"docs/HSM_HARDWARE_BRINGUP.md for the per-vendor paths"),
    "lib_load": ("the module exists but did not load. On Windows this is "
                 "almost always an architecture mismatch (a 32-bit DLL under "
                 "64-bit Python) or a missing vendor runtime/connector "
                 "service — e.g. yubihsm-connector must be running before "
                 "yubihsm_pkcs11.dll will load"),
    "slots": ("the module loaded but reports NO slot with a token present. "
              "Plug the token in; if it is already in, the vendor's own tool "
              "should also see it: pkcs11-tool --module <lib> --list-slots"),
    "token_label": ("the token is present but its label does not match. "
                    "Either initialise it with the wanted label or set "
                    "HSM_TOKEN_LABEL to the label it already has — the "
                    "labels actually found are listed in 'labels_found'"),
}


def probe_token(lib_path: str | None = None,
                token_label: str | None = None) -> dict:
    """Report whether a real PKCS#11 token is bindable, without arming anything.

    Never raises and never logs in. ``lib_path`` defaults to
    ``ZT_HSM_PKCS11_LIB``; ``token_label`` to ``HSM_TOKEN_LABEL``, then to
    :data:`DEFAULT_TOKEN_LABEL`.
    """
    lib_path = lib_path or os.environ.get(HSM_PKCS11_LIB_ENV) or ""
    token_label = (token_label or os.environ.get("HSM_TOKEN_LABEL")
                   or DEFAULT_TOKEN_LABEL)
    out = {
        "usable": False,
        "blocked_at": None,
        "next_step": None,
        "lib_path": lib_path or None,
        "token_label_wanted": token_label,
        "labels_found": [],
        "n_slots_with_token": 0,
        "pykcs11_installed": False,
        "pykcs11_version": None,
        "error": None,
        "elapsed_ms": None,
        "logged_in": False,
        "PROBE_DOES_NOT_LOG_IN": (
            "no PIN is presented, so this cannot decrement a token's retry "
            "counter. A successful probe means bindable, NOT authenticated."),
        "arming_is_two_variables": (
            f"{HSM_BACKEND_ENV}={BACKEND_PKCS11} AND {HSM_PKCS11_LIB_ENV}"
            f"=<module>; the backend alone raises "
            f"HSMBackendUnavailableError"),
    }
    t0 = time.perf_counter()

    def blocked(stage: str, error: str | None = None) -> dict:
        out["blocked_at"] = stage
        out["next_step"] = _NEXT_STEP[stage]
        if error:
            out["error"] = error
        out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        return out

    try:
        import PyKCS11
    except ImportError as exc:
        return blocked("package", f"ImportError: {exc}")
    out["pykcs11_installed"] = True
    out["pykcs11_version"] = getattr(PyKCS11, "__version__", None)

    if not lib_path:
        return blocked("lib_path")
    if not os.path.exists(lib_path):
        return blocked("lib_path", f"no such file: {lib_path!r}")

    try:
        lib = PyKCS11.PyKCS11Lib()
        lib.load(lib_path)
    except Exception as exc:                                # noqa: BLE001
        return blocked("lib_load", f"{type(exc).__name__}: {exc}")

    try:
        slots = list(lib.getSlotList(tokenPresent=True))
    except Exception as exc:                                # noqa: BLE001
        return blocked("slots", f"{type(exc).__name__}: {exc}")
    out["n_slots_with_token"] = len(slots)
    if not slots:
        return blocked("slots")

    labels = []
    for slot in slots:
        try:
            labels.append(lib.getTokenInfo(slot).label.strip())
        except Exception as exc:                            # noqa: BLE001
            labels.append(f"<unreadable: {type(exc).__name__}: {exc}>")
    out["labels_found"] = labels
    if token_label not in labels:
        return blocked("token_label")

    out["usable"] = True
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return out


def render(result: dict) -> str:
    """A human-readable verdict. The next step is always the last line."""
    lines = []
    if result["usable"]:
        lines.append(f"PKCS#11 token USABLE: label "
                     f"{result['token_label_wanted']!r} in "
                     f"{result['lib_path']}")
        lines.append(f"  slots with a token : {result['n_slots_with_token']}")
        lines.append(f"  labels found       : {result['labels_found']}")
        lines.append("  NOT authenticated — this probe never presents a PIN")
        lines.append(f"  arm it with        : "
                     f"setx {HSM_BACKEND_ENV} {BACKEND_PKCS11}  AND  "
                     f"setx {HSM_PKCS11_LIB_ENV} \"{result['lib_path']}\"")
        return "\n".join(lines)
    lines.append(f"PKCS#11 token NOT usable — blocked at "
                 f"{result['blocked_at']!r}")
    lines.append(f"  lib path           : {result['lib_path']}")
    lines.append(f"  PyKCS11 installed  : {result['pykcs11_installed']}")
    lines.append(f"  slots with a token : {result['n_slots_with_token']}")
    if result["labels_found"]:
        lines.append(f"  labels found       : {result['labels_found']}")
    if result["error"]:
        lines.append(f"  error              : {result['error']}")
    lines.append(f"  DO NOT arm {HSM_BACKEND_ENV} yet — armed with no token it "
                 f"is fail-closed by design: the gateway will not be ready.")
    lines.append(f"  next step          : {result['next_step']}")
    return "\n".join(lines)

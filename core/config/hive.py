"""Read a deployment flag's **promoted** value from the Windows registry hive.

WHY THIS EXISTS
===============
``setx`` writes the registry; it does **not** reach an already-running process.
That trap has fired live in this project: right after P4's promotion the flag
read ``user=[2]`` in the hive and ``proc=[]`` in the shell at the same instant
(``current_state.md``, P4 (f)). So ``os.environ`` answers a different question
from the one an operator asks:

    ``os.environ``  — what governs THIS process, right now  (``in_effect``)
    the hive        — what a NEW LOGON would resolve         (``promoted``)

Every P4.5 verification that mattered was run under an environment sourced from
the hive for exactly this reason, and it was done ad hoc in a shell each time.
This is that reader, in code, so a harness can **record** the promoted value
instead of **asserting** an expectation about it — which is finding F3.

Resolution order is a new logon's own: **Machine first, then User**, User
winning, because that is what ``CreateProcess`` merges. ``setx VAR ""``
**blanks rather than deletes**, so an empty string is treated as unset
throughout, matching every other reader in this repo.

Non-Windows hosts and a missing key are not errors: they return ``None``, the
same answer as "not promoted".
"""
from __future__ import annotations

_USER_KEY = "Environment"
_MACHINE_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"


def _read(root, subkey: str, name: str) -> str | None:
    try:
        import winreg
    except ImportError:                                   # pragma: no cover
        return None
    try:
        with winreg.OpenKey(root, subkey) as key:
            value, _ = winreg.QueryValueEx(key, name)
    except (FileNotFoundError, OSError):
        return None
    text = str(value)
    # setx VAR "" blanks rather than deletes. Empty is unset, everywhere.
    return text if text else None


def read_hive(name: str) -> str | None:
    """The value a **new logon** would resolve for ``name``, or ``None``.

    Machine scope then User scope, User winning — the merge order
    ``CreateProcess`` itself uses. Never consults ``os.environ``: the whole
    point is to answer a question the process block cannot.
    """
    try:
        import winreg
    except ImportError:                                   # pragma: no cover
        return None
    machine = _read(winreg.HKEY_LOCAL_MACHINE, _MACHINE_KEY, name)
    user = _read(winreg.HKEY_CURRENT_USER, _USER_KEY, name)
    return user if user is not None else machine


def read_hive_scopes(name: str) -> dict:
    """Both scopes plus the merged answer — for evidence, not for control flow.

    Reported separately because "the User hive has it and the Machine hive does
    not" is a different fact from "it is promoted", and a readiness document
    that conflates them cannot answer where a value came from.
    """
    try:
        import winreg
    except ImportError:                                   # pragma: no cover
        return {"machine": None, "user": None, "promoted": None,
                "available": False}
    return {
        "machine": _read(winreg.HKEY_LOCAL_MACHINE, _MACHINE_KEY, name),
        "user": _read(winreg.HKEY_CURRENT_USER, _USER_KEY, name),
        "promoted": read_hive(name),
        "available": True,
    }


def flag_state(name: str, env=None) -> dict:
    """``promoted`` (hive) and ``in_effect`` (process), each labelled.

    **Two values, never one.** F3's defect was a hardcoded ``promoted: false``;
    replacing it with a single ambiguous read would be the same class of error
    one layer down. They disagree legitimately — a process-scoped arm is
    ``in_effect`` without being ``promoted``, and that is precisely the
    distinction "nothing is promoted" rests on.
    """
    import os

    environ = os.environ if env is None else env
    in_effect = environ.get(name) or None
    promoted = read_hive(name)
    return {
        "flag": name,
        "promoted": promoted,
        "in_effect": in_effect,
        "agrees": promoted == in_effect,
        "source_of_in_effect": (
            "process (hive-promoted)" if promoted == in_effect and in_effect
            else "process only — ARMED FOR THIS RUN, NOT PROMOTED"
            if in_effect and not promoted
            else "promoted but NOT in this process block (the setx trap: "
                 "setx does not reach a running shell)"
            if promoted and not in_effect
            else "unset in both"),
    }

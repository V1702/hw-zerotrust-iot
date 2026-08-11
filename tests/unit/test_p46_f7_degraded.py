"""P4.6 / F7 — readiness names its degraded capabilities, and still does not lie.

THE DEFECT
==========
``python -m gateway --check`` disclosed everything an operator needed:
``hsm`` said ``emulated: true``, ``pki`` said ``is_development_root: true``,
``ai_model`` said ``alert_webhook_armed: false`` — a pager wired to nothing —
**and then said ``ready: true`` anyway.** A readiness check that says ready
while a channel is dead is the defect.

THE CONSTRAINT THAT DECIDED THE DESIGN
======================================
On THIS host the webhook is deliberately **held** (P4) and the HSM is
deliberately **emulated**. So ``ready`` must **not** start returning false
here — that would break the deployed configuration in order to fix a reporting
bug. The fix is therefore an explicit ``degraded`` list beside ``ready``, and
hard gating only under an opt-in strict mode.

"Default behaviour byte-identical" cannot mean the JSON bytes — the degraded
list is itself an addition to the output. It means the **verdict**, the
**exit code** and the **gating behaviour** are unchanged by default, and both
directions are pinned below: degraded entries present with ``ready: true``, and
strict mode flipping it.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def core_all_degraded():
    """The three degraded conditions this host actually reports."""
    return [
        {"name": "hsm", "ok": True, "emulated": True, "detail": "emulated"},
        {"name": "ai_model", "ok": True, "alert_webhook_armed": False},
        {"name": "pki", "ok": True, "is_development_root": True},
    ]


@pytest.fixture
def core_clean(monkeypatch):
    """A host with NOTHING degraded.

    P4.7 / F12 tightened what that means for alert delivery: ``core`` carries
    only ``alert_webhook_armed``, which reflects ZT_ALERT_WEBHOOK_URL alone,
    and a URL with no channel routing to it delivers nothing. So a genuinely
    healthy host arms BOTH variables, and this fixture now says so. The
    assertions that consume it are unchanged — it was the SCENARIO that
    described a half-armed pager as healthy, which is the defect F12 fixed.
    """
    monkeypatch.setenv("ZT_ALERT_CHANNELS", "webhook")
    return [
        {"name": "hsm", "ok": True, "emulated": False},
        {"name": "ai_model", "ok": True, "alert_webhook_armed": True},
        {"name": "pki", "ok": True, "is_development_root": False},
    ]


# --------------------------------------------------------------------------- #
# The list itself
# --------------------------------------------------------------------------- #
def test_each_degraded_entry_names_the_capability_AND_why(core_all_degraded):
    from gateway.startup import degraded_capabilities

    entries = degraded_capabilities(core_all_degraded)
    assert len(entries) == 3
    for e in entries:
        assert e["capability"] and e["why"], e
        assert e["why"] != e["capability"], (
            "a 'why' that restates the capability explains nothing")

    caps = {e["capability"] for e in entries}
    assert caps == {"root of trust", "alert delivery", "PKI trust anchor"}


def test_the_dead_pager_is_named_as_reaching_NOBODY(core_all_degraded):
    """The entry that matters most: alerting is the capability whose failure
    is invisible until it is needed."""
    from gateway.startup import degraded_capabilities

    entry = next(e for e in degraded_capabilities(core_all_degraded)
                 if e["capability"] == "alert delivery")
    assert "nobody" in entry["why"].lower()
    # Both variables, or neither -- one alone delivers nothing (P3).
    assert "ZT_ALERT_WEBHOOK_URL" in entry["detail"]
    assert "ZT_ALERT_CHANNELS" in entry["detail"]


def test_a_healthy_host_reports_NO_degraded_capabilities(core_clean):
    """The list must be able to be empty, or it is decoration."""
    from gateway.startup import degraded_capabilities

    assert degraded_capabilities(core_clean) == []


def test_an_expiring_certificate_is_a_degraded_capability(core_clean):
    """check_pki() keeps ok: true and warns. That warning belongs where an
    operator will see it, not only in a sub-field of a passing check."""
    from gateway.startup import degraded_capabilities

    core = [dict(c) for c in core_clean]
    pki = next(c for c in core if c["name"] == "pki")
    pki["warning"] = "expiring: gateway_leaf/gateway.ztiot.local in 12d"

    entries = degraded_capabilities(core)
    assert [e["capability"] for e in entries] == ["PKI validity window"]
    assert "12d" in entries[0]["why"]


# --------------------------------------------------------------------------- #
# The verdict — pinned in BOTH directions
# --------------------------------------------------------------------------- #
def test_DEFAULT_ready_stays_true_with_degraded_entries_present(monkeypatch):
    """The deployed host's behaviour, unchanged. This is the direction that
    protects the deployed configuration from being broken by a reporting fix."""
    from gateway import startup

    monkeypatch.delenv(startup.READY_STRICT_VAR, raising=False)
    report = startup.readiness_report()

    assert report["ready"] is True
    assert report["ready_strict"] is False
    assert report["degraded"], (
        "this host IS degraded — webhook held, HSM emulated, dev root — and a "
        "run where the list is empty is not testing anything")


def test_STRICT_mode_flips_the_verdict_on_the_SAME_host(monkeypatch):
    from gateway import startup

    monkeypatch.setenv(startup.READY_STRICT_VAR, "1")
    report = startup.readiness_report()

    assert report["ready_strict"] is True
    assert report["degraded"]
    assert report["ready"] is False


def test_strict_mode_is_OFF_unless_explicitly_set_to_1(monkeypatch):
    """Opt-in means opt-in: no truthy-string surprises."""
    from gateway import startup

    for value in ("", "0", "false", "yes", "2"):
        monkeypatch.setenv(startup.READY_STRICT_VAR, value)
        assert startup.readiness_report()["ready_strict"] is False, value


def test_strict_mode_NAMES_the_degraded_capability_not_unknown(monkeypatch):
    """Every check passed and the verdict is false; "failing checks: unknown"
    would be F7 reappearing inside its own fix."""
    from gateway.__main__ import failing_checks

    report = {"core": [{"name": "hsm", "ok": True}], "services": [],
              "require_services": False, "ready_strict": True,
              "degraded": [{"capability": "alert delivery", "why": "held"}]}
    assert failing_checks(report) == ["degraded:alert delivery"]


def test_default_mode_does_not_name_degraded_capabilities_as_failures():
    from gateway.__main__ import failing_checks

    report = {"core": [{"name": "hsm", "ok": True}], "services": [],
              "require_services": False, "ready_strict": False,
              "degraded": [{"capability": "alert delivery", "why": "held"}]}
    assert failing_checks(report) == []


def test_the_payload_tells_the_reader_to_read_the_LIST_not_the_boolean(
        monkeypatch):
    """P5's instruction, in the artefact rather than only in a result doc."""
    from gateway import startup

    monkeypatch.delenv(startup.READY_STRICT_VAR, raising=False)
    how = startup.readiness_report()["HOW_TO_READ_READY"]
    assert "DEGRADED LIST" in how and "NOT THE BOOLEAN" in how

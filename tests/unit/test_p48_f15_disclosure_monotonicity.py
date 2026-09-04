"""P4.8 / F15 + F13 — the readiness disclosure must get LOUDER, never quieter.

F12 (P4.7) fixed one instance of this: arming ``ZT_ALERT_WEBHOOK_URL`` alone
DELETED the "alert delivery" entry while delivery still reached nobody. F15 is
the same defect at whole-configuration scale, and it was measured:

    baseline              degraded = [root of trust, alert delivery, PKI anchor]
    ZT_HSM_BACKEND only   degraded = [alert delivery, PKI anchor]   ready: FALSE
    ALL_ON                degraded = [PKI anchor]                   ready: FALSE

The configuration got strictly worse and the disclosure got SHORTER.

TWO DIFFERENT CAUSES, AND ONLY ONE IS A BUG
-------------------------------------------
1. **The bug.** ``ZT_HSM_BACKEND=pkcs11`` on a host with no token makes
   ``check_hsm()`` return ``ok: False`` with ``emulated: False``. The "root of
   trust" branch keys on ``emulated``, so the capability going from DEGRADED to
   BROKEN made it VANISH. Fixed: a core check with ``ok is False`` is now
   disclosed as ``severity: broken``.

2. **Not a bug.** ALL_ON also arms ``ZT_ALERT_WEBHOOK_URL`` *and*
   ``ZT_ALERT_CHANNELS=webhook``, so "alert delivery" leaves the list because
   delivery is genuinely armed. That is the disclosure working.

WHY THE OBVIOUS INVARIANT IS THE WRONG ONE
------------------------------------------
"The degraded list never shrinks as flags are added" is the natural way to
state F15, and P48_PLAN.md proposed exactly that. **It is false**, and cause 2
is the counter-example: a shrink caused by a genuine repair is correct
behaviour, and a test asserting otherwise would forbid ever fixing anything.

The invariant is over **(capability, health)** pairs, not over capability
names:

    A capability's DISCLOSED health may never be better than its TRUE health.

which is checked below against each scenario's own ``core`` output rather than
against a hardcoded expected list. It discriminates the two cases
automatically: alert delivery leaving on ALL_ON passes (its true health
improved), root of trust vanishing fails (its true health worsened while its
disclosure improved).
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from gateway.startup import degraded_capabilities  # noqa: E402

#: The three core checks and the capability each one speaks for. Kept in step
#: with the broken-disclosure block in ``degraded_capabilities``.
CORE_CAPABILITY = {"hsm": "root of trust",
                   "ai_model": "AI detection",
                   "pki": "PKI trust anchor"}


def _disclosed(core):
    """{capability: worst disclosed severity} for a given core list."""
    rank = {"degraded": 1, "broken": 2}
    worst: dict = {}
    for e in degraded_capabilities(core):
        cap, sev = e["capability"], e.get("severity", "degraded")
        if rank[sev] >= rank.get(worst.get(cap, ""), 0):
            worst[cap] = sev
    return worst


# --------------------------------------------------------------------------- #
# 1. The bug itself, pinned at the exact configuration that exposed it.
# --------------------------------------------------------------------------- #
def test_a_failed_hsm_is_still_disclosed_and_not_silently_dropped():
    """THE F15 REGRESSION. ``emulated: False`` + ``ok: False`` is the
    ZT_HSM_BACKEND=pkcs11 configuration; before the fix it disclosed NOTHING
    about the root of trust."""
    core = [{"name": "hsm", "ok": False, "emulated": False,
             "backend": "pkcs11", "detail": "no PKCS#11 token"},
            {"name": "ai_model", "ok": True},
            {"name": "pki", "ok": True}]
    disclosed = _disclosed(core)
    assert disclosed.get("root of trust") == "broken", (
        "a root of trust that FAILED to come up must be disclosed as broken; "
        "before F15 it vanished from the list entirely because the only "
        "branch that mentioned it keyed on `emulated`")


def test_the_disclosure_does_not_shrink_between_baseline_and_all_on():
    """The measured pair, stated as (capability, health) rather than length.

    Baseline discloses root of trust as *degraded* (emulated HSM). ALL_ON's
    HSM is strictly worse, so its disclosure must be strictly LOUDER, never
    absent.
    """
    baseline = [{"name": "hsm", "ok": True, "emulated": True},
                {"name": "ai_model", "ok": True},
                {"name": "pki", "ok": True, "is_development_root": True}]
    all_on = [{"name": "hsm", "ok": False, "emulated": False,
               "backend": "pkcs11", "detail": "no PKCS#11 token"},
              {"name": "ai_model", "ok": True},
              {"name": "pki", "ok": True, "is_development_root": True}]

    rank = {"degraded": 1, "broken": 2}
    before, after = _disclosed(baseline), _disclosed(all_on)
    assert before.get("root of trust") == "degraded"
    assert rank[after["root of trust"]] > rank[before["root of trust"]], (
        "arming ZT_HSM_BACKEND made the root of trust strictly less healthy, "
        "so the disclosure must get strictly louder")


# --------------------------------------------------------------------------- #
# 2. The invariant, over every combination rather than the one pair.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("hsm_ok", [True, False])
@pytest.mark.parametrize("ai_ok", [True, False])
@pytest.mark.parametrize("pki_ok", [True, False])
def test_a_failed_core_check_is_ALWAYS_disclosed(hsm_ok, ai_ok, pki_ok):
    """THE INVARIANT. Disclosed health may never be better than true health.

    Exhaustive over the 8 combinations of core-check outcomes, because F15 was
    a single unconsidered combination and counting entries is what missed it.
    """
    core = [{"name": "hsm", "ok": hsm_ok, "emulated": False},
            {"name": "ai_model", "ok": ai_ok},
            {"name": "pki", "ok": pki_ok}]
    disclosed = _disclosed(core)
    for entry in core:
        if entry["ok"] is False:
            cap = CORE_CAPABILITY[entry["name"]]
            assert disclosed.get(cap) == "broken", (
                f"{entry['name']} failed its check but {cap!r} was disclosed "
                f"as {disclosed.get(cap)!r} — a broken capability that is not "
                f"disclosed as broken is F15 exactly")


def test_every_entry_carries_a_severity():
    """Without it the invariant above cannot be evaluated by a reader or a
    monitor, and 'degraded' silently becomes the only vocabulary again."""
    core = [{"name": "hsm", "ok": True, "emulated": True},
            {"name": "ai_model", "ok": False},
            {"name": "pki", "ok": True, "is_development_root": True,
             "warning": "expiring: gateway_leaf in 3d"}]
    entries = degraded_capabilities(core)
    assert entries, "sanity: this configuration must disclose something"
    for e in entries:
        assert e.get("severity") in {"degraded", "broken"}, e


def test_a_check_missing_the_ok_key_is_not_reported_as_broken():
    """``ok is False``, not ``not ok``. A check that omits the key is a
    DIFFERENT defect, and quietly relabelling it as a broken capability would
    put a fault in the operator's list that nobody can act on."""
    core = [{"name": "hsm", "emulated": True},
            {"name": "ai_model"},
            {"name": "pki"}]
    assert not any(e.get("severity") == "broken"
                   for e in degraded_capabilities(core))


# --------------------------------------------------------------------------- #
# 3. F13 — the RAW front-end, and the undecidability that is the real finding.
# --------------------------------------------------------------------------- #
def test_an_active_raw_frontend_is_disclosed():
    """F13. A correct ZT_RAW_FRONTEND gave ready: true, exit 0, and readiness
    never mentioned the front-end — while LIVE benign collapsed to 0/24."""
    core = [{"name": "hsm", "ok": True},
            {"name": "ai_model", "ok": True, "raw_frontend_active": True,
             "raw_frontend": "vlsi/calib/board_A.json",
             "raw_frontend_source": "registry",
             "raw_frontend_serial": "210292B578F2A"},
            {"name": "pki", "ok": True}]
    entry = next(e for e in degraded_capabilities(core)
                 if e["capability"] == "trace domain")
    # It must describe WHAT IT IS, not pass judgement on whether it is good.
    assert "per-board calibration" in entry["why"]
    assert "210292B578F2A" in entry["detail"]


def test_an_inactive_raw_frontend_discloses_nothing():
    """The default, synthetic case is NOT degraded, and saying so would make
    the list cry wolf on every host that has never seen a board. This is also
    what keeps the F13 entry monotone: it can only ever be ADDED by arming."""
    core = [{"name": "hsm", "ok": True},
            {"name": "ai_model", "ok": True, "raw_frontend_active": False},
            {"name": "pki", "ok": True}]
    assert not any(e["capability"] == "trace domain"
                   for e in degraded_capabilities(core))


def test_the_undecidability_is_recorded_where_an_operator_will_find_it():
    """THE ACTUAL F13 FINDING, and it belongs in the shipped detail string.

    The dangerous state is a BOARD host with the front-end OFF (benign FP 1.0),
    and readiness CANNOT detect it: ZT_BOARD_SERIAL is the only available hint
    and it is not a discriminator, because setting it already arms the
    front-end via the registry. If someone later deletes this caveat believing
    the definition was settled, this test is what should object.
    """
    core = [{"name": "hsm", "ok": True},
            {"name": "ai_model", "ok": True, "raw_frontend_active": True,
             "raw_frontend": "vlsi/calib/board_A.json"},
            {"name": "pki", "ok": True}]
    detail = next(e for e in degraded_capabilities(core)
                  if e["capability"] == "trace domain")["detail"]
    assert "CANNOT tell a board host from a synthetic one" in detail

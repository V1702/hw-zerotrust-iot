"""Alert DISPATCH policy — who gets paged, never what the device is served (§7 route A).

WHY THIS EXISTS
===============
``MonitoringPipeline.process_trace`` dispatches on::

    if prediction["is_attack"] or win:      # monitoring_pipeline.py:167

so ``ZT_WINDOW_ALERT=10:3`` is an **OR-term, never a gate**. Campaign consensus
can only ever *add* a reason to alert; it can never withhold one. That is why the
live-traffic run recorded ``window_alerts_10_3 = 0`` **and** five per-window
alerts on the very same 775 windows (4 CRITICAL FAULT + 1 HIGH DPA, 3 surviving
the 60 s dedup) — the two rungs are not alternatives as deployed, one is a
superset of the other.

    ZT_ALERT_POLICY="consensus"   # dispatch only when the sliding window agrees
    ZT_ALERT_POLICY=             # <-- UNSET IS THE DEFAULT AND THE ROLLBACK

**Unset is byte-identical to the pre-§7 behaviour.** This module changes nothing
about inference, features, thresholds, the triage band, or ``decide()``: under
either policy the device is served exactly the same verdict. The only thing that
moves is whether an alert object is dispatched to a channel.

WHAT ``consensus`` COSTS, STATED HERE SO IT IS NOT DISCOVERED IN PRODUCTION
--------------------------------------------------------------------------
``consensus`` requires ``ZT_WINDOW_ALERT`` to be armed, and it withholds the page
until the consensus rung fires — so a **single-window** attack raises no alert at
all, and a real campaign is paged **later** than it is under ``any``. A deployment
that sees one window per device would be silent under this policy. Resolution
raises when the policy is armed without a window rung rather than degrading to
``any``, because a guardrail that quietly does the opposite of what it says is the
exact failure ``window_alert.py`` was written to end.

NOT PROMOTED. Default OFF. Selecting a policy — or a rung — is a deployment
decision, not this module's.
"""
from __future__ import annotations

import os

ENV_VAR = "ZT_ALERT_POLICY"

#: Dispatch on every attack-predicted window OR a consensus fire. The deployed
#: behaviour, and what unset resolves to.
POLICY_ANY = "any"
#: Dispatch only on a consensus fire; a lone attack window is not paged.
POLICY_CONSENSUS = "consensus"

VALID_POLICIES = (POLICY_ANY, POLICY_CONSENSUS)


class AlertPolicyError(ValueError):
    """``ZT_ALERT_POLICY`` is unparseable, or armed without a window rung."""


def parse_alert_policy(value: str | None) -> str | None:
    """``"any"``/``"consensus"`` -> the policy; empty/None -> ``None`` (= ``any``).

    Raises :class:`AlertPolicyError` on anything else. Callers that must not
    raise use :func:`alert_policy_status`.
    """
    if value is None:
        return None
    text = value.strip().lower()
    if not text:
        return None
    if text not in VALID_POLICIES:
        raise AlertPolicyError(
            f"{ENV_VAR}={value!r} is not a policy; expected one of "
            f"{', '.join(VALID_POLICIES)}")
    return text


def default_alert_policy() -> str | None:
    """Resolved policy from ``ZT_ALERT_POLICY``, or ``None`` when unset."""
    return parse_alert_policy(os.environ.get(ENV_VAR))


def should_dispatch(policy: str | None, is_attack: bool, window_alert: bool) -> bool:
    """The one place the dispatch rule lives.

    ``None``/``any`` reproduces ``is_attack or window_alert`` exactly — the
    committed expression at ``monitoring_pipeline.py:167``.
    """
    if policy == POLICY_CONSENSUS:
        return bool(window_alert)
    return bool(is_attack) or bool(window_alert)


def alert_policy_status() -> dict:
    """Resolved policy for readiness reports. Never raises.

    An operator must be able to SEE that pages are being withheld. A policy that
    suppresses alerts and does not say so in readiness is worse than no policy.
    """
    raw = os.environ.get(ENV_VAR)
    status = {"alert_policy": (raw.strip() or None) if raw else None,
              "alert_policy_active": False,
              "alert_policy_error": None}
    if status["alert_policy"] is None:
        return status
    try:
        resolved = parse_alert_policy(raw)
    except AlertPolicyError as exc:
        status["alert_policy_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        return status
    status["alert_policy"] = resolved
    status["alert_policy_active"] = resolved == POLICY_CONSENSUS
    return status

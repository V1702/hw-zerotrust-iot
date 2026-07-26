"""Sliding-window (campaign-level) alerting as a deployment flag (Workstream C2.1).

``InferenceEngine.enable_sliding_window`` has existed since Phase 7, but until
now it was called from exactly three places — ``evaluate_robustness.py``,
``evaluate_ood.py`` and one unit test — all OFFLINE. The live path
(``MonitoringPipeline``) never called it, so ``self._window`` stayed ``None``
and the ``window_alert`` read in ``monitoring_pipeline.py`` was permanently
``False``: **the deployed system was single-trace only.**

That matters because every campaign-level mitigation the red-team evaluation
leans on is a sliding-window result. The worst single-trace number on record is
``stochastic_markov_glitch`` at open-set recall 0.8567 (14.33% missed, 7.33%
missed *confidently*, ``models/robustness/reports/robustness_v6_novel_battery.json``);
in bag mode the same cohort is caught 50/50. A guardrail that exists only in an
evaluation script is not a guardrail.

    ZT_WINDOW_ALERT="10:3"   # alert when >= 3 of the last 10 inferences are attacks
    ZT_WINDOW_ALERT=         # <-- UNSET IS THE DEFAULT AND THE ROLLBACK

Unset is byte-identical to the pre-C2.1 behaviour: nothing calls
``enable_sliding_window``, ``_window`` stays ``None``, ``window_alert`` stays
``False``. Rollback is one line: unset the variable.

Malformed values RAISE at resolution time rather than silently degrading to
single-trace mode — a mistyped guardrail that quietly does nothing is the exact
failure this module was written to end. ``window_alert_status()`` is the one
non-raising view, because a readiness report must be able to *report* a broken
configuration instead of dying on it.

This is a detection-policy flag, not model adaptation: it changes when an alert
is raised from a sequence of predictions, never a prediction itself. No weights,
no features, no thresholds inside the model are touched.
"""
from __future__ import annotations

import os

#: Values used by the offline campaign harnesses (``evaluate_robustness.py:318``,
#: ``evaluate_ood.py:145``). ``ZT_WINDOW_ALERT=10:3`` reproduces them in the live path.
HARNESS_WINDOW_SIZE = 10
HARNESS_THRESHOLD = 3

ENV_VAR = "ZT_WINDOW_ALERT"


def parse_window_alert(value: str | None) -> tuple[int, int] | None:
    """``"<size>:<threshold>"`` -> ``(size, threshold)``; empty/None -> ``None``.

    Raises ``ValueError`` on anything else. Callers that must not raise use
    :func:`window_alert_status`.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(
            f"{ENV_VAR}={value!r} is malformed; expected '<size>:<threshold>' "
            f"(e.g. '{HARNESS_WINDOW_SIZE}:{HARNESS_THRESHOLD}')")
    try:
        size, threshold = int(parts[0]), int(parts[1])
    except ValueError:
        raise ValueError(
            f"{ENV_VAR}={value!r} is malformed; size and threshold must be "
            f"integers (e.g. '{HARNESS_WINDOW_SIZE}:{HARNESS_THRESHOLD}')") from None
    if size < 1:
        raise ValueError(f"{ENV_VAR}={value!r}: window size must be >= 1")
    if threshold < 1:
        raise ValueError(f"{ENV_VAR}={value!r}: threshold must be >= 1")
    if threshold > size:
        # Would be unreachable-by-construction: a permanently silent guardrail.
        raise ValueError(
            f"{ENV_VAR}={value!r}: threshold {threshold} exceeds window size "
            f"{size}, so the alert could never fire")
    return size, threshold


def default_window_alert() -> tuple[int, int] | None:
    """Resolved ``(size, threshold)`` from ``ZT_WINDOW_ALERT``, or ``None`` when unset."""
    return parse_window_alert(os.environ.get(ENV_VAR))


def window_alert_status() -> dict:
    """Resolved sliding-window configuration, for readiness reports. Never raises.

    Reported by ``core.model_registry.describe()`` alongside ``ZT_MODEL_VERSION``
    and ``ZT_RAW_FRONTEND`` for the same reason as B7: an operator must be able
    to SEE which guardrails are armed, not infer them. ``window_alert_error`` is
    non-None when the variable is set but unparseable — configured-but-broken is
    a readiness failure, not a silent fallback to single-trace mode.
    """
    raw = os.environ.get(ENV_VAR)
    status = {"window_alert": (raw.strip() or None) if raw else None,
              "window_alert_active": False,
              "window_alert_error": None}
    if status["window_alert"] is None:
        return status
    try:
        resolved = parse_window_alert(raw)
    except ValueError as exc:
        status["window_alert_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        return status
    status["window_alert_active"] = True
    status["window_alert_size"], status["window_alert_threshold"] = resolved
    return status

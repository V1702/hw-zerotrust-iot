"""Warm-up exclusion as a deployment flag (P2b, building P2's C1).

WHAT THIS IS, AND WHAT IT IS NOT
================================
P2 measured the REAL-silicon benign false-positive rate at n = 94 captures and
pre-registered one intervention, **C1 — drop windows 0 and 1 of every capture**.
It cleared its bar by a wide margin (``b = 12``, ``a = 0``, exact McNemar
``p = 0.000488`` against ``b >= 7``, fixed in ``P2_PLAN.md`` commit ``3aab6fd``
before the first new capture existed), taking the REAL benign FP rate from
``14/2914 = 0.480 %`` to ``2/2726 = 0.073 %`` window-level and ``12.77 %`` to
``2.13 %`` capture-level. This module is C1 **built**. It is not C1 re-tested.

**The mechanism is narrow and that is the point.** All 12 removed windows sit at
``w = 0`` and all 12 are class DPA: this deletes **one power-up transient**, not
false positives in general. The two survivors are both FAULT and both
mid-capture (``run186`` w29, ``run49`` w16) and **no warm-up rule reaches them**.
Do not describe this flag as a general FP reduction.

    ZT_WARMUP_EXCLUDE=2      # withhold adjudication of the first 2 windows
    ZT_WARMUP_EXCLUDE=       # <-- UNSET IS THE DEFAULT AND THE ROLLBACK

n = 2 IS THE ONLY VALUE WITH EVIDENCE
-------------------------------------
The count is exposed rather than hardcoded because a hidden constant is worse
engineering, but it is **fenced**: C1 was selected *and* tested on the same
94-capture corpus, so any other ``n`` is an **unmeasured variant**, and scoring
one on those same 94 captures would be post-hoc selection on the data that
already picked the winner. :func:`parse_warmup_exclude` therefore accepts any
``n >= 1`` but the module logs loudly on ``n != 2``, and the offline re-score
(``models/robustness/p2b_warmup_rescore.py``) hard-refuses to score it.

SUPPRESS AFTER INFERENCE — NEVER DROP BEFORE
--------------------------------------------
Inference costs 1.8 ms/window, which is free at this cadence, so a withheld
window is **still inferred and still recorded**; only its *verdict* is withheld
(``is_attack`` forced ``False``, ``decision`` forced ``allow``, raw class and
confidence kept alongside under ``adjudicated=False``). Dropping before
inference would destroy the evidence an operator needs. Judged for an
**UNATTENDED** deployment that is the whole argument: nobody is watching to
absorb a false alarm, and equally nobody is watching to notice a blind spot, so
the blind window must be able to say what it saw.

THE CONSENSUS DEQUE SEES A WITHHELD WINDOW AS **ABSENT**, NOT AS BENIGN
-----------------------------------------------------------------------
They are not the same thing. Benign-filling would *assert* a benign adjudication
that was never made; absent says only "no verdict was formed", which is true.

Under the deployed ``10:3`` rung the two are **behaviourally identical**, and
that is provable rather than assumed: the threshold is an absolute count
(``sum(deque) >= threshold``), fake-benign entries never contribute to it, and
once more than ``size - n`` real windows have been served the fakes have been
evicted — so the attack count is the same at every step. They diverge only under
a **fractional** rule. Absent is chosen because it is the honest semantics and
costs nothing today.

That choice is what forces the suppression **inside the engine**:
``InferenceEngine._build_prediction`` appends to the deque, so by the time
``MonitoringPipeline`` sees a prediction it is already too late to be absent.

THE COST, WHICH IS NOT OPTIONAL TO REPORT
------------------------------------------
``n = 2`` blinds **45.9 ms per capture** (2 of 31 windows at the harness cadence
of 711.6 ms/capture — the same constant P2 derived it from). §7 measured that a
detection needs ``k >= 3`` windows to page under the deployed 10:3 consensus, so
an attack whose evidence starts at window 0 and persists pages **two windows
late**, and an attack exactly three windows long starting at window 0 **never
pages at all**. That hole is real and is stated as one.

INERT UNTIL A CAPTURE BOUNDARY IS SIGNALLED
--------------------------------------------
Warm-up is a *capture* phenomenon — one BTNU press is one power-up transient —
so this flag keys on ``MonitoringPipeline.begin_capture()`` and does nothing at
all until a boundary is signalled. That makes armed-but-unwired **inert rather
than wrong**, but inert-without-a-producer is exactly the ``enqueue()`` defect
§4.8 already paid for, so ``warmup_captures_seen`` is carried in the pipeline
stats: **0 while armed means nobody is signalling boundaries**, and it is
visible instead of inferred.

This is a detection-policy flag, not model adaptation: it changes whether a
prediction is *adjudicated*, never the prediction. No weights, no features, no
threshold inside the model is touched.
"""
from __future__ import annotations

import os

ENV_VAR = "ZT_WARMUP_EXCLUDE"

#: Make the blind spot AUDIBLE (red-team 2026-09-04, NV-4). The suppressed
#: detections were already counted (``warmup_suppressed_detections``) and
#: already logged at WARNING -- but under ``ZT_ALERT_POLICY=consensus`` they can
#: never page, and the red-team showed the blind fraction is ``2 /
#: windows-per-capture``, i.e. an adversary who can shorten the capture cadence
#: raises it arbitrarily (67% of observation time at 3 windows/capture, with the
#: raw detector still seeing 618 of 618 windows). Counting a thing nobody is
#: paged about is how the §4.8 ``enqueue()`` defect happened.
#:
#:     ZT_WARMUP_ALERT="3"   # page once 3 detections have been swallowed
#:     ZT_WARMUP_ALERT=      # <-- UNSET IS THE DEFAULT AND THE ROLLBACK
#:
#: It pages ONCE per device, on the crossing, through the ordinary alerter path.
#: A blind spot is a standing condition, not a per-window event, so repeating
#: the page every window would be noise rather than information.
ALERT_ENV_VAR = "ZT_WARMUP_ALERT"

#: P2_PLAN.md §3.2 / P2_FP_ACCURACY_RESULT.md §4. The ONLY value with evidence.
C1_WINDOWS = 2

#: Harness cadence: 711.6 ms per capture over 31 windows (QUEUE_VOLUME_RESULT.md,
#: derived from the committed RTL). Used only to report the blind time.
CAPTURE_MS = 711.6
WINDOWS_PER_CAPTURE = 31


def blind_ms(n: int) -> float:
    """Milliseconds per capture left unadjudicated by an exclusion of ``n`` windows."""
    return round(n * CAPTURE_MS / WINDOWS_PER_CAPTURE, 1)


def parse_warmup_exclude(value: str | None) -> int | None:
    """``"<n>"`` -> ``n``; empty/None -> ``None`` (the default, = OFF).

    Raises ``ValueError`` on anything else. Callers that must not raise use
    :func:`warmup_exclude_status`.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        n = int(text)
    except ValueError:
        raise ValueError(
            f"{ENV_VAR}={value!r} is malformed; expected an integer count of "
            f"leading windows (the evidenced value is '{C1_WINDOWS}')") from None
    if n < 1:
        # A zero/negative exclusion is an armed guardrail that excludes nothing:
        # the "configured but silently inert" failure this project has paid for.
        raise ValueError(
            f"{ENV_VAR}={value!r}: the count must be >= 1; unset the variable "
            f"instead of arming an exclusion that excludes nothing")
    if n >= WINDOWS_PER_CAPTURE:
        raise ValueError(
            f"{ENV_VAR}={value!r}: excluding {n} of {WINDOWS_PER_CAPTURE} "
            f"windows would blind an entire capture")
    return n


def parse_warmup_alert(value: str | None) -> int | None:
    """``"<k>"`` -> k; empty/None -> None. Raises on anything else."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        k = int(text)
    except ValueError:
        raise ValueError(
            f"{ALERT_ENV_VAR}={value!r} is malformed; expected an integer "
            f"count of swallowed detections (e.g. '3')") from None
    if k < 1:
        raise ValueError(f"{ALERT_ENV_VAR}={value!r}: the count must be >= 1")
    return k


def default_warmup_alert() -> int | None:
    """Resolved threshold from ``ZT_WARMUP_ALERT``, or None when unset."""
    return parse_warmup_alert(os.environ.get(ALERT_ENV_VAR))


def warmup_alert_status() -> dict:
    """Resolved warm-up alert configuration, for readiness. Never raises."""
    raw = os.environ.get(ALERT_ENV_VAR)
    status = {"warmup_alert": (raw.strip() or None) if raw else None,
              "warmup_alert_active": False, "warmup_alert_error": None}
    if status["warmup_alert"] is None:
        return status
    try:
        k = parse_warmup_alert(raw)
    except ValueError as exc:
        status["warmup_alert_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        return status
    status["warmup_alert_active"] = True
    status["warmup_alert_threshold"] = k
    return status


def default_warmup_exclude() -> int | None:
    """Resolved count from ``ZT_WARMUP_EXCLUDE``, or ``None`` when unset."""
    return parse_warmup_exclude(os.environ.get(ENV_VAR))


def is_evidenced(n: int) -> bool:
    """``True`` only for the pre-registered C1 value.

    Kept as a function so the fence has exactly one definition: the module log,
    the readiness report and the offline re-score all ask the same question.
    """
    return n == C1_WINDOWS


def unevidenced_warning(n: int) -> str:
    """The text used wherever an unmeasured count must be called out."""
    return (
        f"{ENV_VAR}={n} is NOT the pre-registered C1 value ({C1_WINDOWS}). C1 was "
        f"selected AND tested on the same 94-capture corpus, so no other count "
        f"has evidence and none can be measured on that corpus without post-hoc "
        f"selection. Treat n={n} as an UNMEASURED VARIANT.")


def warmup_exclude_status() -> dict:
    """Resolved warm-up configuration, for readiness reports. Never raises.

    Reported by ``core.model_registry.describe()`` alongside the other
    deployment flags, for the same reason: an operator must be able to SEE that
    the first windows of every capture are unadjudicated, not infer it.
    ``warmup_exclude_error`` is non-None when the variable is set but
    unparseable — configured-but-broken is a readiness failure, not a silent
    fallback to adjudicating everything.
    """
    raw = os.environ.get(ENV_VAR)
    status = {"warmup_exclude": (raw.strip() or None) if raw else None,
              "warmup_exclude_active": False,
              "warmup_exclude_error": None}
    if status["warmup_exclude"] is None:
        return status
    try:
        n = parse_warmup_exclude(raw)
    except ValueError as exc:
        status["warmup_exclude_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        return status
    status["warmup_exclude_active"] = True
    status["warmup_exclude_windows"] = n
    status["warmup_exclude_blind_ms_per_capture"] = blind_ms(n)
    status["warmup_exclude_is_evidenced"] = is_evidenced(n)
    if not is_evidenced(n):
        status["warmup_exclude_warning"] = unevidenced_warning(n)
    return status

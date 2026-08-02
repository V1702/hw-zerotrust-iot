"""Persist quarantined predictions to the adjudication queue (FUTURE_WORK §4.8 L1).

THE GAP THIS CLOSES
-------------------
§4 shipped the whole triage apparatus except the part that writes to it.
``gateway/db/quarantine_queue.enqueue()`` had **no production caller** — the only
callers in the repository were three test modules — and
``MonitoringPipeline.process_trace()`` read ``is_attack`` and ``window_alert``
but never inspected ``prediction["decision"]``. T3 shipped the table, T4 the
read endpoints, T5 the UI; nobody wired the writer.

So arming ``ZT_TRIAGE_BAND`` alone quarantines traces in the *decision* and
persists **nothing**. A live board run would have produced an empty dashboard,
which reads as "the band never fired on real silicon" when the truth is
"nothing writes rows". This is the same class of defect as C2.1's: a guardrail
that exists only in an evaluation script is not a guardrail, and a queue with no
producer is not a queue.

    ZT_TRIAGE_PERSIST=1     # write quarantined predictions to quarantine_queue
    ZT_TRIAGE_PERSIST=      # <-- UNSET IS THE DEFAULT AND THE ROLLBACK

WHY IT IS A SEPARATE FLAG FROM ``ZT_TRIAGE_BAND``
-------------------------------------------------
Two different decisions with two different blast radii, so they roll back
independently (invariant I5):

* ``ZT_TRIAGE_BAND`` changes how a prediction is **routed** — a serving-path
  behaviour change.
* ``ZT_TRIAGE_PERSIST`` changes what is **recorded** — it writes the 88-dim
  feature vector and the full probability distribution of real device traffic to
  a database. That is the §4.4 payout (persist the decision and it is an audit
  log; persist the features and it is training data) and it is also a data
  retention decision that an operator must be able to make, see, and revoke on
  its own.

Persisting with the band unset is not an error but it *is* inert: nothing is
ever quarantined, so nothing is ever written. ``triage_persist_status()``
reports that as ``triage_persist_inert``, because a flag that looks armed and
quietly does nothing is the exact failure ``ZT_WINDOW_ALERT`` and
``ZT_TRIAGE_BAND`` both refuse to allow.

WHAT THIS IS NOT
----------------
Not a decision path. The queue is an **audit** path: a write failure must never
break serving, so the call site logs and continues. Adjudication is asynchronous
always — inference is ~1.8 ms and no human is in that loop. Nothing here touches
weights, features, thresholds, or ``is_attack``.
"""
from __future__ import annotations

import os

ENV_VAR = "ZT_TRIAGE_PERSIST"

#: Accepted spellings. Anything else raises rather than degrading to "off" — a
#: mistyped retention flag that silently discards evidence is worse than a crash.
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def parse_triage_persist(value: str | None) -> bool:
    """``"1"``/``"0"`` (and true/false/yes/no/on/off) -> bool; empty/None -> ``False``.

    Raises ``ValueError`` on anything else. Callers that must not raise use
    :func:`triage_persist_status`.
    """
    if value is None:
        return False
    text = value.strip().lower()
    if not text:
        return False
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(
        f"{ENV_VAR}={value!r} is malformed; expected one of "
        f"{sorted(_TRUE)} or {sorted(_FALSE)}")


def default_triage_persist() -> bool:
    """Resolved persistence setting from ``ZT_TRIAGE_PERSIST``. ``False`` when unset."""
    return parse_triage_persist(os.environ.get(ENV_VAR))


def triage_persist_status() -> dict:
    """Resolved persistence configuration, for readiness reports. Never raises.

    Reported by ``core.model_registry.describe()`` alongside the other
    deployment flags, for the reason B7 and T1 established: an operator must be
    able to SEE whether device traffic is being written to disk, not infer it.
    ``triage_persist_error`` is non-None when the variable is set but
    unparseable — configured-but-broken is a readiness failure, never a silent
    fallback to not recording.
    """
    from core.ai_defense.triage_band import triage_band_status

    raw = os.environ.get(ENV_VAR)
    status = {"triage_persist": (raw.strip() or None) if raw else None,
              "triage_persist_active": False,
              "triage_persist_inert": False,
              "triage_persist_error": None}
    if status["triage_persist"] is None:
        return status
    try:
        active = parse_triage_persist(raw)
    except ValueError as exc:
        status["triage_persist_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        return status
    status["triage_persist_active"] = active
    # Armed but unreachable: the band is what produces a quarantine decision, so
    # persistence without it can never write a row. Surfaced, not raised — the
    # two flags are independent by design and either order of arming is legal.
    status["triage_persist_inert"] = bool(
        active and not triage_band_status()["triage_band_active"])
    return status

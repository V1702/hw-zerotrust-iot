"""Uncertainty triage: allow / quarantine / block, as a deployment flag (FUTURE_WORK §4 T1).

Today the decision is binary. ``inference_engine.py``::

    is_attack = name != "NO_ATTACK" and confidence >= self.confidence_threshold

An attack class predicted *below* threshold is silently reclassified as **not an
attack**, so every sub-threshold attack prediction the model makes is discarded.
Measured (``vlsi/reports/triage_queue_rate_probe.json``): **20.3% of
``stochastic_markov_glitch`` traces predict an attack class below threshold** and
are dropped this way. This module adds the third tier that holds them.

    ZT_TRIAGE_BAND="0.0:0.20"   # quarantine when margin < 0.20 (confidence gate off)
    ZT_TRIAGE_BAND=             # <-- UNSET IS THE DEFAULT AND THE ROLLBACK

Unset, ``decision`` is derived from today's ``is_attack`` and **nothing changes**:
no trace is quarantined, ``is_attack`` keeps its exact meaning, and every
downstream consumer (``PolicyEngine``, ``MicroSegmentation``, the alerter, the
phase-12 verifier) sees what it saw before. Rollback is one line: unset it.

MARGIN IS THE AXIS, NOT CONFIDENCE
----------------------------------
Step 0 measured both. A confidence band is **inadmissible**: ``c<0.90``
quarantines **41.3%** of benign VRIPPLE-s1.0 traffic — on traces the model
classifies *correctly*, it is merely un-confident — which is an order of
magnitude past §4.3's own "a few percent ⇒ unmanageable" test. ``m<0.20`` costs
**0.0000** of plain benign and **0.0776** of worst-case VRIPPLE per trace,
collapsing to **0.0067** under the deployed 10:3 window consensus, while still
recovering **~72%** of what the binary rule discards.

So the flag carries both bounds but the recommended operating point disables the
confidence gate (``conf_lo = 0.0``) and keys on margin alone. A band with both
bounds at zero can never fire and RAISES, for the same reason
``ZT_WINDOW_ALERT`` rejects ``threshold > size``: a guardrail that quietly does
nothing is worse than no guardrail.

WHAT THIS DOES NOT DO — state it in the UI, not just here
---------------------------------------------------------
**The band catches 0.000 of AM-CPA.** Detection there is *entirely* via the
open-set UNKNOWN head (``unknown_rate == attack_pred_rate`` exactly, 0.9692 at
depth 0.10) at ~0.999 confidence, where no uncertainty band reaches. The
quarantine queue is not a safety net for low-depth AM-CPA and must never be
described as one. Nor does it close the 0.8567 ``stochastic_markov_glitch``
number: it recovers part of the *uncertain* leak, not the confident one.

QUARANTINE ≠ BLOCK
------------------
Quarantine means observe + log + flag **while still serving**. "Unsure ⇒ block"
as a global default charges the real-silicon benign FP (1.1%) plus the whole
uncertainty band to legitimate devices. Fail-closed is a per-policy,
per-device-class opt-in through the existing ``PolicyEngine`` /
``MicroSegmentation``, never a default here. Adjudication is asynchronous
always — inference is ~1.3 ms p99 and no human is in that loop.

This is a detection-policy flag, not model adaptation: it changes how a
prediction is *routed*, never the prediction. No weights, no features, no
threshold inside the model is touched.
"""
from __future__ import annotations

import os

ENV_VAR = "ZT_TRIAGE_BAND"

#: The operating point Step 0 recommends: margin-only, m < 0.20.
#: Not a default — nothing is armed unless the flag is set explicitly.
RECOMMENDED_CONF_LO = 0.0
RECOMMENDED_MARGIN_LO = 0.20

ALLOW = "allow"
QUARANTINE = "quarantine"
BLOCK = "block"


def parse_triage_band(value: str | None) -> tuple[float, float] | None:
    """``"<conf_lo>:<margin_lo>"`` -> ``(conf_lo, margin_lo)``; empty/None -> ``None``.

    Raises ``ValueError`` on anything else. Callers that must not raise use
    :func:`triage_band_status`.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(
            f"{ENV_VAR}={value!r} is malformed; expected '<conf_lo>:<margin_lo>' "
            f"(e.g. '{RECOMMENDED_CONF_LO}:{RECOMMENDED_MARGIN_LO}')")
    try:
        conf_lo, margin_lo = float(parts[0]), float(parts[1])
    except ValueError:
        raise ValueError(
            f"{ENV_VAR}={value!r} is malformed; both bounds must be numbers "
            f"(e.g. '{RECOMMENDED_CONF_LO}:{RECOMMENDED_MARGIN_LO}')") from None
    if not 0.0 <= conf_lo <= 1.0:
        raise ValueError(f"{ENV_VAR}={value!r}: conf_lo must be in [0, 1]")
    if not 0.0 <= margin_lo <= 1.0:
        raise ValueError(f"{ENV_VAR}={value!r}: margin_lo must be in [0, 1]")
    if conf_lo == 0.0 and margin_lo == 0.0:
        # Unreachable by construction: a permanently empty queue that looks armed.
        raise ValueError(
            f"{ENV_VAR}={value!r}: both bounds are zero, so nothing could ever "
            f"be quarantined; unset the variable instead")
    return conf_lo, margin_lo


def default_triage_band() -> tuple[float, float] | None:
    """Resolved ``(conf_lo, margin_lo)`` from ``ZT_TRIAGE_BAND``, or ``None`` when unset."""
    return parse_triage_band(os.environ.get(ENV_VAR))


def triage_band_status() -> dict:
    """Resolved triage configuration, for readiness reports. Never raises.

    Reported by ``core.model_registry.describe()`` alongside the other
    deployment flags: an operator must be able to SEE whether traces are being
    quarantined, not infer it. ``triage_band_error`` is non-None when the
    variable is set but unparseable — configured-but-broken is a readiness
    failure, not a silent fallback to binary mode.
    """
    raw = os.environ.get(ENV_VAR)
    status = {"triage_band": (raw.strip() or None) if raw else None,
              "triage_band_active": False,
              "triage_band_error": None}
    if status["triage_band"] is None:
        return status
    try:
        resolved = parse_triage_band(raw)
    except ValueError as exc:
        status["triage_band_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        return status
    status["triage_band_active"] = True
    status["triage_band_conf_lo"], status["triage_band_margin_lo"] = resolved
    return status


def margin_of(probs) -> float:
    """Top-1 minus top-2 probability. 0.0 for a single-class output."""
    import numpy as np

    p = np.asarray(probs, dtype=np.float64).ravel()
    if p.size < 2:
        return 0.0
    top2 = np.partition(p, -2)[-2:]
    return float(top2[1] - top2[0])


def decide(is_attack: bool, confidence: float, margin: float,
           band: tuple[float, float] | None) -> str:
    """Route one prediction to ``allow`` / ``quarantine`` / ``block``.

    ``band is None`` reproduces today's binary rule exactly: ``block`` iff
    ``is_attack``, ``allow`` otherwise, and ``quarantine`` is never returned.

    With a band, the uncertain region is carved out of what is currently
    **allowed** — a blocked trace is never downgraded to quarantine, because
    that would weaken an existing detection. Bounds are strict (``<``), so a
    value exactly on the bound is allowed; the boundary case is pinned by test.
    """
    if is_attack:
        return BLOCK
    if band is None:
        return ALLOW
    conf_lo, margin_lo = band
    if confidence < conf_lo or margin < margin_lo:
        return QUARANTINE
    return ALLOW

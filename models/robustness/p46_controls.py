"""P4.6 — a positive control for every zero, as a COMMITTED instrument.

WHY
===
§4.8's ``enqueue()`` reported **0 quarantines** and read as a clean result. It
had no producer. Ever since, every zero in this project carries an instrument
control proving the instrument *can* produce a non-zero — and until now those
controls were re-derived by hand each session, which is how P4.5's own first
control came to drive a bare engine and read a dead rung that was not dead
(finding F4).

Three controls, one command, and each one drives the **production object**:

    C1  the 10:3 consensus rung fires on the 3rd attack in a 10-deque.
        DRIVEN THROUGH THE PIPELINE, NOT THE ENGINE -- that is F4:
        ``InferenceEngine.__init__`` leaves ``_window = None`` and only
        ``MonitoringPipeline._arm_sliding_window`` arms it, so a bare engine
        runs single-trace with ``window_alert`` permanently False while
        ``describe()`` still reports ``window_alert_active: true``.

    C2  the v6 aux gate routes AM-CPA to UNKNOWN at depth 0.30 and NOT at
        depth 0.00 -- a negative control in the same instrument, so "24/24"
        means the gate discriminates rather than that it fires at everything.

    C3  the quarantine producer emits a non-zero count when the band is armed
        PROCESS-SCOPED at ``0.0:0.2``. The format is
        ``<conf_lo>:<margin_lo>`` -- a bare float is not a band.

NOTHING IS PROMOTED. The band is set in this process only; no ``setx``.

    python models/robustness/p46_controls.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


# --------------------------------------------------------------------------- #
# C1 — the 10:3 rung, driven through the PIPELINE (F4)
# --------------------------------------------------------------------------- #
def control_window_alert_rung() -> dict:
    """Feed 3 attack verdicts into the 10-deque and watch the rung fire.

    THE ENGINE IS OBTAINED THROUGH A CONSTRUCTED PIPELINE, deliberately. F4:
    ``InferenceEngine.__init__`` leaves ``_window = None``, and only
    ``MonitoringPipeline._arm_sliding_window`` calls ``enable_sliding_window``.
    A control that built a bare engine would read ``False`` forever and look
    exactly like a dead rung — which is precisely what happened to P4.5's own
    first attempt. A control is guilty until read.
    """
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline
    from gateway.api.dependencies import (get_feature_extractor,
                                          get_inference_engine)
    from gateway.startup import default_alert_channels, get_alerter_or_none

    engine = get_inference_engine()
    if getattr(engine, "_backend", None) is None and hasattr(engine, "load_model"):
        engine.load_model()

    armed_before = engine._window is not None
    # All four production arguments (F9). The alert path is not exercised here,
    # but a harness that wires MonitoringPipeline with two arguments is the
    # defect F9 recorded, and it is not repeated in a new file.
    MonitoringPipeline(inference_engine=engine,
                       feature_extractor=get_feature_extractor(),
                       alerter=get_alerter_or_none(),
                       alert_channels=default_alert_channels())

    if engine._window is None:
        return {"control": "the 10:3 consensus rung", "pass": False,
                "detail": "the pipeline did not arm the rung on the engine",
                "provenance": "SYNTHETIC"}

    engine._window.clear()
    fired_at = None
    for i in range(1, 4):
        if engine._update_window(True) and fired_at is None:
            fired_at = i

    return {
        "control": "the 10:3 consensus rung",
        "driven_through": "MonitoringPipeline (NOT a bare engine — F4)",
        "rung_armed_before_the_pipeline_existed": armed_before,
        "deque_maxlen": engine._window.maxlen,
        "threshold": engine._win_threshold,
        "fired_on_attack_number": fired_at,
        "pass": (fired_at == 3 and engine._window.maxlen == 10
                 and engine._win_threshold == 3),
        "provenance": "SYNTHETIC",
    }


# --------------------------------------------------------------------------- #
# C2 — the v6 aux gate, with its own negative control
# --------------------------------------------------------------------------- #
def control_aux_gate_unknown(n: int = 24) -> dict:
    """AM-CPA at depth 0.30 routes to UNKNOWN; depth 0.00 does not.

    FEATURES COME FROM ``batch_power_features``, the path every committed
    AM-CPA figure in this project was measured on — NOT from the live
    extractor. The live extractor applies the RAW front-end's
    benign-calibrated affine normalisation, whose constants are fitted to REAL
    silicon (``mu_dev = 2859.0``); pushing SYNTHETIC traces through it emits
    ``CALIB_DRIFT`` and lands the input somewhere the model was never scored.

    THIS CONTROL WAS WRONG THREE TIMES BEFORE IT WAS RIGHT, and the sequence is
    the reason it is now a committed file rather than an ad-hoc snippet:

      1. driven through the LIVE EXTRACTOR  -> 0/24 at depth 0.30
      2. reading a ``attack_type`` key that ``predict()`` does not return
         (it is ``class_name``)             -> 0/24, silently
      3. generated at n=1024 / seed 4242 instead of the committed
         ``TRACE_LEN=2000`` / ``PROBE_SEED=20260720``
                                            -> a BENIGN control flagging
                                               TIMING 12/24, which contradicts
                                               the committed AM-5 floor
      4. corrected                          -> 24/24 at 0.30, 0/24 at 0.00

    Every one of the first three read exactly like an inert aux gate. **A
    control is guilty until read** — the same rule as a flag's suite red, and
    the numbers only became believable once the negative arm came back clean.
    """
    from core.model_registry import active_feature_version
    from models.robustness.amcpa_family import PROBE_SEED, TRACE_LEN, gen_amcpa
    from models.training_data.generate_dataset import batch_power_features
    from gateway.api.dependencies import get_inference_engine

    engine = get_inference_engine()
    if getattr(engine, "_backend", None) is None and hasattr(engine, "load_model"):
        engine.load_model()
    fv = active_feature_version()

    def unknown_count(depth: float) -> int:
        rng = np.random.default_rng(PROBE_SEED)
        raw = gen_amcpa(n, TRACE_LEN, rng, depth)
        feats = batch_power_features(raw, fv)
        return sum(int(engine.predict(np.asarray(row))["class_name"] == "UNKNOWN")
                   for row in feats)

    at_030 = unknown_count(0.30)
    at_000 = unknown_count(0.00)

    return {
        "control": "the v6 aux gate routes AM-CPA to UNKNOWN",
        "n": n,
        "unknown_at_depth_0.30": at_030,
        "unknown_at_depth_0.00_NEGATIVE_CONTROL": at_000,
        "pass": at_030 > 0 and at_000 == 0,
        "meaning": ("a gate that fired at both depths would prove nothing; the "
                    "negative arm is what makes the positive arm a reading"),
        "provenance": "SYNTHETIC",
    }


# --------------------------------------------------------------------------- #
# C3 — the quarantine producer
# --------------------------------------------------------------------------- #
def control_quarantine_producer(n: int = 200) -> dict:
    """The producer emits quarantines the moment the band is armed.

    The 0 in the rehearsal is therefore CONFIGURATION (the band is unset by
    decision), not §4.8's defect (nothing could ever have called it).
    """
    from core.ai_defense.triage_band import decide, parse_triage_band

    band = parse_triage_band("0.0:0.2")
    rng = np.random.default_rng(7)
    counts: Counter = Counter()
    for _ in range(n):
        is_attack = bool(rng.random() < 0.5)
        confidence = float(rng.uniform(0.5, 1.0))
        margin = float(rng.uniform(0.0, 1.0))
        counts[decide(is_attack, confidence, margin, band)] += 1

    return {
        "control": "the quarantine producer",
        "band": "0.0:0.2  (format is <conf_lo>:<margin_lo>, NOT a bare float)",
        "n": n,
        "counts": dict(counts),
        "pass": counts["quarantine"] > 0,
        "meaning": ("0 quarantines with the band UNSET is configuration, not "
                    "§4.8's inert enqueue()"),
        "provenance": "SYNTHETIC",
        "scope": "PROCESS-SCOPED; no setx, nothing promoted",
    }


def main() -> int:
    results = [control_window_alert_rung(),
               control_aux_gate_unknown(),
               control_quarantine_producer()]
    for r in results:
        mark = "PASS" if r["pass"] else "FAIL"
        print(f"[{mark}] {r['control']}")
        print("       " + json.dumps(
            {k: v for k, v in r.items()
             if k not in ("control", "pass", "meaning")}))
    ok = all(r["pass"] for r in results)
    print(f"\ncontrols: {'ALL PASS' if ok else 'A CONTROL FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""ZT_WARMUP_EXCLUDE — P2b, the warm-up exclusion P2 proved (C1).

The invariant that matters most is the boring one: **unset must be byte-identical
to the behaviour that existed before the flag**. The flag decides which windows
are adjudicated at all, so a deployment that silently stopped adjudicating would
look exactly like a deployment with nothing to report.

The second invariant is the one this project has already paid for once: a
guardrail that is armed but has **no producer** (§4.8's ``enqueue()``). The
exclusion is deliberately inert until a capture boundary is signalled, so the
tests below pin BOTH that the inertness is real (so the flag is not the ninth
suite-breaker) AND that armed-but-never-signalled is *visible* in the stats
rather than silent — plus that the production feeder actually signals.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from core.ai_defense.warmup_exclude import (C1_WINDOWS, blind_ms,
                                            default_warmup_exclude,
                                            is_evidenced,
                                            parse_warmup_exclude,
                                            warmup_exclude_status)

DEV = "dev"


# ----------------------------- parsing ------------------------------------- #
@pytest.mark.parametrize("raw,want", [
    (None, None), ("", None), ("   ", None), ("2", 2), (" 2 ", 2), ("1", 1),
    ("5", 5),
])
def test_parse_accepts(raw, want):
    assert parse_warmup_exclude(raw) == want


@pytest.mark.parametrize("raw", ["yes", "2.5", "0", "-1", "31", "999", "2:2"])
def test_parse_rejects_rather_than_degrading(raw):
    """A mistyped count must RAISE, never silently fall back.

    ``0`` and ``-1`` are rejected for the same reason a zero-width triage band
    is: an armed guardrail that excludes nothing looks configured and does
    nothing. ``31`` would blind an entire capture.
    """
    with pytest.raises(ValueError):
        parse_warmup_exclude(raw)


def test_default_reads_the_env(monkeypatch):
    monkeypatch.delenv("ZT_WARMUP_EXCLUDE", raising=False)
    assert default_warmup_exclude() is None
    monkeypatch.setenv("ZT_WARMUP_EXCLUDE", "2")
    assert default_warmup_exclude() == 2


def test_only_the_preregistered_count_is_evidenced():
    """C1 was selected AND tested on the same 94 captures; n != 2 is a VARIANT."""
    assert C1_WINDOWS == 2
    assert is_evidenced(2) is True
    assert is_evidenced(1) is False
    assert is_evidenced(3) is False


def test_blind_ms_matches_the_published_cost():
    """P2 published 45.9 ms/capture, derived at the harness cadence constant."""
    assert blind_ms(C1_WINDOWS) == 45.9


# ------------------------------ status ------------------------------------- #
def test_status_is_inert_when_unset(monkeypatch):
    monkeypatch.delenv("ZT_WARMUP_EXCLUDE", raising=False)
    assert warmup_exclude_status() == {"warmup_exclude": None,
                                       "warmup_exclude_active": False,
                                       "warmup_exclude_error": None}


def test_status_reports_a_broken_value_instead_of_raising(monkeypatch):
    monkeypatch.setenv("ZT_WARMUP_EXCLUDE", "lots")
    st = warmup_exclude_status()
    assert st["warmup_exclude_active"] is False
    assert "ValueError" in st["warmup_exclude_error"]


def test_status_carries_the_cost_and_the_evidence_fence(monkeypatch):
    monkeypatch.setenv("ZT_WARMUP_EXCLUDE", "2")
    st = warmup_exclude_status()
    assert st["warmup_exclude_active"] is True
    assert st["warmup_exclude_windows"] == 2
    assert st["warmup_exclude_blind_ms_per_capture"] == 45.9
    assert st["warmup_exclude_is_evidenced"] is True
    assert "warmup_exclude_warning" not in st

    monkeypatch.setenv("ZT_WARMUP_EXCLUDE", "4")
    st = warmup_exclude_status()
    assert st["warmup_exclude_is_evidenced"] is False
    assert "UNMEASURED VARIANT" in st["warmup_exclude_warning"]


def test_describe_carries_the_inert_keys(monkeypatch):
    """An operator must be able to SEE that windows are going unadjudicated."""
    monkeypatch.delenv("ZT_WARMUP_EXCLUDE", raising=False)
    from core.model_registry import describe

    d = describe()
    assert d["warmup_exclude"] is None
    assert d["warmup_exclude_active"] is False
    assert d["warmup_exclude_error"] is None


# --------------------------- the engine rung -------------------------------- #
def _engine():
    """An unloaded engine. ``_build_prediction`` needs no model, only probs."""
    from core.ai_defense.inference_engine import InferenceEngine

    return InferenceEngine(model_path="models/trained/zerotrust_ai_v6.h5",
                           use_tflite=False)


#: argmax -> FAULT (class 5) at high confidence
ATTACK_PROBS = np.array([0.02, 0.01, 0.01, 0.01, 0.01, 0.93, 0.005, 0.005])


def test_withheld_window_is_ABSENT_from_the_consensus_deque():
    """Absent, not benign — the two are different claims (P2B_PLAN.md §4.2)."""
    eng = _engine()
    eng.enable_sliding_window(10, 3)
    for _ in range(3):
        eng._build_prediction(ATTACK_PROBS, 1.0, adjudicate=False)
    assert len(eng._window) == 0, (
        "a withheld window was appended to the consensus deque; benign-filling "
        "ASSERTS a benign adjudication that was never made")
    assert len(eng._quarantine_window) == 0


def test_withheld_window_keeps_its_raw_verdict_for_the_operator():
    """Suppress AFTER inference: the evidence survives, only the verdict is held."""
    p = _engine()._build_prediction(ATTACK_PROBS, 1.0, adjudicate=False)
    assert p["is_attack"] is False          # withheld
    assert p["decision"] == "allow"
    assert p["window_alert"] is False
    assert p["adjudicated"] is False
    assert p["withheld_is_attack"] is True  # ... but we can still SEE it
    assert p["class_name"] == "FAULT"
    assert p["confidence"] == pytest.approx(0.93)


def test_adjudicated_default_is_byte_identical(monkeypatch):
    """OFF must add no key and change no value."""
    eng = _engine()
    eng.enable_sliding_window(10, 3)
    p = eng._build_prediction(ATTACK_PROBS, 1.0)
    assert p["is_attack"] is True
    assert p["decision"] == "block"
    assert "adjudicated" not in p
    assert "withheld_is_attack" not in p
    assert len(eng._window) == 1


def test_three_withheld_attacks_never_trip_a_10_3_consensus():
    """The k >= 3 interaction, in one assertion (P2B_PLAN.md §6)."""
    eng = _engine()
    eng.enable_sliding_window(10, 3)
    fired = [eng._build_prediction(ATTACK_PROBS, 1.0, adjudicate=False)["window_alert"]
             for _ in range(3)]
    assert fired == [False, False, False]
    # ... and the same three, adjudicated, DO trip it on the third.
    eng2 = _engine()
    eng2.enable_sliding_window(10, 3)
    fired2 = [eng2._build_prediction(ATTACK_PROBS, 1.0)["window_alert"]
              for _ in range(3)]
    assert fired2 == [False, False, True]


# --------------------------- the pipeline rung ------------------------------ #
class _Engine:
    """Minimal engine that HONOURS ``adjudicate``, as the real one does."""

    def __init__(self, script):
        self._script = list(script)
        self._i = 0
        self.seen: list[bool] = []

    def enable_sliding_window(self, size, threshold):
        pass

    def predict(self, features, adjudicate=True):
        raw = self._script[self._i]
        self._i += 1
        self.seen.append(adjudicate)
        p = {"class_name": "FAULT" if raw else "NO_ATTACK",
             "class_id": 5 if raw else 0, "confidence": 0.9, "margin": 0.9,
             "risk_level": "CRITICAL", "timestamp": 0.0,
             "inference_time_ms": 1.0,
             "is_attack": raw if adjudicate else False,
             "window_alert": False,
             "decision": ("block" if raw else "allow") if adjudicate else "allow"}
        if not adjudicate:
            p["adjudicated"] = False
            p["withheld_is_attack"] = bool(raw)
        return p


class _FE:
    @staticmethod
    def extract(trace, channel):
        return np.zeros(88, dtype="float32")


def _pipe(script, **kw):
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline

    return MonitoringPipeline(inference_engine=_Engine(script),
                              feature_extractor=_FE(), **kw)


def _feed(pipe, n):
    for _ in range(n):
        pipe.process_trace(SimpleNamespace(device_id=DEV, samples=None))


#: an attack at window 0 and window 1, then clean
ONSET_AT_ZERO = [True, True, False, False, False]


def test_off_adjudicates_every_window(monkeypatch):
    monkeypatch.delenv("ZT_WARMUP_EXCLUDE", raising=False)
    pipe = _pipe(ONSET_AT_ZERO)
    pipe.begin_capture(DEV)
    _feed(pipe, 5)
    st = pipe.get_device_stats(DEV)
    assert st["attacks"] == 2
    assert st["warmup_blinded"] == 0
    assert st["warmup_suppressed_detections"] == 0
    assert st["warmup_exclude_windows"] is None
    assert st["warmup_blind_ms_per_capture"] == 0.0


def test_on_withholds_the_first_two_windows_and_SAYS_SO(monkeypatch):
    monkeypatch.delenv("ZT_WARMUP_EXCLUDE", raising=False)
    pipe = _pipe(ONSET_AT_ZERO, warmup_exclude=2)
    pipe.begin_capture(DEV)
    _feed(pipe, 5)
    st = pipe.get_device_stats(DEV)
    assert st["attacks"] == 0                       # both detections withheld
    assert st["alerts"] == 0
    assert st["warmup_blinded"] == 2
    assert st["warmup_suppressed_detections"] == 2  # ... and VISIBLE, not silent
    assert st["warmup_captures_seen"] == 1
    assert st["warmup_blind_ms_per_capture"] == 45.9
    assert "warmup_warning" not in st


def test_the_flag_resolves_from_the_env(monkeypatch):
    monkeypatch.setenv("ZT_WARMUP_EXCLUDE", "2")
    pipe = _pipe(ONSET_AT_ZERO)
    assert pipe._warmup_exclude == 2


def test_exclusion_restarts_at_every_capture_boundary(monkeypatch):
    """Warm-up is a per-CAPTURE transient, not a per-stream one."""
    monkeypatch.delenv("ZT_WARMUP_EXCLUDE", raising=False)
    pipe = _pipe([True] * 8, warmup_exclude=2)
    for _ in range(2):
        pipe.begin_capture(DEV)
        _feed(pipe, 4)
    st = pipe.get_device_stats(DEV)
    assert st["warmup_captures_seen"] == 2
    assert st["warmup_blinded"] == 4       # 2 per capture, not 2 per stream
    assert st["attacks"] == 4              # windows 2,3 of each capture


def test_a_mid_capture_detection_is_untouched(monkeypatch):
    """The two P2 survivors are mid-capture FAULTs; no warm-up rule reaches them."""
    monkeypatch.delenv("ZT_WARMUP_EXCLUDE", raising=False)
    pipe = _pipe([False, False, False, True], warmup_exclude=2)
    pipe.begin_capture(DEV)
    _feed(pipe, 4)
    st = pipe.get_device_stats(DEV)
    assert st["attacks"] == 1
    assert st["warmup_suppressed_detections"] == 0


def test_a_withheld_window_is_TAGGED_in_the_time_series_store(monkeypatch):
    """It is stored with its RAW class, so it must not look adjudicated.

    ``_store_prediction`` runs before the dispatch branch and is unconditional,
    so a withheld w0 window lands in the store tagged ``class=DPA``. Anyone
    querying it later would otherwise read it as a real detection.
    """
    monkeypatch.delenv("ZT_WARMUP_EXCLUDE", raising=False)
    pipe = _pipe([True, False], warmup_exclude=1)
    pipe.begin_capture(DEV)
    _feed(pipe, 2)
    withheld, adjudicated = pipe._stored
    assert withheld["tags"]["class"] == "FAULT"          # the raw verdict
    assert withheld["tags"]["adjudicated"] == "false"    # ... and it says so
    assert "adjudicated" not in adjudicated["tags"]      # OFF path untouched


# ------------------- the §4.8 enqueue() hazard, twice ----------------------- #
def test_armed_but_no_boundary_is_INERT(monkeypatch):
    """Trap A: this is what keeps the flag from becoming the ninth suite-breaker.

    Every pre-P2b caller feeds traces without signalling a boundary. Blinding
    the head of such a stream would fail those tests AND would be physically
    wrong: without a capture there is no warm-up to key on.
    """
    monkeypatch.delenv("ZT_WARMUP_EXCLUDE", raising=False)
    pipe = _pipe(ONSET_AT_ZERO, warmup_exclude=2)
    _feed(pipe, 5)                          # NO begin_capture()
    st = pipe.get_device_stats(DEV)
    assert st["attacks"] == 2               # nothing withheld
    assert st["warmup_blinded"] == 0


def test_armed_but_never_signalled_is_VISIBLE(monkeypatch):
    """Trap B: inert-without-a-producer is §4.8's enqueue() bug. Say it out loud."""
    monkeypatch.delenv("ZT_WARMUP_EXCLUDE", raising=False)
    pipe = _pipe(ONSET_AT_ZERO, warmup_exclude=2)
    _feed(pipe, 5)
    st = pipe.get_device_stats(DEV)
    assert st["warmup_captures_seen"] == 0
    assert "ARMED BUT NO CAPTURE BOUNDARY" in st["warmup_warning"]


def test_the_production_feeder_signals_the_boundary():
    """A flag whose only producer is a test is not wired into the serving path."""
    import inspect

    from models.robustness import live_traffic_run

    src = inspect.getsource(live_traffic_run.score_capture)
    assert "begin_capture" in src, (
        "live_traffic_run.score_capture() must signal the capture boundary, or "
        "ZT_WARMUP_EXCLUDE is armed in production with no producer")


def test_the_rescore_refuses_an_unmeasured_variant():
    """C1 was selected AND tested on these 94 captures (P2B_PLAN.md §2).

    A variant may be BUILT; scoring it on the corpus that already picked the
    winner is post-hoc selection, so the re-score refuses rather than producing
    a number someone could quote.
    """
    import subprocess
    import sys

    r = subprocess.run([sys.executable, "models/robustness/p2b_warmup_rescore.py",
                        "--warmup", "3"], capture_output=True, text=True)
    assert r.returncode == 2
    assert "REFUSED" in r.stderr
    assert "post-hoc selection" in r.stderr


# ------------------- the committed re-score artefact ------------------------ #
def _rescore_report():
    import json
    from pathlib import Path

    p = (Path(__file__).resolve().parents[2] / "models" / "robustness" /
         "reports" / "p2b_warmup_rescore.json")
    if not p.exists():
        pytest.skip("re-score artefact not generated in this tree")
    return json.loads(p.read_text(encoding="utf-8"))


def test_rescore_reproduces_the_published_14_to_2():
    """The implementation check, pinned. 14 -> 2 on 94 REAL benign captures."""
    d = _rescore_report()
    assert d["gate"]["verdict"] == "PASS"
    assert d["arm_off"]["fp_adjudicated"] == 14
    assert d["arm_off"]["n_windows_served"] == 2914
    assert d["arm_on"]["fp_adjudicated"] == 2
    assert d["arm_on"]["n_windows_adjudicated"] == 2726
    assert d["arm_on"]["withheld_detections"] == 12


def test_rescore_pins_the_MECHANISM_not_just_the_count():
    """A count of 2 could coincide; the identity of the rows cannot."""
    d = _rescore_report()
    withheld = d["arm_on"]["withheld_detection_rows"]
    assert len(withheld) == 12
    assert {r["w"] for r in withheld} == {0}
    assert {r["class_name"] for r in withheld} == {"DPA"}
    survivors = sorted((r["capture"], r["w"], r["class_name"])
                       for r in d["arm_on"]["fp_rows"])
    assert survivors == [("run186.csv", 29, "FAULT"), ("run49.csv", 16, "FAULT")]


def test_rescore_promoted_nothing():
    d = _rescore_report()
    assert d["flag"]["promoted"] is False
    assert d["flag"]["default"] == "UNSET (OFF)"


def test_the_live_run_records_the_flag_STATE_either_way():
    """P5 must not be able to show w0 false positives with no trace of why.

    The flag ships default OFF and deployment is batched at P4, so a live run
    made before the batch will show the window-0 DPA misfires again. That is the
    fix being UNPROMOTED, not the fix failing — and the two are only tellable
    apart if the run report records the flag state next to the rate.
    """
    import inspect

    from models.robustness import live_traffic_run

    src = inspect.getsource(live_traffic_run.main)
    assert '"ZT_WARMUP_EXCLUDE": os.environ.get("ZT_WARMUP_EXCLUDE")' in src, (
        "the live run must record ZT_WARMUP_EXCLUDE in deployed_flags whether "
        "it is set or unset")
    assert "warmup_exclusion" in src and "HOW_TO_READ_THE_FP_RATE" in src, (
        "the live run must say how to read its FP rate against the flag state")


def test_the_prediction_tap_forwards_the_adjudicate_kwarg():
    """A tap that dropped it would make a withheld window look adjudicated."""
    from models.robustness.live_traffic_run import tap_predictions

    eng = _Engine([True])
    sink: list = []
    tap_predictions(eng, sink)
    p = eng.predict(np.zeros(88, dtype="float32"), adjudicate=False)
    assert p["adjudicated"] is False
    assert sink and sink[0] is p

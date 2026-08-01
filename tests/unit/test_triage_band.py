"""FUTURE_WORK §4 T1/T2 — uncertainty triage (ZT_TRIAGE_BAND).

The load-bearing property is the one in the first section: **unset changes
nothing.** `is_attack` keeps its exact meaning, no trace is quarantined, and
every downstream consumer sees what it saw before. Everything else is band
arithmetic and the window aggregation reused from ZT_WINDOW_ALERT.
"""
from __future__ import annotations

from collections import deque

import numpy as np
import pytest

from core.ai_defense.triage_band import (
    ALLOW, BLOCK, ENV_VAR, QUARANTINE, decide, default_triage_band, margin_of,
    parse_triage_band, triage_band_status,
)


# --------------------------------------------------------------------------- #
# Unset = today's behaviour, exactly
# --------------------------------------------------------------------------- #
def test_unset_resolves_to_no_band(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert default_triage_band() is None


def test_empty_string_is_also_unset(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "   ")
    assert default_triage_band() is None


def test_without_a_band_nothing_is_ever_quarantined():
    """The binary rule, reproduced: block iff is_attack, else allow."""
    for confidence in (0.0, 0.4, 0.5, 0.9, 1.0):
        for margin in (0.0, 0.01, 0.5, 1.0):
            assert decide(False, confidence, margin, None) == ALLOW
            assert decide(True, confidence, margin, None) == BLOCK


def test_status_when_unset_is_inert(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert triage_band_status() == {
        "triage_band": None, "triage_band_active": False,
        "triage_band_error": None}


def test_describe_reports_the_band_as_inactive_when_unset(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    from core.model_registry import describe
    config = describe()
    assert config["triage_band"] is None
    assert config["triage_band_active"] is False
    assert config["triage_band_error"] is None


# --------------------------------------------------------------------------- #
# Parsing — a broken guardrail must raise, never silently do nothing
# --------------------------------------------------------------------------- #
def test_parses_the_recommended_operating_point():
    assert parse_triage_band("0.0:0.20") == (0.0, 0.20)


@pytest.mark.parametrize("value", [
    "0.20",            # one bound
    "0.0:0.2:0.3",     # three
    "a:0.2",           # not a number
    "-0.1:0.2",        # out of range
    "0.0:1.5",         # out of range
    "0.0:0.0",         # could never fire
])
def test_malformed_bands_raise(value):
    with pytest.raises(ValueError):
        parse_triage_band(value)


def test_a_band_that_could_never_fire_is_rejected():
    """Mirrors ZT_WINDOW_ALERT rejecting threshold > size: an armed-looking
    guardrail that is unreachable by construction is worse than none."""
    with pytest.raises(ValueError, match="both bounds are zero"):
        parse_triage_band("0:0")


def test_status_reports_a_broken_band_instead_of_raising(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "nonsense")
    status = triage_band_status()
    assert status["triage_band_active"] is False
    assert "ValueError" in status["triage_band_error"]


# --------------------------------------------------------------------------- #
# Band arithmetic
# --------------------------------------------------------------------------- #
def test_margin_is_top1_minus_top2():
    assert margin_of([0.7, 0.2, 0.1]) == pytest.approx(0.5)
    assert margin_of([0.4, 0.35, 0.25]) == pytest.approx(0.05)


def test_margin_ignores_ordering():
    assert margin_of([0.1, 0.7, 0.2]) == pytest.approx(0.5)


def test_margin_of_a_single_class_output_is_zero():
    assert margin_of([1.0]) == 0.0


def test_low_margin_is_quarantined():
    assert decide(False, 0.99, 0.05, (0.0, 0.20)) == QUARANTINE


def test_wide_margin_is_allowed():
    assert decide(False, 0.99, 0.90, (0.0, 0.20)) == ALLOW


def test_the_bound_is_strict_so_equality_is_allowed():
    """Pinned deliberately: 0.20 exactly is NOT in a m<0.20 band."""
    assert decide(False, 1.0, 0.20, (0.0, 0.20)) == ALLOW
    assert decide(False, 1.0, 0.19999, (0.0, 0.20)) == QUARANTINE


def test_confidence_bound_is_also_strict():
    assert decide(False, 0.90, 1.0, (0.90, 0.0)) == ALLOW
    assert decide(False, 0.89999, 1.0, (0.90, 0.0)) == QUARANTINE


def test_either_bound_can_trigger():
    """The rule is OR: conf < conf_lo OR margin < margin_lo."""
    assert decide(False, 0.10, 0.99, (0.90, 0.20)) == QUARANTINE
    assert decide(False, 0.99, 0.10, (0.90, 0.20)) == QUARANTINE


def test_a_detection_is_never_downgraded_to_quarantine():
    """block wins over the band. Quarantine is carved out of what is currently
    ALLOWED; weakening an existing detection would be a regression."""
    assert decide(True, 0.51, 0.001, (0.90, 0.20)) == BLOCK


# --------------------------------------------------------------------------- #
# Engine integration — is_attack must not move
# --------------------------------------------------------------------------- #
class _StubEngine:
    """Real _build_prediction, no TensorFlow."""

    def __new__(cls, **kw):
        from core.ai_defense.inference_engine import InferenceEngine
        obj = object.__new__(InferenceEngine)
        InferenceEngine.__init__(obj, model_path="models/trained/none.h5", **kw)
        return obj


def _probs(top: float, second: float, idx: int = 1, n: int = 9):
    p = np.full(n, (1.0 - top - second) / (n - 2), dtype=np.float64)
    p[0] = second if idx != 0 else top
    p[idx] = top
    if idx != 0:
        p[0] = second
    return p


def test_prediction_gains_decision_without_changing_is_attack(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    engine = _StubEngine()
    # sub-threshold attack prediction: today this is silently allowed
    pred = engine._build_prediction(_probs(0.45, 0.44, idx=2), 1.0)
    assert pred.class_name == "DPA"
    assert pred.is_attack is False          # unchanged semantics
    assert pred.decision == ALLOW           # unset => no quarantine
    assert pred.margin == pytest.approx(0.01)


def test_the_band_recovers_the_sub_threshold_attack_prediction(monkeypatch):
    """§4.1's discarded population: an attack class predicted BELOW threshold."""
    monkeypatch.setenv(ENV_VAR, "0.0:0.20")
    engine = _StubEngine()
    pred = engine._build_prediction(_probs(0.45, 0.44, idx=2), 1.0)
    assert pred.is_attack is False          # still not an attack downstream
    assert pred.decision == QUARANTINE      # but no longer silently dropped


def test_an_above_threshold_attack_still_blocks(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "0.0:0.20")
    engine = _StubEngine()
    pred = engine._build_prediction(_probs(0.95, 0.03, idx=5), 1.0)
    assert pred.is_attack is True
    assert pred.decision == BLOCK


def test_explicit_opt_out_beats_the_environment(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "0.0:0.20")
    engine = _StubEngine(triage_band=False)
    assert engine._triage_band is None
    pred = engine._build_prediction(_probs(0.45, 0.44, idx=2), 1.0)
    assert pred.decision == ALLOW


def test_enable_triage_band_arms_it_explicitly(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    engine = _StubEngine()
    engine.enable_triage_band(0.0, 0.20)
    assert engine._triage_band == (0.0, 0.20)


# --------------------------------------------------------------------------- #
# T2 — window aggregation reuses the ZT_WINDOW_ALERT machinery
# --------------------------------------------------------------------------- #
def test_quarantine_window_is_inert_until_sliding_window_is_armed(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "0.0:0.20")
    engine = _StubEngine()
    assert engine._quarantine_window is None
    pred = engine._build_prediction(_probs(0.45, 0.44, idx=2), 1.0)
    assert pred.decision == QUARANTINE
    assert pred.quarantine_window_alert is False


def test_quarantine_consensus_uses_the_same_size_and_threshold(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "0.0:0.20")
    engine = _StubEngine()
    engine.enable_sliding_window(10, 3)
    assert isinstance(engine._quarantine_window, deque)
    assert engine._quarantine_window.maxlen == 10

    uncertain = _probs(0.45, 0.44, idx=2)
    fired = [engine._build_prediction(uncertain, 1.0).quarantine_window_alert
             for _ in range(3)]
    assert fired == [False, False, True]    # >= 3 of the last 10


def test_attack_consensus_is_unaffected_by_the_triage_band(monkeypatch):
    """T2 must not perturb the guardrail it borrows from."""
    monkeypatch.setenv(ENV_VAR, "0.0:0.20")
    engine = _StubEngine()
    engine.enable_sliding_window(10, 3)
    uncertain = _probs(0.45, 0.44, idx=2)
    for _ in range(10):
        pred = engine._build_prediction(uncertain, 1.0)
        assert pred.window_alert is False   # sub-threshold: not an attack

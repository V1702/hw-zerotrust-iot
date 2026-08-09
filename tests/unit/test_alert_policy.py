"""ZT_ALERT_POLICY — the §7 route A alert-DISPATCH flag.

The invariant that matters most is the boring one: **unset must be byte-identical
to the behaviour that existed before the flag**, because the flag decides who
gets paged and a deployment that silently stopped paging would look exactly like
a deployment with nothing to report. That is asserted here against the committed
expression from ``monitoring_pipeline.py`` (``is_attack or window_alert``) over
its whole truth table, not just the two cases a happy path exercises.
"""
from __future__ import annotations

import pytest

from core.ai_defense.alert_policy import (
    POLICY_ANY, POLICY_CONSENSUS, AlertPolicyError, alert_policy_status,
    default_alert_policy, parse_alert_policy, should_dispatch)

TRUTH_TABLE = [(False, False), (False, True), (True, False), (True, True)]


# ----------------------------- parsing ------------------------------------- #
@pytest.mark.parametrize("raw,want", [
    (None, None), ("", None), ("   ", None),
    ("any", POLICY_ANY), ("consensus", POLICY_CONSENSUS),
    ("CONSENSUS", POLICY_CONSENSUS), ("  Any  ", POLICY_ANY),
])
def test_parse_alert_policy_accepts(raw, want):
    assert parse_alert_policy(raw) == want


@pytest.mark.parametrize("raw", ["yes", "10:3", "consensus,any", "none", "off"])
def test_parse_alert_policy_rejects_rather_than_degrading(raw):
    """A mistyped policy must RAISE, never silently fall back.

    Falling back to ``any`` on a typo would page correctly (so nobody would
    notice) while falling back to ``consensus`` would silence the system. Either
    silent behaviour is worse than a startup failure.
    """
    with pytest.raises(AlertPolicyError):
        parse_alert_policy(raw)


def test_default_reads_the_env(monkeypatch):
    monkeypatch.delenv("ZT_ALERT_POLICY", raising=False)
    assert default_alert_policy() is None
    monkeypatch.setenv("ZT_ALERT_POLICY", "consensus")
    assert default_alert_policy() == POLICY_CONSENSUS


# --------------------------- the dispatch rule ----------------------------- #
@pytest.mark.parametrize("policy", [None, POLICY_ANY])
@pytest.mark.parametrize("is_attack,win", TRUTH_TABLE)
def test_unset_and_any_reproduce_the_committed_expression(policy, is_attack, win):
    """``monitoring_pipeline.py`` dispatched on ``is_attack or win``. Still does."""
    assert should_dispatch(policy, is_attack, win) is (is_attack or win)


@pytest.mark.parametrize("is_attack,win", TRUTH_TABLE)
def test_consensus_dispatches_on_the_window_only(is_attack, win):
    assert should_dispatch(POLICY_CONSENSUS, is_attack, win) is win


def test_consensus_withholds_a_lone_attack_window():
    """The whole point, and the whole cost, in one assertion."""
    assert should_dispatch(POLICY_ANY, True, False) is True
    assert should_dispatch(POLICY_CONSENSUS, True, False) is False


# ------------------------------ status ------------------------------------- #
def test_status_is_inert_when_unset(monkeypatch):
    monkeypatch.delenv("ZT_ALERT_POLICY", raising=False)
    assert alert_policy_status() == {"alert_policy": None,
                                     "alert_policy_active": False,
                                     "alert_policy_error": None}


def test_status_reports_a_broken_value_instead_of_raising(monkeypatch):
    """Readiness must be able to REPORT a broken configuration, not die on it."""
    monkeypatch.setenv("ZT_ALERT_POLICY", "sometimes")
    st = alert_policy_status()
    assert st["alert_policy_active"] is False
    assert "AlertPolicyError" in st["alert_policy_error"]


def test_status_marks_consensus_active(monkeypatch):
    monkeypatch.setenv("ZT_ALERT_POLICY", "consensus")
    assert alert_policy_status()["alert_policy_active"] is True


def test_any_is_reported_as_NOT_active(monkeypatch):
    """``any`` is the deployed behaviour, so nothing is being withheld."""
    monkeypatch.setenv("ZT_ALERT_POLICY", "any")
    st = alert_policy_status()
    assert st["alert_policy"] == POLICY_ANY
    assert st["alert_policy_active"] is False


def test_describe_carries_the_inert_keys(monkeypatch):
    """An operator must be able to SEE that pages are being withheld."""
    monkeypatch.delenv("ZT_ALERT_POLICY", raising=False)
    from core.model_registry import describe

    d = describe()
    assert d["alert_policy"] is None
    assert d["alert_policy_active"] is False
    assert d["alert_policy_error"] is None


# ---------------------------- the pipeline --------------------------------- #
class _Engine:
    """Minimal engine: replays a scripted stream of (is_attack, window_alert)."""

    def __init__(self, script):
        self._script = list(script)
        self._i = 0
        self.window = None

    def enable_sliding_window(self, size, threshold):
        self.window = (size, threshold)

    def predict(self, features):
        is_attack, win = self._script[self._i]
        self._i += 1
        return {"class_name": "FAULT" if is_attack else "NO_ATTACK",
                "class_id": 5 if is_attack else 0,
                "confidence": 0.9, "margin": 0.9, "risk_level": "CRITICAL",
                "is_attack": is_attack, "window_alert": win,
                "decision": "block" if is_attack else "allow",
                "timestamp": 0.0, "inference_time_ms": 1.0}


class _FE:
    @staticmethod
    def extract(trace, channel):
        import numpy as np
        return np.zeros(88, dtype="float32")


def _pipeline(script, **kw):
    from types import SimpleNamespace

    from core.ai_defense.monitoring_pipeline import MonitoringPipeline

    pipe = MonitoringPipeline(inference_engine=_Engine(script),
                              feature_extractor=_FE(), **kw)
    for _ in script:
        pipe.process_trace(SimpleNamespace(device_id="dev", samples=None))
    return pipe.get_device_stats("dev")


#: one lone attack window, then a benign one
LONE_ATTACK = [(True, False), (False, False)]


def test_default_pipeline_pages_a_lone_attack_window(monkeypatch):
    monkeypatch.delenv("ZT_ALERT_POLICY", raising=False)
    st = _pipeline(LONE_ATTACK, window_alert=False)
    assert st["alerts"] == 1
    assert st["attacks"] == 1
    assert st["alerts_withheld"] == 0


def test_consensus_pipeline_withholds_it_and_SAYS_SO(monkeypatch):
    """Suppression must be visible in the stats — a silent gag is the real risk."""
    monkeypatch.delenv("ZT_ALERT_POLICY", raising=False)
    st = _pipeline(LONE_ATTACK, window_alert=(10, 3), alert_policy="consensus")
    assert st["alerts"] == 0
    assert st["alerts_withheld"] == 1
    # the DETECTION count is unchanged: the policy routes pages, not verdicts
    assert st["attacks"] == 1


def test_consensus_still_pages_when_the_window_agrees(monkeypatch):
    monkeypatch.delenv("ZT_ALERT_POLICY", raising=False)
    st = _pipeline([(True, True)], window_alert=(10, 3), alert_policy="consensus")
    assert st["alerts"] == 1
    assert st["alerts_withheld"] == 0


def test_consensus_without_a_window_rung_RAISES(monkeypatch):
    """Otherwise the policy would silence alerting outright, in silence."""
    monkeypatch.delenv("ZT_ALERT_POLICY", raising=False)
    with pytest.raises(AlertPolicyError):
        _pipeline(LONE_ATTACK, window_alert=False, alert_policy="consensus")


def test_env_armed_policy_reaches_the_pipeline(monkeypatch):
    """The flag is read at construction; nothing else has to be passed."""
    monkeypatch.setenv("ZT_ALERT_POLICY", "consensus")
    st = _pipeline(LONE_ATTACK, window_alert=(10, 3))
    assert st["alerts"] == 0
    assert st["alerts_withheld"] == 1

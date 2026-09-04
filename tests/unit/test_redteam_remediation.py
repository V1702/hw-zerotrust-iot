"""Tests for the red-team remediation flags (2026-09-04).

Covers the three flags added to close the audit's benign-side blocker and its
two consensus-rung evasions:

    ZT_DESPECKLE          impulse repair (blocker 1)
    ZT_WINDOW_ALERT_LONG  long-horizon companion rung (NV-5)
    ZT_WARMUP_ALERT       make the warm-up blind spot page (NV-4)

Every one of them defaults OFF, and the first test in each group is that OFF is
identical to the behaviour that shipped before.
"""
from __future__ import annotations

import numpy as np
import pytest

from core.ai_defense.warmup_exclude import (default_warmup_alert, parse_warmup_alert,
                                            warmup_alert_status)
from core.ai_defense.window_alert import (default_window_alert_long,
                                          parse_window_alert_long,
                                          window_alert_long_status)
from core.sidechannel.despeckle import (DEFAULT_K, DEFAULT_MAX_RUN, Despeckler,
                                        default_despeckle, despeckle_status,
                                        parse_despeckle)

TRACE_LEN = 2000


def _carrier(B=4, n=TRACE_LEN, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    sig = 1.6 + 0.028 * np.sin(2 * np.pi * t / 64.0)
    return (sig[None, :] + rng.normal(0.0, 0.175, (B, n))).astype(np.float32)


# --------------------------------------------------------------------------- #
# ZT_DESPECKLE
# --------------------------------------------------------------------------- #
def test_despeckle_unset_is_off(monkeypatch):
    monkeypatch.delenv("ZT_DESPECKLE", raising=False)
    assert default_despeckle() is None
    assert despeckle_status() == {"despeckle": None, "despeckle_active": False,
                                  "despeckle_error": None}


@pytest.mark.parametrize("value", ["", "   ", None])
def test_despeckle_blank_is_none(value):
    assert parse_despeckle(value) is None


@pytest.mark.parametrize("value", ["on", "1", "true", "YES"])
def test_despeckle_truthy_uses_pinned_default(value):
    ds = parse_despeckle(value)
    assert (ds.k, ds.max_run) == (DEFAULT_K, DEFAULT_MAX_RUN)


@pytest.mark.parametrize("value", ["off", "0", "false", "NO"])
def test_despeckle_explicit_off(value):
    assert parse_despeckle(value) is None


def test_despeckle_explicit_pair():
    ds = parse_despeckle("4.5:1")
    assert ds.k == 4.5 and ds.max_run == 1


@pytest.mark.parametrize("value", ["6", "6:2:1", "x:2", "6:y", "0:2", "6:0"])
def test_despeckle_malformed_raises(value):
    with pytest.raises(ValueError):
        parse_despeckle(value)


def test_despeckle_max_run_may_not_eat_the_fault_transient():
    """max_run >= the median support would erase the 4-sample FAULT excursion."""
    with pytest.raises(ValueError, match="run-length guard"):
        parse_despeckle("6:5")


def test_despeckle_status_reports_a_broken_value_instead_of_raising(monkeypatch):
    monkeypatch.setenv("ZT_DESPECKLE", "not-a-pair")
    st = despeckle_status()
    assert st["despeckle_active"] is False
    assert "ValueError" in st["despeckle_error"]


def test_despeckle_removes_isolated_impulses():
    x = _carrier(seed=1).astype(np.float64)
    spiked = x.copy()
    spiked[:, 500] += 4.0          # isolated 1-sample impulse
    out = Despeckler().apply(spiked)
    # the impulse is gone, and the rest of the trace is untouched
    assert abs(out[0, 500] - x[0, 500]) < 0.5
    untouched = np.setdiff1d(np.arange(x.shape[1]), np.arange(495, 506))
    assert np.allclose(out[0, untouched], spiked[0, untouched], atol=1e-5)


def test_despeckle_preserves_a_multi_sample_fault_excursion():
    """The whole design: run length, not amplitude, is the discriminator."""
    x = _carrier(seed=2).astype(np.float64)
    faulted = x.copy()
    faulted[:, 800:804] -= 2.5     # a 4-sample FAULT plateau, as gen_fault writes
    faulted[:, 804:808] += 1.8
    out = Despeckler().apply(faulted)
    assert np.allclose(out[0, 800:808], faulted[0, 800:808], atol=1e-4)


def test_despeckle_shape_and_dtype_round_trip():
    ds = Despeckler()
    one = ds.apply(_carrier(B=1)[0])
    many = ds.apply(_carrier(B=3))
    assert one.shape == (TRACE_LEN,) and one.dtype == np.float32
    assert many.shape == (3, TRACE_LEN) and many.dtype == np.float32


def test_despeckle_is_deterministic():
    x = _carrier(seed=3)
    ds = Despeckler()
    assert np.array_equal(ds.apply(x), ds.apply(x))


def test_repaired_fraction_is_zero_on_a_clean_carrier():
    assert Despeckler().repaired_fraction(_carrier(seed=4)) < 0.01


# --------------------------------------------------------------------------- #
# ZT_DESPECKLE wiring: OFF must be identity on both feature paths
# --------------------------------------------------------------------------- #
def test_raw_ingest_off_is_identity(monkeypatch):
    monkeypatch.delenv("ZT_DESPECKLE", raising=False)
    from core.ai_defense.raw_ingest import features_from_raw
    from models.training_data.generate_dataset import batch_power_features

    x = _carrier(B=4, seed=5)
    feats, meta = features_from_raw(x, feature_version=2)
    assert meta["despeckle_active"] is False
    assert np.array_equal(feats, batch_power_features(x, 2))


def test_raw_ingest_reports_the_repaired_fraction_when_armed():
    from core.ai_defense.raw_ingest import features_from_raw

    x = _carrier(B=4, seed=6).astype(np.float64)
    x[:, 700] += 5.0
    _, meta = features_from_raw(x, feature_version=2, despeckle=Despeckler())
    assert meta["despeckle_active"] is True
    assert meta["despeckle_repaired_fraction"] > 0.0


def test_feature_extractor_off_is_identity(monkeypatch):
    monkeypatch.delenv("ZT_DESPECKLE", raising=False)
    from core.sidechannel.feature_extractor import FeatureExtractor
    from models.training_data.generate_dataset import batch_power_features

    x = _carrier(B=1, seed=7)
    fe = FeatureExtractor(feature_version=2)
    assert fe.despeckle is None
    assert fe.last_repaired_fraction == 0.0
    got = fe.extract(x[0], "power")
    assert np.allclose(got, batch_power_features(x, 2)[0], atol=1e-5)


def test_feature_extractor_applies_despeckle_when_passed_one():
    from core.sidechannel.feature_extractor import FeatureExtractor

    x = _carrier(B=1, seed=8).astype(np.float64)
    x[0, 900] += 6.0
    fe = FeatureExtractor(feature_version=2, despeckle=Despeckler())
    fe.extract(x[0], "power")
    assert fe.last_repaired_fraction > 0.0


# --------------------------------------------------------------------------- #
# ZT_WINDOW_ALERT_LONG (NV-5)
# --------------------------------------------------------------------------- #
def test_long_rung_unset_is_off(monkeypatch):
    monkeypatch.delenv("ZT_WINDOW_ALERT_LONG", raising=False)
    assert default_window_alert_long() is None
    st = window_alert_long_status()
    assert st["window_alert_long_active"] is False


def test_long_rung_parses():
    assert parse_window_alert_long("100:8") == (100, 8)


@pytest.mark.parametrize("value", ["100", "a:8", "100:b", "8:100", "0:1", "100:0"])
def test_long_rung_malformed_raises(value):
    with pytest.raises(ValueError):
        parse_window_alert_long(value)


def test_long_rung_error_names_its_own_variable():
    with pytest.raises(ValueError, match="ZT_WINDOW_ALERT_LONG"):
        parse_window_alert_long("nope")


def test_long_rung_status_reports_a_broken_value(monkeypatch):
    monkeypatch.setenv("ZT_WINDOW_ALERT_LONG", "8:100")
    st = window_alert_long_status()
    assert st["window_alert_long_active"] is False
    assert "ValueError" in st["window_alert_long_error"]


def test_engine_long_window_is_independent_of_the_short_rung():
    """The 10:3 rung is evidence-backed and must not move; the long rung is a
    separate deque with its own threshold."""
    from core.ai_defense.inference_engine import InferenceEngine

    eng = InferenceEngine.__new__(InferenceEngine)
    from collections import deque
    eng._window = None
    eng._win_threshold = 0
    eng._long_window = None
    eng._long_threshold = 0
    eng.enable_long_window(10, 4)
    # the short rung is untouched by arming the long one
    assert eng._window is None
    fires = [eng._update_long_window(True) for _ in range(4)]
    assert fires == [False, False, False, True]


def test_engine_long_window_is_inert_until_armed():
    from core.ai_defense.inference_engine import InferenceEngine

    eng = InferenceEngine.__new__(InferenceEngine)
    eng._long_window = None
    eng._long_threshold = 0
    assert eng._update_long_window(True) is False


# --------------------------------------------------------------------------- #
# ZT_WARMUP_ALERT (NV-4)
# --------------------------------------------------------------------------- #
def test_warmup_alert_unset_is_off(monkeypatch):
    monkeypatch.delenv("ZT_WARMUP_ALERT", raising=False)
    assert default_warmup_alert() is None
    assert warmup_alert_status()["warmup_alert_active"] is False


def test_warmup_alert_parses():
    assert parse_warmup_alert("3") == 3


@pytest.mark.parametrize("value", ["x", "0", "-1", "2.5"])
def test_warmup_alert_malformed_raises(value):
    with pytest.raises(ValueError):
        parse_warmup_alert(value)


def test_warmup_alert_status_reports_a_broken_value(monkeypatch):
    monkeypatch.setenv("ZT_WARMUP_ALERT", "soon")
    st = warmup_alert_status()
    assert st["warmup_alert_active"] is False
    assert "ValueError" in st["warmup_alert_error"]


def test_warmup_alert_status_when_armed(monkeypatch):
    monkeypatch.setenv("ZT_WARMUP_ALERT", "3")
    st = warmup_alert_status()
    assert st["warmup_alert_active"] is True
    assert st["warmup_alert_threshold"] == 3


# --------------------------------------------------------------------------- #
# Regression: despeckle must be BIT-EXACT on every sample it does not repair.
# A blanket astype(np.float32) in Despeckler.apply() perturbed the last mantissa
# bit of every sample even when zero samples were repaired, which silently broke
# the streaming-vs-batch byte-equivalence contract in test_feature_extractor_v2.
# --------------------------------------------------------------------------- #
def test_despeckle_is_bit_exact_when_it_repairs_nothing():
    import numpy as np
    from core.sidechannel.despeckle import Despeckler

    rng = np.random.default_rng(0)
    x = rng.normal(0.0, 1.0, (4, 2000))
    out = Despeckler(k=6.0, max_run=2).apply(x)
    assert out.dtype == x.dtype, "despeckle must not change dtype"
    assert np.array_equal(out, x), "clean input must come back bit-identical"


def test_despeckle_leaves_untouched_samples_bit_exact():
    import numpy as np
    from core.sidechannel.despeckle import Despeckler

    rng = np.random.default_rng(1)
    x = rng.normal(0.0, 1.0, (3, 2000))
    spiked = x.copy()
    spiked[0, 100] += 40.0
    out = Despeckler(k=6.0, max_run=2).apply(spiked)
    # Row 0 carries the injected impulse and nothing else may move with it.
    # (Other rows may still carry their own genuine Gaussian-tail outliers,
    # so this asserts on the row whose ground truth we control.)
    changed = np.flatnonzero(out[0] != spiked[0])
    assert changed.tolist() == [100], f"only the impulse may move, got {changed.tolist()}"
    assert out.dtype == spiked.dtype

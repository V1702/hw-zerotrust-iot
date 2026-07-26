"""Unit tests — 88-dim feature_version=2 contract (Workstream B2).

The live ``FeatureExtractor`` and the offline training/eval stack MUST agree
bit-for-bit on the 88-dim contract, or v6 is served features it was never
trained on. ``batch_power_features(X, feature_version=2)`` in
``models/training_data/generate_dataset.py`` is the source of truth; the runtime
carries an exact clone of ``_spectral_extra_features`` to avoid depending on the
training stack. These tests are what keeps the clone honest — the acceptance
bar from the handoff is byte-equality, not "close".
"""
from __future__ import annotations

import numpy as np
import pytest

from core.sidechannel.feature_extractor import (
    FeatureExtractor, POWER_DIM, POWER_DIM_V2,
)
from core.sidechannel.power_monitor import PowerMonitor

from models.training_data.generate_dataset import batch_power_features


def _traces(n: int = 8, length: int = 2000, seed: int = 20260726) -> np.ndarray:
    """Assorted signal shapes: noise, tonal, comb, 1/f-ish, DC-offset, flat."""
    rng = np.random.default_rng(seed)
    t = np.arange(length, dtype=np.float64)
    rows = [
        rng.standard_normal(length),                                  # white
        np.sin(2 * np.pi * 0.013 * t) + 0.1 * rng.standard_normal(length),
        sum(np.sin(2 * np.pi * f * t) for f in (0.05, 0.10, 0.15, 0.20)),  # comb
        np.cumsum(rng.standard_normal(length)) / 50.0,                # brown/1-f
        3.3 + 0.01 * rng.standard_normal(length),                     # DC offset
        np.zeros(length),                                             # degenerate
        np.abs(rng.standard_normal(length)) * 1e-6,                   # tiny scale
        rng.standard_normal(length) * 1e3,                            # large scale
    ]
    return np.asarray(rows[:n], dtype=np.float64)


# --------------------------------------------------------------------------- #
# Version plumbing
# --------------------------------------------------------------------------- #
def test_default_is_v1_80dim(monkeypatch):
    """B2 must not flip the default; B3 owns the cutover. Env is cleared so this
    asserts the DEFAULT, not whatever ZT_MODEL_VERSION the suite runs under."""
    for k in ("ZT_MODEL_VERSION", "ZT_MODEL_PATH", "ZT_FEATURE_VERSION"):
        monkeypatch.delenv(k, raising=False)
    fe = FeatureExtractor()
    assert fe.feature_version == 1
    assert fe.power_dim == POWER_DIM == 80
    assert fe.extract(_traces(1)[0], "power").shape == (80,)


def test_v2_emits_88dim():
    fe = FeatureExtractor(feature_version=2)
    assert fe.power_dim == POWER_DIM_V2 == 88
    feats = fe.extract(_traces(1)[0], "power")
    assert feats.shape == (88,)
    assert feats.dtype == np.float32
    assert np.isfinite(feats).all()


def test_v2_is_a_strict_extension_of_v1():
    """The first 80 dims must be untouched — v1/v2/v3 models keep working."""
    sig = _traces(1)[0]
    v1 = FeatureExtractor(feature_version=1).extract(sig, "power")
    v2 = FeatureExtractor(feature_version=2).extract(sig, "power")
    assert np.array_equal(v1, v2[:80])


def test_unsupported_version_rejected():
    with pytest.raises(ValueError):
        FeatureExtractor(feature_version=3)


def test_other_trace_types_unaffected_by_version():
    sig = _traces(1)[0]
    for tt, dim in (("timing", 20), ("em", 72)):
        a = FeatureExtractor(feature_version=1).extract(sig, tt)
        b = FeatureExtractor(feature_version=2).extract(sig, tt)
        assert a.shape == (dim,)
        assert np.array_equal(a, b)


# --------------------------------------------------------------------------- #
# THE acceptance bar: byte-equality with the offline contract
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("version,dim", [(1, 80), (2, 88)])
def test_byte_matches_batch_power_features(version, dim):
    X = _traces()
    fe = FeatureExtractor(feature_version=version)
    live = np.vstack([fe.extract(row, "power") for row in X])
    offline = batch_power_features(X, feature_version=version)

    assert live.shape == offline.shape == (len(X), dim)
    for i in range(len(X)):
        assert np.array_equal(live[i], offline[i]), (
            f"row {i} differs; first bad dim="
            f"{int(np.flatnonzero(live[i] != offline[i])[0])} "
            f"live={live[i][live[i] != offline[i]][:3]} "
            f"offline={offline[i][live[i] != offline[i]][:3]}")


def test_byte_matches_on_real_monitor_traces():
    """Same bar, but on traces from the live PowerMonitor rather than synthetic
    fixtures — the extractor's actual production input."""
    pm = PowerMonitor(sampling_rate=1_000_000)
    traces = [pm.simulate_normal_operation(f"dev{i}", duration_ms=2.0) for i in range(2)]
    traces += [pm.simulate_spa_attack(f"dev{i}", duration_ms=2.0) for i in range(2)]
    traces += [pm.simulate_dpa_attack(f"dev{i}", duration_ms=2.0) for i in range(2)]

    fe = FeatureExtractor(feature_version=2)
    live = np.vstack([fe.extract(t, "power") for t in traces])
    X = np.asarray([np.asarray(t.samples, dtype=np.float64) for t in traces])
    offline = batch_power_features(X, feature_version=2)

    assert live.shape == (len(traces), 88)
    assert np.array_equal(live, offline)


def test_batch_extract_v2():
    X = _traces(4)
    fe = FeatureExtractor(feature_version=2)
    out = fe.batch_extract(list(X), "power")
    assert out.shape == (4, 88)
    assert np.array_equal(out, batch_power_features(X, feature_version=2))

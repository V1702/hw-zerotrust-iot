"""Unit tests — side-channel monitors and feature extractor (Phase 5)."""
from __future__ import annotations

import numpy as np
import pytest

from core.sidechannel.power_monitor import PowerMonitor, PowerTrace
from core.sidechannel.timing_monitor import TimingMonitor, TimingMeasurement
from core.sidechannel.em_monitor import EMMonitor, EMTrace
from core.sidechannel.feature_extractor import (
    FeatureExtractor, POWER_DIM, TIMING_DIM, EM_DIM,
)


# --------------------------------------------------------------------------- #
# PowerMonitor
# --------------------------------------------------------------------------- #
@pytest.fixture()
def pm():
    return PowerMonitor(sampling_rate=1_000_000)


def test_power_normal_shape(pm):
    tr = pm.simulate_normal_operation("dev")
    assert isinstance(tr, PowerTrace)
    assert len(tr.samples) == 10_000          # 10 ms @ 1 MHz
    assert tr.sampling_rate == 1_000_000
    assert tr.metadata["attack"] == "none"


def test_power_collect_trace_and_batch(pm):
    tr = pm.collect_trace("dev", 5.0, "aes_encrypt")
    assert len(tr.samples) == 5_000
    batch = pm.collect_batch("dev", 4, "sha256", duration_ms=1.0)
    assert len(batch) == 4 and all(len(t.samples) == 1_000 for t in batch)


def test_power_attacks_differ_from_normal(pm):
    normal = pm.simulate_normal_operation("dev").samples
    for sim in (pm.simulate_spa_attack, pm.simulate_dpa_attack,
                pm.simulate_fault_injection):
        atk = sim("dev").samples
        assert atk.shape == normal.shape
        assert np.abs(atk.mean() - normal.mean()) > 1e-4 or atk.std() != normal.std()


def test_power_fault_has_glitch(pm):
    atk = pm.simulate_fault_injection("dev").samples
    assert atk.min() < pm.simulate_normal_operation("dev").samples.min()


def test_power_preprocess_normalised(pm):
    tr = pm.simulate_dpa_attack("dev")
    pre = pm.preprocess(tr)
    assert pre.metadata["preprocessed"] is True
    assert np.all(np.abs(pre.samples) <= 1.0 + 1e-6)


def test_power_preprocess_short_signal(pm):
    tr = pm.collect_trace("dev", 0.003, "idle")   # ~3 samples, skips savgol
    pre = pm.preprocess(tr)
    assert np.all(np.isfinite(pre.samples))


# --------------------------------------------------------------------------- #
# TimingMonitor
# --------------------------------------------------------------------------- #
@pytest.fixture()
def tm():
    return TimingMonitor()


def test_timing_measure_operation(tm):
    m = tm.measure_operation("dev", lambda: sum(range(100)), n_samples=50)
    assert isinstance(m, TimingMeasurement)
    assert m.mean_ns > 0 and m.max_ns >= m.min_ns
    assert len(m.samples) == 50 and len(m.histogram) == 8


def test_timing_anomaly_detection(tm):
    baseline = tm.measure_operation("dev", lambda: sum(range(50)), n_samples=100)
    slow = tm.measure_operation("dev", lambda: [x * x for x in range(400)], n_samples=100)
    # markedly different workloads should trip Welch's t-test
    assert tm.detect_timing_anomaly(slow, baseline) is True


def test_timing_no_anomaly_same_dist(tm):
    a = tm.collect_baseline("dev", 600)
    b = tm.collect_baseline("dev", 600)
    # identical distributions -> wrap as measurements for the t-test
    ma = TimingMeasurement("dev", "x", a.mean_ns, a.std_ns, a.samples.min(),
                           a.samples.max(), a.samples, np.histogram(a.samples, 8)[0])
    mb = TimingMeasurement("dev", "x", b.mean_ns, b.std_ns, b.samples.min(),
                           b.samples.max(), b.samples, np.histogram(b.samples, 8)[0])
    assert tm.detect_timing_anomaly(ma, mb) is False


def test_timing_attack_simulation(tm):
    tr = tm.simulate_timing_attack("dev", secret_length=32)
    assert len(tr.samples) >= 64 and tr.attack == "timing"
    assert tr.samples.std() > 0


def test_cache_timing_bimodal(tm):
    tr = tm.simulate_cache_timing("dev")
    assert tr.attack == "cache_timing"
    # hit (~45ns) and miss (~220ns) populations -> wide spread
    assert tr.samples.max() - tr.samples.min() > 100


def test_timing_baseline(tm):
    base = tm.collect_baseline("dev", n_samples=500)
    assert len(base.samples) == 500 and base.std_ns > 0


# --------------------------------------------------------------------------- #
# EMMonitor
# --------------------------------------------------------------------------- #
@pytest.fixture()
def em():
    return EMMonitor(sampling_rate=2_000_000)


def test_em_collect_and_normal(em):
    tr = em.collect_em_trace("dev", 5.0)
    assert isinstance(tr, EMTrace)
    assert len(tr.samples) == 10_000          # 5 ms @ 2 MHz


def test_em_attack_has_strong_peak(em):
    normal = em.simulate_normal_em("dev")
    attack = em.simulate_em_attack("dev")
    assert attack.attack == "em"
    assert np.abs(attack.samples).max() > np.abs(normal.samples).max()


def test_em_frequency_spectrum(em):
    spec = em.get_frequency_spectrum(em.simulate_em_attack("dev"))
    assert len(spec["frequencies"]) == len(spec["amplitudes"]) > 0
    assert isinstance(spec["peaks"], list)
    assert len(spec["peaks"]) >= 1                    # leakage tone detected


# --------------------------------------------------------------------------- #
# FeatureExtractor
# --------------------------------------------------------------------------- #
@pytest.fixture()
def fe():
    # Pinned to the 80-dim v1 contract these tests were written against, so they
    # keep testing it regardless of what ZT_MODEL_VERSION the suite runs under.
    # The 88-dim v2 contract has its own file: tests/unit/test_feature_extractor_v2.py.
    return FeatureExtractor(feature_version=1)


def test_feature_power_dim(fe, pm):
    feats = fe.extract(pm.simulate_normal_operation("dev"), "power")
    assert feats.shape == (POWER_DIM,) == (80,)
    assert feats.dtype == np.float32
    assert np.all(np.isfinite(feats))


def test_feature_timing_dim(fe, tm):
    feats = fe.extract(tm.simulate_timing_attack("dev"), "timing")
    assert feats.shape == (TIMING_DIM,) == (20,)
    assert np.all(np.isfinite(feats))


def test_feature_em_dim(fe, em):
    feats = fe.extract(em.simulate_em_attack("dev"), "em")
    assert feats.shape == (EM_DIM,) == (72,)
    assert np.all(np.isfinite(feats))


def test_feature_accepts_raw_array(fe):
    feats = fe.extract(np.random.default_rng(0).normal(1.2, 0.3, 4096), "power")
    assert feats.shape == (80,)


def test_feature_unknown_type_raises(fe, pm):
    with pytest.raises(ValueError):
        fe.extract(pm.simulate_normal_operation("dev"), "bogus")


def test_feature_attack_vs_normal_differ(fe, pm):
    normal = fe.extract(pm.simulate_normal_operation("dev"), "power")
    dpa = fe.extract(pm.simulate_dpa_attack("dev"), "power")
    assert np.abs(normal - dpa).mean() > 0.01


def test_feature_blocks_directly(fe):
    rng = np.random.default_rng(1)
    sig = rng.normal(0.0, 1.0, 2048)
    assert fe._fft_features(sig, 64).shape == (64,)
    assert fe._dwt_features(sig).shape == (8,)
    assert fe._statistical_features(sig).shape == (12,)
    assert fe._histogram_features(sig, 8).shape == (8,)
    assert fe._spectral_features(sig).shape == (8,)
    assert np.isfinite(fe._compute_snr(sig))
    assert np.isfinite(fe._compute_thd(sig))


def test_feature_dwt_short_signal(fe):
    assert fe._dwt_features(np.array([1.0, 2.0, 3.0])).shape == (8,)


def test_feature_normalize(fe, pm):
    feats = fe.extract(pm.simulate_normal_operation("dev"), "power")
    norm = fe.normalize(feats)
    assert norm.shape == feats.shape
    assert np.all(np.isfinite(norm))
    assert abs(float(norm.mean())) < 1e-5             # zero-centred


def test_feature_batch_extract(fe, pm):
    traces = [pm.simulate_normal_operation("dev") for _ in range(5)]
    out = fe.batch_extract(traces, "power")
    assert out.shape == (5, 80)

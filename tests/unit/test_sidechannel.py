"""Unit tests — side-channel monitors and feature extractor."""
import pytest
import numpy as np


def test_power_monitor_capture(sample_trace):
    from core.sidechannel.power_monitor import PowerMonitor
    pm = PowerMonitor("dev_001")
    trace = pm.capture(1000)
    assert trace.shape == (1000,)
    assert trace.dtype == np.float32


def test_power_monitor_baseline_power(sample_trace):
    from core.sidechannel.power_monitor import PowerMonitor
    pm = PowerMonitor("dev_001")
    trace = pm.capture(10000)
    assert 0.5 < trace.mean() < 5.0  # reasonable idle power range


def test_timing_monitor_measure():
    from core.sidechannel.timing_monitor import TimingMonitor
    import time
    tm = TimingMonitor("dev_001")
    with tm.measure("aes_enc"):
        time.sleep(0.001)
    stats = tm.get_stats("aes_enc")
    assert stats["count"] == 1
    assert stats["mean_ns"] > 500_000  # > 0.5ms


def test_timing_anomaly_detection():
    from core.sidechannel.timing_monitor import TimingMonitor
    import time
    tm = TimingMonitor("dev_001")
    tm.JITTER_THRESHOLD_NS = 100
    for i in range(5):
        with tm.measure("op"):
            time.sleep(0.0001 * (i + 1))
    assert tm.detect_anomaly("op")


def test_em_monitor_capture():
    from core.sidechannel.em_monitor import EMMonitor
    em = EMMonitor("dev_001")
    trace = em.capture(5000)
    assert trace.shape == (5000,)
    freqs, power = em.get_power_spectrum(trace)
    assert len(freqs) > 0


def test_feature_extractor_shape(sample_trace, feature_extractor):
    features = feature_extractor.extract(sample_trace)
    assert features.shape == (256,)
    assert features.dtype == np.float32


def test_feature_extractor_batch(feature_extractor):
    batch = np.random.default_rng(0).normal(1.2, 0.3, (10, 10000)).astype(np.float32)
    out = feature_extractor.batch_extract(batch)
    assert out.shape == (10, 256)


def test_attack_vs_normal_features_differ(sample_trace, attack_trace, feature_extractor):
    normal_f = feature_extractor.extract(sample_trace)
    attack_f = feature_extractor.extract(attack_trace)
    diff = np.abs(normal_f - attack_f).mean()
    assert diff > 0.01  # features must differ for DPA signal

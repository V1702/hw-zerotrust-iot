"""Integration — the RAW silicon front-end in the LIVE path (Workstream B5).

The defect is measured, not hypothetical. ``vlsi/reports/v5rs_realsilicon_
zerotrust_ai_v6.json`` records the RAW regime on 213 real benign Nexys A7-50T
windows at false_positive_rate 1.0, every window classified UNKNOWN, because the
on-chip sensor emits RO edge counts (DC ~2860 LSB, ripple < 2 LSB) while the
detector was conditioned on synthetic benign moments ~1.6 / ~0.18. The offline
bridge showed the calibrated affine map fixes it (FP 0.0094).

These tests assert the fix survives the LIVE path — real capture CSV ->
FeatureExtractor -> InferenceEngine -> AttackClassifier — rather than only the
offline bridge, and that the front-end stays off unless explicitly enabled.
"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pytest

# R1 close-out 2: an explicit calibration is accepted only with the full
# (serial, bitstream) pair it is registered for -- here the v84 pair.
def _arm(monkeypatch, path):
    monkeypatch.setenv("ZT_BOARD_SERIAL", "210292B578F2A")
    monkeypatch.setenv("ZT_BITSTREAM_SHA256",
                       "f0e5d376bc0b0e2c4f207f7f15540b728ad4d3eef99d55907311ad015556e10e")
    monkeypatch.setenv("ZT_RAW_FRONTEND", path)


from core.sidechannel.feature_extractor import FeatureExtractor

ROOT = Path(__file__).resolve().parents[2]
CALIB = ROOT / "vlsi" / "reports" / "frontend_calibration.json"
FACTOR3 = ROOT / "vlsi" / "reports" / "factor3_runs"
# Held out from calibration by vlsi/sca/calibrate_frontend.py (RF-6 disjointness):
# calibration used run01/02/03, so evaluating here on run06/08/11 keeps the
# front-end honest — it never saw these samples.
EVAL_RUNS = ["run06.csv", "run08.csv", "run11.csv"]

WIN_LEN, WIN_STRIDE, RESAMPLE_LEN = 128, 64, 2000


def _load_strobed(path: Path) -> np.ndarray:
    with open(path, newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("dbg_strobe") == "1"]
    return np.array([int(r["dbg_sample[15:0]"]) for r in rows], dtype=np.float64)


def _real_benign_windows() -> np.ndarray:
    """Real benign silicon windows, resampled to the model's trace length."""
    seqs = []
    for name in EVAL_RUNS:
        p = FACTOR3 / name
        if not p.exists():
            pytest.skip(f"real capture missing: {p}")
        seqs.append(_load_strobed(p))
    wins = []
    for s in seqs:
        for i in range(0, max(0, len(s) - WIN_LEN + 1), WIN_STRIDE):
            wins.append(s[i:i + WIN_LEN])
    if not wins:
        pytest.skip("no full windows in the held-out real captures")
    w = np.asarray(wins, dtype=np.float64)
    # linear resample to the trace length the detector expects
    src = np.linspace(0.0, 1.0, w.shape[1])
    dst = np.linspace(0.0, 1.0, RESAMPLE_LEN)
    return np.asarray([np.interp(dst, src, row) for row in w], dtype=np.float64)


@pytest.fixture(scope="module")
def real_benign() -> np.ndarray:
    if not CALIB.exists():
        pytest.skip(f"calibration artefact missing: {CALIB}")
    return _real_benign_windows()


# --------------------------------------------------------------------------- #
# Default: OFF
# --------------------------------------------------------------------------- #
def test_frontend_off_by_default(monkeypatch):
    monkeypatch.delenv("ZT_RAW_FRONTEND", raising=False)
    assert FeatureExtractor().raw_frontend is None


def test_off_leaves_features_bit_identical(monkeypatch):
    """Enabling nothing must change nothing for synthetic/simulated deployments."""
    monkeypatch.delenv("ZT_RAW_FRONTEND", raising=False)
    sig = np.random.default_rng(7).normal(1.6, 0.18, 2000)
    a = FeatureExtractor(feature_version=2).extract(sig, "power")
    _arm(monkeypatch, str(CALIB))
    if not CALIB.exists():
        pytest.skip("calibration artefact missing")
    b = FeatureExtractor(feature_version=2, raw_frontend=None).extract(sig, "power")
    assert not np.array_equal(a, b), "front-end enabled but features unchanged"
    # explicit opt-out still wins over the env
    c = FeatureExtractor(feature_version=2, raw_frontend=False).extract(sig, "power")
    assert np.array_equal(a, c)


# --------------------------------------------------------------------------- #
# THE field defect
# --------------------------------------------------------------------------- #
@pytest.mark.integration
def test_raw_silicon_false_positive_storm_is_fixed(monkeypatch, real_benign):
    """RAW -> ~all UNKNOWN; with the front-end -> mostly NO_ATTACK.

    Same real captures, same model, same live code path; the only difference is
    the pre-feature calibration stage.
    """
    from core.ai_defense.attack_classifier import AttackClassifier
    from core.ai_defense.inference_engine import InferenceEngine
    from core.model_registry import active_spec

    monkeypatch.setenv("ZT_MODEL_VERSION", "v6")
    if not active_spec().open_set:
        pytest.skip("closed-set model")

    engine = InferenceEngine(confidence_threshold=0.5)
    engine.load_model()
    clf = AttackClassifier(inference_engine=engine, confidence_threshold=0.5)

    def rate(fe, name):
        feats = np.vstack([fe.extract(w, "power") for w in real_benign])
        names = [clf.classify(f).attack_type.name for f in feats]
        return sum(n == name for n in names) / len(names)

    monkeypatch.delenv("ZT_RAW_FRONTEND", raising=False)
    raw_fe = FeatureExtractor(feature_version=2)
    assert raw_fe.raw_frontend is None
    raw_unknown = rate(raw_fe, "UNKNOWN")

    _arm(monkeypatch, str(CALIB))
    cal_fe = FeatureExtractor(feature_version=2)
    assert cal_fe.raw_frontend is not None
    cal_no_attack = rate(cal_fe, "NO_ATTACK")

    # the documented defect still reproduces without the front-end
    assert raw_unknown > 0.5, (
        f"RAW regime no longer misfires ({raw_unknown:.3f} UNKNOWN) — the "
        "premise of this test changed; re-derive it from the v5rs report")
    # and the front-end fixes it: real benign silicon reads as benign
    assert cal_no_attack >= 0.90, (
        f"only {cal_no_attack:.3f} of real benign windows -> NO_ATTACK "
        f"(RAW baseline was {raw_unknown:.3f} UNKNOWN)")


# --------------------------------------------------------------------------- #
# Front-end properties must survive the wiring
# --------------------------------------------------------------------------- #
@pytest.mark.integration
def test_transform_is_shape_exact(real_benign):
    """Affine map => Pearson r == 1 per window: no signal shape is destroyed,
    so attack evidence cannot be normalized away."""
    from vlsi.sca.raw_frontend import AffineFrontEnd

    fe = AffineFrontEnd.from_calibration_file(CALIB)
    out = fe.transform(real_benign)
    assert out.shape == real_benign.shape
    for i in range(0, len(real_benign), max(1, len(real_benign) // 10)):
        r = np.corrcoef(real_benign[i], out[i].astype(np.float64))[0, 1]
        assert r > 1 - 1e-9, (i, r)


@pytest.mark.integration
def test_drift_flag_is_advisory_only(monkeypatch, real_benign):
    """CALIB_DRIFT must report, never alter the transform."""
    _arm(monkeypatch, str(CALIB))
    fe = FeatureExtractor(feature_version=2)

    ok = fe.extract(real_benign[0], "power")
    assert fe.last_drift is False

    drifted = real_benign[0] + 500.0            # far beyond drift_k * sd_eff
    out = fe.extract(drifted, "power")
    assert fe.last_drift is True
    # flag raised, transform unchanged: same affine map, so the features are
    # exactly those of the shifted signal, not of a re-centred one
    expect = FeatureExtractor(
        feature_version=2,
        raw_frontend=fe.raw_frontend).extract(drifted, "power")
    assert np.array_equal(out, expect)
    assert not np.array_equal(out, ok)

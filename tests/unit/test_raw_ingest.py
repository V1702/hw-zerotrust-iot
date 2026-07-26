"""Gates FD-5/FD-6/FD-8/FD-9/FD-10 for ``core.ai_defense.raw_ingest`` (Workstream C1).

The load-bearing test in this file is ``test_frontend_none_is_byte_identical``:
it is the proof that wiring the real-silicon front-end into the repo cannot
regress a single synthetic gate, because the default path is literally the same
call every existing harness already makes.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from core.ai_defense.raw_ingest import features_from_raw, load_calibration
from models.training_data.generate_dataset import batch_power_features
from vlsi.sca.raw_frontend import AffineFrontEnd

CALIB = "vlsi/reports/frontend_calibration.json"
SEED = 20260726


def _synthetic_raw(b: int = 4, n: int = 2000) -> np.ndarray:
    """Already-normalised traces, i.e. what EVERY offline gate feeds in."""
    from models.training_data.generate_dataset import gen_normal
    return gen_normal(b, n, np.random.default_rng(SEED))


def _raw_silicon_like(b: int = 4, n: int = 683) -> np.ndarray:
    """RO-count-shaped samples: DC ~2859 LSB, sub-2-LSB quantized ripple.

    Native (non-2000) length on purpose, so the resample stage is exercised.
    """
    rng = np.random.default_rng(SEED + 1)
    return np.round(2859.0 + rng.normal(0.0, 1.5, size=(b, n))).astype(np.float64)


@pytest.fixture(scope="module")
def fe() -> AffineFrontEnd:
    return AffineFrontEnd.from_calibration_file(CALIB)


@pytest.fixture(scope="module")
def fv() -> int:
    """The live feature contract — never hardcoded (§1 invariant 11)."""
    from core.model_registry import active_feature_version
    return active_feature_version()


# ----------------------------------------------------------------- FD-6 ---- #
def test_frontend_none_is_byte_identical(fv):
    """FD-6: the default path is the unchanged extractor call, byte for byte."""
    raw = _synthetic_raw()
    feats, meta = features_from_raw(raw, fv)
    assert np.array_equal(feats, batch_power_features(raw, fv))
    assert meta["frontend_active"] is False
    assert "calib_drift_flags" not in meta


def test_frontend_none_accepts_a_single_trace(fv):
    raw = _synthetic_raw(1)
    feats, _ = features_from_raw(raw[0], fv)
    assert np.array_equal(feats, batch_power_features(raw, fv))
    assert feats.shape[0] == 1


def test_default_feature_version_tracks_the_live_switch(fv):
    """None must resolve from the model switch, not a baked-in width."""
    raw = _synthetic_raw(2)
    a, _ = features_from_raw(raw)
    b, _ = features_from_raw(raw, fv)
    assert np.array_equal(a, b)
    assert a.shape[1] == b.shape[1]


def test_v1_contract_still_reachable_explicitly():
    """The 80-dim rollback contract is not lost by the v6 default."""
    raw = _synthetic_raw(2)
    feats, meta = features_from_raw(raw, 1)
    assert feats.shape[1] == 80
    assert meta["feature_version"] == 1


# ----------------------------------------------------------------- FD-5 ---- #
def test_the_hazard_is_real_and_the_default_avoids_it(fe, fv):
    """Plan §3.1: the map on already-normalised data lands near -338.

    Asserted rather than merely documented, so nobody can 'simplify' the
    explicit-mode design without a red test.
    """
    raw = _synthetic_raw(1)
    poisoned = fe.transform(raw)
    assert poisoned.mean() < -100.0        # catastrophic, by construction
    safe, _ = features_from_raw(raw, fv)   # default path never goes near it
    assert np.array_equal(safe, batch_power_features(raw, fv))


# ------------------------------------------------- real-silicon path ------- #
def test_frontend_matches_the_offline_bridge_ordering(fe, fv):
    """The wrapper reproduces v5rs_raw_eval.frontend_cohorts exactly.

    transform at native length -> resample -> extract. Byte equality, so any
    future reordering inside the wrapper fails here rather than in the field.
    """
    from models.robustness.real_trace_ood import TRACE_LEN, resample_to

    raw = _raw_silicon_like()
    expect = batch_power_features(resample_to(fe.transform(raw), TRACE_LEN), fv)
    feats, meta = features_from_raw(raw, fv, frontend=fe)
    assert np.array_equal(feats, expect)
    assert meta["frontend_active"] is True
    assert meta["native_length"] == raw.shape[1]
    assert meta["frontend_meta"]["mu_dev"] == fe.mu_dev


def test_frontend_accepts_a_calibration_path(fe, fv):
    raw = _raw_silicon_like()
    by_path, meta = features_from_raw(raw, fv, frontend=CALIB)
    by_obj, _ = features_from_raw(raw, fv, frontend=fe)
    assert np.array_equal(by_path, by_obj)
    assert meta["board_serial"].startswith("Digilent 210292B578F2A")


def test_raw_counts_without_the_frontend_are_not_silently_ok(fv):
    """The failure this whole track exists to fix must stay visible.

    Raw RO counts through the default path produce a wildly different feature
    vector than the calibrated path — no code anywhere quietly rescues them.
    """
    raw = _raw_silicon_like()
    uncal, _ = features_from_raw(raw, fv)
    cal, _ = features_from_raw(raw, fv, frontend=CALIB)
    assert not np.allclose(uncal, cal)


# ----------------------------------------------------------------- FD-8 ---- #
def test_determinism(fe, fv):
    raw = _raw_silicon_like()
    a, ma = features_from_raw(raw, fv, frontend=fe)
    b, mb = features_from_raw(raw, fv, frontend=fe)
    assert np.array_equal(a, b)
    assert np.array_equal(ma["calib_drift_flags"], mb["calib_drift_flags"])


# ----------------------------------------------------------------- FD-9 ---- #
def test_missing_calibration_raises(fv):
    with pytest.raises(FileNotFoundError):
        features_from_raw(_raw_silicon_like(), fv, frontend="no/such/calib.json")


def test_malformed_calibration_raises(tmp_path, fv):
    bad = tmp_path / "calib.json"
    d = json.loads(open(CALIB, encoding="utf-8").read())
    d.pop("mu_dev")
    bad.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(KeyError):
        features_from_raw(_raw_silicon_like(), fv, frontend=str(bad))


def test_truncated_calibration_raises(tmp_path, fv):
    bad = tmp_path / "calib.json"
    bad.write_text('{"mu_dev": 2859.0, "sd_dev":', encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        features_from_raw(_raw_silicon_like(), fv, frontend=str(bad))


def test_a_broken_calibration_never_degrades_to_a_no_op(tmp_path, fv):
    """The single most dangerous failure mode: silent identity fallback."""
    with pytest.raises(Exception):
        features_from_raw(_raw_silicon_like(), fv, frontend=str(tmp_path / "gone.json"))


# ---------------------------------------------------------------- FD-10 ---- #
def test_board_serial_mismatch_is_surfaced_not_raised():
    _, info = load_calibration(CALIB, expected_board_serial="Digilent DEADBEEF")
    assert info["board_serial_match"] is False


def test_board_serial_match_is_true_when_it_matches():
    fe0, info = load_calibration(CALIB)
    assert info["board_serial_match"] is None          # unchecked, not False
    _, info2 = load_calibration(CALIB, expected_board_serial=info["board_serial"])
    assert info2["board_serial_match"] is True


def test_board_serial_mismatch_still_transforms(fe, fv):
    """WARN-tier: a shared-lot fleet must keep working (plan §4.5)."""
    raw = _raw_silicon_like()
    feats, meta = features_from_raw(raw, fv, frontend=CALIB,
                                    expected_board_serial="Digilent DEADBEEF")
    assert meta["board_serial_match"] is False
    assert np.array_equal(feats, features_from_raw(raw, fv, frontend=fe)[0])


def test_board_serial_mismatch_logs_at_error():
    from loguru import logger

    seen: list[str] = []
    sink = logger.add(lambda m: seen.append(m), level="ERROR")
    try:
        load_calibration(CALIB, expected_board_serial="Digilent DEADBEEF")
    finally:
        logger.remove(sink)
    assert any("BOARD_SERIAL_MISMATCH" in s for s in seen)


# ------------------------------------------------------------ drift meta --- #
def test_calib_drift_meta_surfaces_and_stays_advisory(fe, fv):
    """A drifted board is flagged, and the transform is IDENTICAL anyway."""
    raw = _raw_silicon_like()
    drifted = raw + 100.0
    feats_d, meta_d = features_from_raw(drifted, fv, frontend=fe)
    _, meta_ok = features_from_raw(raw, fv, frontend=fe)

    assert meta_d["calib_drift_rate"] == 1.0
    assert meta_ok["calib_drift_rate"] == 0.0

    from models.robustness.real_trace_ood import TRACE_LEN, resample_to
    expect = batch_power_features(resample_to(fe.transform(drifted), TRACE_LEN), fv)
    assert np.array_equal(feats_d, expect)   # flag changed nothing


def test_drift_warning_is_logged_once_not_per_window(fe, fv):
    seen: list[str] = []
    from loguru import logger
    sink = logger.add(lambda m: seen.append(m), level="WARNING")
    try:
        features_from_raw(_raw_silicon_like(b=32) + 100.0, fv, frontend=fe)
    finally:
        logger.remove(sink)
    assert sum("CALIB_DRIFT" in s for s in seen) == 1


# ------------------------------------------------- module hygiene ---------- #
def test_module_never_reads_the_environment():
    """Plan §4.2: no ambient switch-on — the module cannot even reach os."""
    import core.ai_defense.raw_ingest as ri
    assert not hasattr(ri, "os")

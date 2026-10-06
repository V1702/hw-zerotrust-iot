"""Unit tests — the ZT_MODEL_VERSION cutover switch (Workstream B3).

Two things must hold at all times:
  1. With no env set, the live stack resolves EXACTLY to the pre-B3 default (v1,
     80-dim, closed-set). The cutover must never happen by accident.
  2. ``ZT_MODEL_VERSION=v1`` is a working one-line rollback from any state.
"""
from __future__ import annotations

import pytest

# R1 close-out 2: an explicit calibration is accepted only with the full
# (serial, bitstream) pair it is registered for -- here the v84 pair.
def _arm(monkeypatch, path):
    monkeypatch.setenv("ZT_BOARD_SERIAL", "210292B578F2A")
    monkeypatch.setenv("ZT_BITSTREAM_SHA256",
                       "f0e5d376bc0b0e2c4f207f7f15540b728ad4d3eef99d55907311ad015556e10e")
    monkeypatch.setenv("ZT_RAW_FRONTEND", path)


from core import model_registry as mr
from core.sidechannel.feature_extractor import FeatureExtractor


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("ZT_MODEL_VERSION", "ZT_MODEL_PATH", "ZT_FEATURE_VERSION",
              "ZT_RAW_FRONTEND", "ZT_BOARD_SERIAL", "ZT_BITSTREAM_SHA256"):
        monkeypatch.delenv(k, raising=False)


# --------------------------------------------------------------------------- #
# Default = unchanged pre-B3 behaviour
# --------------------------------------------------------------------------- #
def test_default_is_v1_closed_set_80dim():
    assert mr.active_version() == "v1"
    assert mr.active_model_path() == "models/trained/zerotrust_ai_v1.tflite"
    assert mr.active_feature_version() == 1
    spec = mr.active_spec()
    assert (spec.n_classes, spec.feature_dim, spec.open_set) == (8, 80, False)
    assert FeatureExtractor().power_dim == 80


def test_v1_artefact_is_never_missing():
    """v1 is THE rollback target; verify_phase12_FINAL.py:68 hardcodes it."""
    from pathlib import Path
    assert Path("models/trained/zerotrust_ai_v1.h5").exists()
    assert Path(mr.REGISTRY["v1"].path()).exists()


# --------------------------------------------------------------------------- #
# The cutover
# --------------------------------------------------------------------------- #
def test_v6_switch_resolves_open_set_88dim(monkeypatch):
    monkeypatch.setenv("ZT_MODEL_VERSION", "v6")
    assert mr.active_version() == "v6"
    assert mr.active_model_path() == "models/trained/zerotrust_ai_v6.tflite"
    assert mr.active_feature_version() == 2
    spec = mr.active_spec()
    assert (spec.n_classes, spec.feature_dim, spec.open_set) == (9, 88, True)
    # the whole point: the extractor follows the model without a second switch
    assert FeatureExtractor().power_dim == 88


def test_rollback_is_one_line(monkeypatch):
    monkeypatch.setenv("ZT_MODEL_VERSION", "v6")
    assert FeatureExtractor().power_dim == 88
    monkeypatch.setenv("ZT_MODEL_VERSION", "v1")     # <-- the rollback
    assert mr.active_model_path() == "models/trained/zerotrust_ai_v1.tflite"
    assert FeatureExtractor().power_dim == 80


def test_feature_width_cannot_silently_disagree_with_the_model(monkeypatch):
    """Every registered model's feature width is what its extractor emits."""
    for version, spec in mr.REGISTRY.items():
        monkeypatch.setenv("ZT_MODEL_VERSION", version)
        assert FeatureExtractor().power_dim == spec.feature_dim, version


def test_unknown_version_rejected(monkeypatch):
    monkeypatch.setenv("ZT_MODEL_VERSION", "v99")
    with pytest.raises(ValueError):
        mr.active_version()


# --------------------------------------------------------------------------- #
# Escape hatches + wiring
# --------------------------------------------------------------------------- #
def test_env_overrides(monkeypatch):
    monkeypatch.setenv("ZT_MODEL_VERSION", "v6")
    monkeypatch.setenv("ZT_MODEL_PATH", "models/trained/zerotrust_ai_v6.h5")
    monkeypatch.setenv("ZT_FEATURE_VERSION", "1")
    assert mr.active_model_path().endswith("v6.h5")
    assert mr.active_feature_version() == 1


def test_explicit_constructor_arg_still_wins(monkeypatch):
    monkeypatch.setenv("ZT_MODEL_VERSION", "v6")
    assert FeatureExtractor(feature_version=1).power_dim == 80


@pytest.mark.parametrize("version", ["v1", "v6"])
def test_call_sites_follow_the_switch(monkeypatch, version):
    """The three hardcoded call sites from the handoff now share one switch."""
    monkeypatch.setenv("ZT_MODEL_VERSION", version)
    expected = f"models/trained/zerotrust_ai_{version}.tflite"

    from core.ai_defense.attack_classifier import AttackClassifier
    from core.ai_defense.inference_engine import InferenceEngine
    from gateway.startup import check_ai_model

    assert AttackClassifier()._model_path == expected
    assert AttackClassifier().get_model_version() == version
    assert str(InferenceEngine().model_path).replace("\\", "/") == expected

    report = check_ai_model()
    assert report["ok"] is True
    assert report["model_version"] == version
    assert report["model_path"] == expected


def test_describe_reports_the_rollback_line(monkeypatch):
    monkeypatch.setenv("ZT_MODEL_VERSION", "v6")
    d = mr.describe()
    assert d["rollback"] == "ZT_MODEL_VERSION=v1"
    assert d["artefact_exists"] is True
    assert d["backend"] == "tflite"


# --------------------------------------------------------------------------- #
# Both cutover flags are visible — a half-applied cutover must not look healthy
# --------------------------------------------------------------------------- #
CALIB = "vlsi/reports/frontend_calibration.json"


def test_describe_reports_the_frontend_flag_off_by_default():
    d = mr.describe()
    assert d["raw_frontend"] is None
    assert d["raw_frontend_active"] is False
    assert d["raw_frontend_error"] is None


def test_describe_reports_the_frontend_flag_when_on(monkeypatch):
    monkeypatch.setenv("ZT_MODEL_VERSION", "v6")
    _arm(monkeypatch, CALIB)
    d = mr.describe()
    assert d["raw_frontend"] == CALIB
    assert d["raw_frontend_active"] is True
    assert d["raw_frontend_error"] is None
    assert d["raw_frontend_gain"] > 0


def test_half_applied_cutover_is_distinguishable(monkeypatch):
    """v6 WITHOUT the front-end measured FP 1.0 on real silicon (B5). An
    operator must be able to see that state, not infer it."""
    monkeypatch.setenv("ZT_MODEL_VERSION", "v6")
    half = mr.describe()
    _arm(monkeypatch, CALIB)
    full = mr.describe()
    assert half["model_version"] == full["model_version"] == "v6"
    assert half["raw_frontend_active"] is False
    assert full["raw_frontend_active"] is True


def test_broken_frontend_fails_readiness_instead_of_falling_back(monkeypatch):
    """Configured-but-unloadable must NOT silently serve the uncalibrated path."""
    from gateway.startup import check_ai_model

    monkeypatch.setenv("ZT_MODEL_VERSION", "v6")
    _arm(monkeypatch, "vlsi/reports/does_not_exist.json")

    d = mr.describe()                       # describe() itself never raises
    assert d["raw_frontend_active"] is False
    assert "UnregisteredCalibrationError" in d["raw_frontend_error"]

    report = check_ai_model()
    assert report["ok"] is False
    assert "does_not_exist.json" in report["detail"]

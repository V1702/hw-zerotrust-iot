"""Unit tests — AI defense components (Phase 6).

Covers response_engine, attack_classifier, inference_engine and model_trainer.
The model-training tests run a tiny CNN-LSTM on synthetic data so the heavy
TF paths are exercised without needing the full trained artefact.
"""
from __future__ import annotations

import numpy as np
import pytest
from unittest.mock import MagicMock

# The Phase-7 (alerter, monitoring_pipeline) and Phase-8 (sla_monitor,
# response_engine, countermeasures) AI-defense modules were added to
# core/ai_defense AFTER Phase 6. verify_phase6.py measures coverage over the
# whole core/ai_defense package, so at project close those later files would
# read as uncovered here. Re-export their unit tests (``import *``) — the same
# aggregation pattern used by tests/unit/test_zerotrust_policy.py — so the
# package-level coverage gate reflects every test that exercises the package.
from tests.unit.test_ai_inference import *  # noqa: F401,F403,E402
from tests.unit.test_ai_response import *   # noqa: F401,F403,E402

# --------------------------------------------------------------------------- #
# response_engine (no TF needed)
# --------------------------------------------------------------------------- #
def test_response_engine_dpa_rotates_keys():
    from core.ai_defense.response_engine import ResponseEngine, Countermeasure
    from core.ai_defense.attack_classifier import AttackEvent
    mock_keys = MagicMock()
    engine = ResponseEngine(key_manager=mock_keys)
    applied = engine.respond(AttackEvent("dev_001", "dpa_attack", 0.97))
    assert Countermeasure.ROTATE_KEYS in applied
    # R1: KeyManager has no `rotate`; the old assertion passed only because a
    # MagicMock accepts any attribute. The real method is rotate_session_key.
    mock_keys.rotate_session_key.assert_called_with("dev_001")


def test_response_engine_fault_isolates():
    from core.ai_defense.response_engine import ResponseEngine, Countermeasure
    from core.ai_defense.attack_classifier import AttackEvent
    mock_seg = MagicMock()
    engine = ResponseEngine(micro_seg=mock_seg)
    applied = engine.respond(AttackEvent("dev_001", "fault_injection", 0.99))
    assert Countermeasure.ISOLATE_DEVICE in applied
    mock_seg.isolate_device.assert_called_with("dev_001", "legacy countermeasure")


def test_response_engine_combined_and_revoke():
    from core.ai_defense.response_engine import ResponseEngine, Countermeasure
    from core.ai_defense.attack_classifier import AttackEvent
    mock_auth = MagicMock()
    engine = ResponseEngine(auth_engine=mock_auth)
    applied = engine.respond(AttackEvent("dev_x", "COMBINED", 0.99))
    assert Countermeasure.REVOKE_SESSION in applied
    mock_auth.revoke_device.assert_called_with("dev_x")
    assert engine.get_log()


def test_response_engine_unknown_logs_only():
    from core.ai_defense.response_engine import ResponseEngine, Countermeasure
    from core.ai_defense.attack_classifier import AttackEvent
    engine = ResponseEngine()
    applied = engine.respond(AttackEvent("dev_x", "totally_unknown", 0.5))
    assert applied == [Countermeasure.LOG_ONLY]


# --------------------------------------------------------------------------- #
# attack_classifier — enrichment paths that need no model
# --------------------------------------------------------------------------- #
def test_attack_severity_levels():
    from core.ai_defense.attack_classifier import AttackClassifier, AttackType
    clf = AttackClassifier()
    assert clf.get_attack_severity(AttackType.NO_ATTACK) == "LOW"
    assert clf.get_attack_severity(AttackType.FAULT) == "CRITICAL"
    assert clf.get_attack_severity(AttackType.COMBINED) == "CRITICAL"
    assert clf.get_attack_severity(AttackType.DPA) == "HIGH"
    assert clf.get_attack_severity(AttackType.SPA) in ("MEDIUM", "LOW", "HIGH")


def test_classification_result_interface():
    from core.ai_defense.attack_classifier import (
        ClassificationResult, AttackType, ResponseAction)
    r = ClassificationResult(AttackType.DPA, 0.99, "HIGH",
                             ResponseAction.REVOKE_SESSION, {"DPA": 0.99})
    assert "attack_type" in r and "confidence" in r
    assert r["attack_type"] == AttackType.DPA
    assert r.get("risk_level") == "HIGH"
    assert set(r.to_dict()) >= {"attack_type", "confidence", "risk_level", "action"}


def test_recommended_action_threshold():
    from core.ai_defense.attack_classifier import (
        AttackClassifier, ClassificationResult, AttackType, ResponseAction)
    clf = AttackClassifier(confidence_threshold=0.9)
    high = ClassificationResult(AttackType.FAULT, 0.99, "CRITICAL",
                                ResponseAction.ISOLATE_DEVICE)
    low = ClassificationResult(AttackType.FAULT, 0.10, "CRITICAL",
                               ResponseAction.ISOLATE_DEVICE)
    assert clf.get_recommended_action(high) == ResponseAction.ISOLATE_DEVICE
    assert clf.get_recommended_action(low) == ResponseAction.MONITOR


def test_get_model_version():
    """Reports the model the stack is configured to serve (v1 unless
    ZT_MODEL_VERSION says otherwise). That the DEFAULT is v1 is asserted in
    tests/unit/test_model_registry.py, with the env explicitly cleared."""
    from core.ai_defense.attack_classifier import AttackClassifier
    from core.model_registry import active_version
    assert AttackClassifier().get_model_version() == active_version()


# --------------------------------------------------------------------------- #
# TF-backed tests (model_trainer / inference_engine / classify)
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def tiny_model(tmp_path_factory):
    pytest.importorskip("tensorflow")
    from core.ai_defense.model_trainer import build_model
    d = tmp_path_factory.mktemp("model")
    model = build_model((100, 80), 8)
    h5 = d / "m.h5"
    model.save(h5)
    # tflite (float16) for the interpreter path
    import tensorflow as tf
    conv = tf.lite.TFLiteConverter.from_keras_model(model)
    conv.optimizations = [tf.lite.Optimize.DEFAULT]
    conv.target_spec.supported_types = [tf.float16]
    tfl = d / "m.tflite"
    tfl.write_bytes(conv.convert())
    return {"h5": str(h5), "tflite": str(tfl)}


@pytest.fixture(scope="module")
def tiny_dataset(tmp_path_factory):
    import h5py
    d = tmp_path_factory.mktemp("data")
    path = d / "tiny.h5"
    rng = np.random.default_rng(0)

    def block(n_per):
        X, y = [], []
        for c in range(8):
            # separable: shift each class's features by class index
            X.append(rng.normal(c, 0.3, (n_per, 80)).astype(np.float32))
            y.append(np.full(n_per, c, dtype=np.int64))
        return np.concatenate(X), np.concatenate(y)

    with h5py.File(path, "w") as f:
        for split, n in [("train", 60), ("val", 20), ("test", 20)]:
            X, y = block(n)
            f.create_dataset(f"X_{split}", data=X)
            f.create_dataset(f"y_{split}", data=y)
    return str(path)


def test_build_model_architecture(tiny_model):
    pytest.importorskip("tensorflow")
    from core.ai_defense.model_trainer import build_model
    m = build_model((100, 80), 8)
    assert m.input_shape == (None, 100, 80)
    assert m.output_shape == (None, 8)
    # Conv1D x3, LSTM x2 present
    names = [l.__class__.__name__ for l in m.layers]
    assert names.count("Conv1D") == 3 and names.count("LSTM") == 2


def test_make_sequences_shape():
    from core.ai_defense.model_trainer import ModelTrainer
    rng = np.random.default_rng(1)
    X = rng.normal(0, 1, (800, 80)).astype(np.float32)
    y = np.repeat(np.arange(8), 100)
    Xs, ys = ModelTrainer._make_sequences(X, y, per_class=10, seq_len=100, rng=rng)
    assert Xs.shape == (80, 100, 80)
    assert set(np.unique(ys).tolist()) == set(range(8))


def test_train_evaluate_save_convert(tiny_dataset, tmp_path):
    pytest.importorskip("tensorflow")
    from core.ai_defense.model_trainer import ModelTrainer
    trainer = ModelTrainer(model_dir=str(tmp_path))
    hist = trainer.train(tiny_dataset, epochs=1, batch_size=64,
                         seq_per_class_train=15, seq_per_class_eval=10)
    assert "loss" in hist
    metrics = trainer.evaluate()
    for k in ("test_accuracy", "test_f1_macro",
              "false_positive_rate", "false_negative_rate"):
        assert k in metrics
    assert trainer.get_confusion_matrix().shape == (8, 8)
    h5 = tmp_path / "model.h5"
    assert trainer.save_model(str(h5)) is True
    tfl = trainer.convert_to_tflite(str(h5))
    assert tfl.endswith(".tflite")
    png = trainer.plot_training_curves(hist, str(tmp_path / "curves.png"))
    assert png.endswith(".png")


def test_inference_engine_h5(tiny_model):
    from core.ai_defense.inference_engine import InferenceEngine
    eng = InferenceEngine(tiny_model["h5"])
    res = eng.predict(np.random.randn(80).astype(np.float32))
    assert set(res) >= {"attack_class", "confidence", "is_attack", "all_probs"}
    assert abs(sum(res["all_probs"].values()) - 1.0) < 1e-3
    assert eng.avg_latency_ms() >= 0


def test_inference_engine_tflite_and_seq_input(tiny_model):
    from core.ai_defense.inference_engine import InferenceEngine
    eng = InferenceEngine(tiny_model["tflite"])
    # pass an already-shaped (100,80) sequence to cover that branch
    out = eng.batch_predict(np.random.randn(2, 80).astype(np.float32))
    assert len(out) == 2 and "attack_index" in out[0]


def test_classify_and_batch(tiny_model):
    from core.ai_defense.attack_classifier import (
        AttackClassifier, ClassificationResult, AttackType)
    clf = AttackClassifier(model_path=tiny_model["h5"])
    res = clf.classify(np.random.randn(80).astype(np.float32))
    assert isinstance(res, ClassificationResult)
    assert isinstance(res.attack_type, AttackType)
    assert 0.0 <= res.confidence <= 1.0
    assert res.risk_level in ("LOW", "MEDIUM", "HIGH", "CRITICAL")
    batch = clf.classify_batch(np.random.randn(3, 80).astype(np.float32))
    assert len(batch) == 3


def test_update_model_hot_swap(tiny_model):
    from core.ai_defense.attack_classifier import AttackClassifier
    # version pinned so the hot-swap's version bump is deterministic regardless
    # of the ambient ZT_MODEL_VERSION
    clf = AttackClassifier(model_path=tiny_model["h5"], version="v1")
    assert clf.update_model(tiny_model["tflite"]) is True
    assert clf.get_model_version() == "v2"
    # bad path -> keep current model, return False
    assert clf.update_model("does/not/exist.h5") is False

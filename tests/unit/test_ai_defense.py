"""Unit tests — AI defense components (without training a full model)."""
import pytest
import numpy as np
from unittest.mock import MagicMock, patch


def test_response_engine_dpa_response():
    from core.ai_defense.response_engine import ResponseEngine, Countermeasure
    from core.ai_defense.attack_classifier import AttackEvent
    mock_keys = MagicMock()
    engine = ResponseEngine(key_manager=mock_keys)
    event = AttackEvent("dev_001", "dpa_attack", 0.97)
    applied = engine.respond(event)
    assert Countermeasure.ROTATE_KEYS in applied
    mock_keys.rotate.assert_called()


def test_response_engine_fault_isolates():
    from core.ai_defense.response_engine import ResponseEngine, Countermeasure
    from core.ai_defense.attack_classifier import AttackEvent
    mock_seg = MagicMock()
    engine = ResponseEngine(micro_seg=mock_seg)
    event = AttackEvent("dev_001", "fault_injection", 0.99)
    applied = engine.respond(event)
    assert Countermeasure.ISOLATE_DEVICE in applied
    mock_seg.isolate.assert_called_with("dev_001")


def test_attack_classifier_no_alert_on_normal():
    mock_engine = MagicMock()
    mock_engine.predict.return_value = {
        "attack_class": "normal", "confidence": 0.98, "is_attack": False,
        "all_probs": {"normal": 0.98}, "latency_ms": 3.0
    }
    from core.ai_defense.attack_classifier import AttackClassifier
    clf = AttackClassifier(mock_engine)
    features = np.zeros(256, dtype=np.float32)
    result = clf.classify("dev_001", features)
    assert result is None


def test_attack_classifier_fires_alert_on_attack():
    mock_engine = MagicMock()
    mock_engine.predict.return_value = {
        "attack_class": "dpa_attack", "confidence": 0.97, "is_attack": True,
        "all_probs": {"dpa_attack": 0.97}, "latency_ms": 4.0
    }
    from core.ai_defense.attack_classifier import AttackClassifier
    clf = AttackClassifier(mock_engine)
    alerts = []
    clf.register_alert(alerts.append)
    features = np.zeros(256, dtype=np.float32)
    event = clf.classify("dev_001", features)
    assert event is not None
    assert event.attack_class == "dpa_attack"
    assert len(alerts) == 1


def test_model_builds_without_training():
    pytest.importorskip("tensorflow")
    from core.ai_defense.model_trainer import build_model
    model = build_model(feature_dim=256, num_classes=6)
    assert model is not None
    assert model.input_shape == (None, 256, 1)
    assert model.output_shape == (None, 6)

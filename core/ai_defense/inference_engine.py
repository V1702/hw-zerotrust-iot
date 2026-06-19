"""Real-time inference engine — sub-10ms latency target."""
from __future__ import annotations
import time
import numpy as np
from pathlib import Path
from loguru import logger

ATTACK_CLASSES = ["normal", "spa_attack", "dpa_attack", "timing_attack", "em_attack", "fault_injection"]


class InferenceEngine:
    CONFIDENCE_THRESHOLD = 0.95
    LATENCY_TARGET_MS = 10.0

    def __init__(self, model_path: str = "models/trained/side_channel_detector",
                 confidence_threshold: float = CONFIDENCE_THRESHOLD):
        self.model_path = Path(model_path)
        self.confidence_threshold = confidence_threshold
        self._model = None
        self._latencies: list[float] = []

    def load(self):
        import tensorflow as tf
        self._model = tf.keras.models.load_model(self.model_path)
        logger.info(f"Inference model loaded from {self.model_path}")

    def predict(self, features: np.ndarray) -> dict:
        if self._model is None:
            raise RuntimeError("Model not loaded — call load() first")

        t0 = time.perf_counter()
        x = features.reshape(1, -1, 1).astype(np.float32)
        probs = self._model.predict(x, verbose=0)[0]
        latency_ms = (time.perf_counter() - t0) * 1000
        self._latencies.append(latency_ms)

        class_idx = int(np.argmax(probs))
        confidence = float(probs[class_idx])
        attack_class = ATTACK_CLASSES[class_idx]

        result = {
            "attack_class": attack_class,
            "confidence": confidence,
            "is_attack": attack_class != "normal" and confidence >= self.confidence_threshold,
            "all_probs": {c: float(p) for c, p in zip(ATTACK_CLASSES, probs)},
            "latency_ms": latency_ms,
        }

        if latency_ms > self.LATENCY_TARGET_MS:
            logger.warning(f"Inference latency {latency_ms:.1f}ms > target {self.LATENCY_TARGET_MS}ms")

        return result

    def batch_predict(self, features_batch: np.ndarray) -> list[dict]:
        return [self.predict(f) for f in features_batch]

    def avg_latency_ms(self) -> float:
        return sum(self._latencies) / len(self._latencies) if self._latencies else 0.0

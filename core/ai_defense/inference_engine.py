"""Real-time inference engine for the CNN-LSTM detector (sub-10ms target).

Loads either the Keras ``.h5``/``.keras`` model or the float16 ``.tflite`` model
and classifies an 80-dim power feature vector.  A single feature vector is tiled
into the model's ``(100, 80)`` sequence window (steady-state inference).
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
from loguru import logger

ATTACK_CLASSES = ["NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT",
                  "CACHE", "COMBINED"]
SEQ_LEN = 100
FEATURE_DIM = 80


def _import_tf():
    try:
        import tensorflow as tf  # noqa: F401
    except ModuleNotFoundError:
        import sys
        sys.path.insert(0, r"C:\ztf")
    import tensorflow as tf
    return tf


class InferenceEngine:
    CONFIDENCE_THRESHOLD = 0.5
    LATENCY_TARGET_MS = 10.0

    def __init__(self, model_path: str = "models/trained/zerotrust_ai_v1.h5",
                 confidence_threshold: float = CONFIDENCE_THRESHOLD):
        self.model_path = Path(model_path)
        self.confidence_threshold = confidence_threshold
        self._model = None          # keras model
        self._interp = None         # tflite interpreter
        self._latencies: list[float] = []

    # ------------------------------ loading -------------------------------- #
    def load(self) -> bool:
        tf = _import_tf()
        if self.model_path.suffix == ".tflite":
            self._interp = tf.lite.Interpreter(str(self.model_path))
            self._interp.allocate_tensors()
        else:
            self._model = tf.keras.models.load_model(self.model_path)
        logger.info(f"Inference model loaded: {self.model_path}")
        return True

    @property
    def loaded(self) -> bool:
        return self._model is not None or self._interp is not None

    # --------------------------- preprocessing ----------------------------- #
    @staticmethod
    def _to_sequence(features: np.ndarray) -> np.ndarray:
        """Tile an 80-dim vector (or pass an existing (100,80) seq) to (1,100,80)."""
        x = np.asarray(features, dtype=np.float32)
        if x.ndim == 1:
            x = np.tile(x, (SEQ_LEN, 1))
        return x.reshape(1, SEQ_LEN, FEATURE_DIM).astype(np.float32)

    def _forward(self, seq: np.ndarray) -> np.ndarray:
        if self._interp is not None:
            inp = self._interp.get_input_details()[0]
            out = self._interp.get_output_details()[0]
            self._interp.set_tensor(inp["index"], seq)
            self._interp.invoke()
            return self._interp.get_tensor(out["index"])[0]
        return self._model.predict(seq, verbose=0)[0]

    # ----------------------------- inference ------------------------------- #
    def predict(self, features: np.ndarray) -> dict:
        if not self.loaded:
            self.load()
        t0 = time.perf_counter()
        probs = self._forward(self._to_sequence(features))
        latency_ms = (time.perf_counter() - t0) * 1000
        self._latencies.append(latency_ms)

        idx = int(np.argmax(probs))
        confidence = float(probs[idx])
        attack_class = ATTACK_CLASSES[idx]
        result = {
            "attack_class": attack_class,
            "attack_index": idx,
            "confidence": confidence,
            "is_attack": attack_class != "NO_ATTACK" and confidence >= self.confidence_threshold,
            "all_probs": {c: float(p) for c, p in zip(ATTACK_CLASSES, probs)},
            "latency_ms": latency_ms,
        }
        if latency_ms > self.LATENCY_TARGET_MS:
            logger.debug(f"Inference latency {latency_ms:.1f}ms > {self.LATENCY_TARGET_MS}ms")
        return result

    def batch_predict(self, features_batch: np.ndarray) -> list[dict]:
        return [self.predict(f) for f in features_batch]

    def avg_latency_ms(self) -> float:
        return sum(self._latencies) / len(self._latencies) if self._latencies else 0.0

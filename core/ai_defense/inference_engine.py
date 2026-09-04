"""Real-time inference engine for the CNN-LSTM detector (Task 7.1).

Performance targets (met on the float16 TFLite model):
  * single inference  : < 10 ms (p99)   [measured ~3 ms]
  * batch throughput  : > 100 inf/sec    [measured ~1700 inf/sec]
  * memory            : < 200 MB
  * CPU               : < 30% of one core at 100 inf/sec

TFLite is the primary (edge) backend with an H5/Keras fallback.  Input/output
tensors are pre-allocated and the model is warmed up at load time so the first
real inference is not penalised.  A single 80-dim power feature vector is tiled
into the model's ``(100, 80)`` sequence window (steady-state inference).
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from pathlib import Path

import numpy as np
from loguru import logger

# Registers the V6 aux-gate StopGradient layer in the global custom-object
# registry so bare load_model() can deserialize a V6 model (no safe_mode needed).
from core.ai_defense import sg_layer  # noqa: F401

ATTACK_CLASSES = ["NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT",
                  "CACHE", "COMBINED"]
# Phase 7 alert levels by class id
RISK_BY_CLASS = ["LOW", "HIGH", "HIGH", "MEDIUM", "HIGH", "CRITICAL",
                 "MEDIUM", "CRITICAL"]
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


class Prediction(dict):
    """Inference result. Behaves as both an attribute object and a dict.

    New (Phase 7) fields: class_id, class_name, confidence, risk_level,
    inference_time_ms, timestamp.  Legacy keys (attack_class, attack_index,
    is_attack, all_probs, latency_ms) are kept for the Phase 6 classifier.
    """

    def __init__(self, **kw):
        super().__init__(**kw)
        self.__dict__ = self


class InferenceEngine:
    LATENCY_TARGET_MS = 10.0
    MAX_STAT_SAMPLES = 10_000

    def __init__(self, model_path: str | None = None,
                 use_tflite: bool = True, confidence_threshold: float = 0.5,
                 triage_band: tuple[float, float] | bool | None = None):
        # None -> the single ZT_MODEL_VERSION switch (core/model_registry.py),
        # which resolves to v1's tflite when unset: unchanged pre-B3 default.
        if model_path is None:
            from core.model_registry import active_model_path
            model_path = active_model_path(prefer_tflite=use_tflite)
        self.model_path = Path(model_path)
        self.use_tflite = use_tflite
        self.confidence_threshold = confidence_threshold
        self._model = None          # keras model
        self._interp = None         # tflite interpreter
        self._inp = None            # cached input detail
        self._out = None            # cached output detail
        self._backend = None        # "tflite" | "keras"
        # feature dim is model-driven (read from the loaded model input shape on
        # load); 80 for v1/v2/v3, 88 for v4 (feature_version=2). Default keeps
        # pre-load calls (e.g. _to_sequence in tests) backward-compatible.
        self.feature_dim = FEATURE_DIM
        self._latencies: deque[float] = deque(maxlen=self.MAX_STAT_SAMPLES)
        self._count = 0
        # sliding-window alerting
        self._window: deque[bool] | None = None
        self._win_threshold = 0
        # long-horizon companion rung (NV-5). Independent deque and threshold;
        # None until enable_long_window() is called, so OFF is byte-identical.
        self._long_window: deque[bool] | None = None
        self._long_threshold = 0
        # uncertainty triage (FUTURE_WORK §4 T1). None -> resolve from
        # ZT_TRIAGE_BAND; False -> explicit opt-out even when the env is set;
        # (conf_lo, margin_lo) -> use it as given. Mirrors the window_alert and
        # raw_frontend contracts. Unset => decision is derived from is_attack
        # and no trace is ever quarantined.
        from core.ai_defense.triage_band import default_triage_band
        self._triage_band: tuple[float, float] | None = (
            default_triage_band() if triage_band is None
            else (tuple(triage_band) if triage_band else None))
        # window-level quarantine consensus (T2), armed by the SAME
        # ZT_WINDOW_ALERT machinery as the attack consensus — see
        # enable_sliding_window.
        self._quarantine_window: deque[bool] | None = None

    # ------------------------------ loading -------------------------------- #
    def load_model(self) -> bool:
        """Load TFLite (primary) or H5 (fallback); pre-allocate + warm up."""
        tf = _import_tf()
        want_tflite = self.use_tflite and self.model_path.suffix == ".tflite"
        if want_tflite:
            try:
                self._load_tflite(tf, self.model_path)
            except Exception as exc:  # noqa: BLE001
                fallback = self.model_path.with_suffix(".h5")
                logger.warning(f"TFLite load failed ({exc}); falling back to {fallback}")
                self._load_keras(tf, fallback)
        elif self.model_path.suffix == ".tflite":
            self._load_tflite(tf, self.model_path)
        else:
            self._load_keras(tf, self.model_path)

        self._warmup(n=10)
        logger.info(f"InferenceEngine ready: backend={self._backend} path={self.model_path}")
        return True

    # back-compat alias
    def load(self) -> bool:
        return self.load_model()

    def _load_tflite(self, tf, path):
        self._interp = tf.lite.Interpreter(str(path))
        self._interp.allocate_tensors()
        self._inp = self._interp.get_input_details()[0]
        self._out = self._interp.get_output_details()[0]
        self.feature_dim = int(self._inp["shape"][-1])
        self._backend = "tflite"

    def _load_keras(self, tf, path):
        self._model = tf.keras.models.load_model(path)
        self.feature_dim = int(self._model.input_shape[-1])
        self._backend = "keras"

    def _warmup(self, n: int = 10):
        dummy = np.zeros(self.feature_dim, dtype=np.float32)
        seq = self._to_sequence(dummy)
        for _ in range(n):
            self._forward(seq)

    @property
    def loaded(self) -> bool:
        return self._model is not None or self._interp is not None

    # --------------------------- preprocessing ----------------------------- #
    def _to_sequence(self, features: np.ndarray) -> np.ndarray:
        x = np.asarray(features, dtype=np.float32)
        if x.ndim == 1:
            x = np.tile(x, (SEQ_LEN, 1))
        return np.ascontiguousarray(
            x.reshape(1, SEQ_LEN, self.feature_dim), dtype=np.float32)

    def _forward(self, seq: np.ndarray) -> np.ndarray:
        if self._interp is not None:
            self._interp.set_tensor(self._inp["index"], seq)
            self._interp.invoke()
            return self._interp.get_tensor(self._out["index"])[0]
        return self._model.predict(seq, verbose=0)[0]

    def _forward_batch(self, seqs: np.ndarray) -> np.ndarray:
        """Run a (B,100,80) batch and return (B,8) probabilities."""
        if self._interp is not None:
            b = seqs.shape[0]
            self._interp.resize_tensor_input(self._inp["index"], [b, SEQ_LEN, self.feature_dim])
            self._interp.allocate_tensors()
            self._interp.set_tensor(self._inp["index"], seqs)
            self._interp.invoke()
            probs = self._interp.get_tensor(self._out["index"]).copy()
            # restore single-sample shape so subsequent predict() stays fast
            self._interp.resize_tensor_input(self._inp["index"], [1, SEQ_LEN, self.feature_dim])
            self._interp.allocate_tensors()
            return probs
        return self._model.predict(seqs, verbose=0)

    # ------------------------------ result --------------------------------- #
    def _build_prediction(self, probs: np.ndarray, latency_ms: float,
                          adjudicate: bool = True) -> Prediction:
        idx = int(np.argmax(probs))
        confidence = float(probs[idx])
        # hardened detectors (v3+) append an open-set UNKNOWN head after the 8
        # physical classes: an anomaly that matches no known signature -> MEDIUM
        extra = len(probs) - len(ATTACK_CLASSES)
        names = ATTACK_CLASSES + ["UNKNOWN"] * max(0, extra)
        name = names[idx]
        risk = RISK_BY_CLASS[idx] if idx < len(RISK_BY_CLASS) else "MEDIUM"
        raw_is_attack = name != "NO_ATTACK" and confidence >= self.confidence_threshold

        # P2b: warm-up exclusion (ZT_WARMUP_EXCLUDE, resolved by the CALLER --
        # this engine has no notion of a capture boundary and must not grow one).
        # `adjudicate=False` means the window was INFERRED but its verdict is
        # WITHHELD, so the raw verdict is kept alongside rather than discarded:
        # an unattended operator has to be able to see what the blind window saw.
        #
        # The window is ABSENT from the consensus deque, not benign -- the two
        # are different claims and only one of them is true. See
        # core/ai_defense/warmup_exclude.py for why absent == benign-filled under
        # the deployed absolute-count 10:3 rung but not under a fractional one.
        is_attack = raw_is_attack if adjudicate else False
        window_alert = self._update_window(is_attack) if adjudicate else False
        # NV-5: the long rung is a SEPARATE signal. `window_alert` keeps its
        # exact meaning -- the deployed 10:3 verdict -- because the policy
        # engine, the alerter and the phase-12 verifier all key off it.
        long_window_alert = (self._update_long_window(is_attack)
                             if adjudicate else False)

        # Uncertainty triage (§4 T1/T2). `is_attack` is NOT touched: PolicyEngine,
        # MicroSegmentation, the alerter and the phase-12 verifier all key off it,
        # so `decision` is added alongside and never redefines it. With
        # ZT_TRIAGE_BAND unset, decision == "block" iff is_attack else "allow".
        from core.ai_defense.triage_band import decide, margin_of
        margin = margin_of(probs)
        decision = (decide(is_attack, confidence, margin, self._triage_band)
                    if adjudicate else "allow")
        quarantine_window = (self._update_quarantine_window(
            decision == "quarantine") if adjudicate else False)
        pred = Prediction(
            class_id=idx, class_name=name, confidence=confidence,
            risk_level=risk, inference_time_ms=latency_ms, timestamp=time.time(),
            is_attack=is_attack, window_alert=window_alert,
            long_window_alert=long_window_alert,
            margin=margin, decision=decision,
            quarantine_window_alert=quarantine_window,
            all_probs={c: float(p) for c, p in zip(names, probs)},
            # legacy aliases
            attack_class=name, attack_index=idx, latency_ms=latency_ms,
        )
        if not adjudicate:
            # Only present on a withheld window, so `adjudicated` never appears
            # on the default path and OFF stays byte-identical.
            pred["adjudicated"] = False
            pred["withheld_is_attack"] = bool(raw_is_attack)
        return pred

    # ----------------------------- inference ------------------------------- #
    def predict(self, features: np.ndarray,
                adjudicate: bool = True) -> Prediction:
        """Infer one window. ``adjudicate=False`` WITHHOLDS the verdict (P2b).

        The inference still runs and is still timed and counted -- only the
        verdict is withheld and the window is kept out of the consensus deque.
        The default is byte-identical to the pre-P2b path.
        """
        if not self.loaded:
            self.load_model()
        t0 = time.perf_counter()
        probs = self._forward(self._to_sequence(features))
        latency_ms = (time.perf_counter() - t0) * 1000
        self._latencies.append(latency_ms)
        self._count += 1
        if latency_ms > self.LATENCY_TARGET_MS:
            logger.debug(f"Inference latency {latency_ms:.1f}ms > {self.LATENCY_TARGET_MS}ms")
        return self._build_prediction(probs, latency_ms, adjudicate=adjudicate)

    def predict_batch(self, features_batch: np.ndarray,
                      batch_size: int = 32) -> list[Prediction]:
        if not self.loaded:
            self.load_model()
        X = np.asarray(features_batch, dtype=np.float32)
        preds: list[Prediction] = []
        for start in range(0, len(X), batch_size):
            chunk = X[start:start + batch_size]
            seqs = np.stack([self._to_sequence(v)[0] for v in chunk]).astype(np.float32)
            t0 = time.perf_counter()
            probs = self._forward_batch(seqs)
            batch_ms = (time.perf_counter() - t0) * 1000
            per_ms = batch_ms / max(1, len(chunk))
            for p in probs:
                self._latencies.append(per_ms)
                self._count += 1
                preds.append(self._build_prediction(p, per_ms))
        return preds

    # back-compat alias (Phase 6 tests/classifier)
    def batch_predict(self, features_batch: np.ndarray) -> list[Prediction]:
        return self.predict_batch(features_batch)

    def async_predict(self, features: np.ndarray) -> asyncio.Future:
        """Non-blocking inference; returns an awaitable Future."""
        loop = asyncio.get_event_loop()
        return loop.run_in_executor(None, self.predict, features)

    # --------------------------- sliding window ---------------------------- #
    def enable_sliding_window(self, window_size: int = 10, threshold: int = 3) -> None:
        self._window = deque(maxlen=window_size)
        self._win_threshold = threshold
        # §4 T2: quarantine consensus reuses THIS machinery — same size, same
        # threshold, same deque semantics — rather than a parallel
        # implementation that could drift from the deployed guardrail. It stays
        # inert while ZT_TRIAGE_BAND is unset, since nothing is ever quarantined.
        self._quarantine_window = deque(maxlen=window_size)
        logger.info(f"Sliding-window alerting: >= {threshold} attacks / {window_size} inferences")

    def enable_long_window(self, window_size: int = 100, threshold: int = 8) -> None:
        """Arm the long-horizon companion rung (NV-5).

        Deliberately a second deque rather than a wider single rung: the 10:3
        guardrail is evidence-backed and stays exactly as it is, and a slow
        campaign is a different phenomenon from a burst.
        """
        self._long_window = deque(maxlen=window_size)
        self._long_threshold = threshold
        logger.info(f"Long-horizon alerting: >= {threshold} attacks / {window_size} inferences")

    def enable_triage_band(self, conf_lo: float, margin_lo: float) -> None:
        """Arm uncertainty triage explicitly (tests, and callers that resolve
        the band themselves rather than from ``ZT_TRIAGE_BAND``)."""
        from core.ai_defense.triage_band import parse_triage_band

        self._triage_band = parse_triage_band(f"{conf_lo}:{margin_lo}")
        logger.info(f"Uncertainty triage armed: quarantine when "
                    f"confidence < {conf_lo} or margin < {margin_lo}")

    def _update_window(self, is_attack: bool) -> bool:
        if self._window is None:
            return False
        self._window.append(bool(is_attack))
        return sum(self._window) >= self._win_threshold

    def _update_long_window(self, is_attack: bool) -> bool:
        if self._long_window is None:
            return False
        self._long_window.append(bool(is_attack))
        return sum(self._long_window) >= self._long_threshold

    def _update_quarantine_window(self, quarantined: bool) -> bool:
        if self._quarantine_window is None:
            return False
        self._quarantine_window.append(bool(quarantined))
        return sum(self._quarantine_window) >= self._win_threshold

    # ------------------------------- stats --------------------------------- #
    def get_throughput_stats(self) -> dict:
        lat = np.asarray(self._latencies, dtype=np.float64)
        if len(lat) == 0:
            return {"inferences_per_sec": 0.0, "avg_latency_ms": 0.0,
                    "p95_latency_ms": 0.0, "p99_latency_ms": 0.0, "count": 0}
        avg = float(lat.mean())
        return {
            "inferences_per_sec": float(1000.0 / avg) if avg > 0 else 0.0,
            "avg_latency_ms": round(avg, 4),
            "p95_latency_ms": round(float(np.percentile(lat, 95)), 4),
            "p99_latency_ms": round(float(np.percentile(lat, 99)), 4),
            "count": int(self._count),
        }

    def avg_latency_ms(self) -> float:  # back-compat
        return float(np.mean(self._latencies)) if self._latencies else 0.0

    def reset_stats(self) -> None:
        self._latencies.clear()
        self._count = 0

    def get_model_info(self) -> dict:
        return {
            "model_path": str(self.model_path),
            "backend": self._backend,
            "input_shape": [SEQ_LEN, self.feature_dim],
            "num_classes": len(ATTACK_CLASSES),
            "class_names": ATTACK_CLASSES,
            "confidence_threshold": self.confidence_threshold,
            "sliding_window": (None if self._window is None
                               else {"size": self._window.maxlen,
                                     "threshold": self._win_threshold}),
        }

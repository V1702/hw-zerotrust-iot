"""ART wrapping of ``zerotrust_ai_v1`` + a reseeded held-out eval set (Phase A.1).

The deployed detector (``core.ai_defense.inference_engine.InferenceEngine``) tiles
ONE 80-dim power feature vector across the model's 100-step window (no scaler).
To attack the model *exactly as deployed* while keeping gradients flowing, we wrap
the frozen base model as::

    Input(80) -> RepeatVector(100) -> zerotrust_ai_v1 -> softmax(8)

and hand that to an ART ``TensorFlowV2Classifier``. Adversarial perturbations
therefore live in the raw 80-dim feature space (64 FFT + 8 DWT + 8 stats).

HONESTY: a feature-space perturbation is not guaranteed to correspond to a
physically realisable raw power trace; this is the standard ML-robustness view of
the classifier and is labelled as such in the report. Real-trace efficacy is
Phase A.2 (ASCAD/ChipWhisperer), unseen-attack generalisation is Phase A.3.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

# Registers the V6 aux-gate StopGradient layer so bare load_model() can
# deserialize a V6 model in this process (no safe_mode / custom_objects needed).
from core.ai_defense import sg_layer  # noqa: F401

# Reuse the exact generators + feature extraction the detector was trained on and
# that the Phase-12 penetration suite already exercises.
from models.training_data.generate_dataset import (
    batch_power_features,
    gen_normal, gen_spa, gen_dpa, gen_timing,
    gen_em, gen_fault, gen_cache, gen_combined,
)

# Class order is identical to InferenceEngine.ATTACK_CLASSES (index == model output).
ATTACK_CLASSES = ["NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT",
                  "CACHE", "COMBINED"]
CLASS_GENERATORS = [gen_normal, gen_spa, gen_dpa, gen_timing,
                    gen_em, gen_fault, gen_cache, gen_combined]

SEQ_LEN = 100
FEATURE_DIM = 80
DEFAULT_MODEL = "models/trained/zerotrust_ai_v1.h5"

# Reseeded held-out generation — deliberately different from the training seed
# (1337) so the eval set shares no draws with what v1 saw.
EVAL_SEED = 20260702
TRACE_LEN = 2000  # == test_penetration._TRACE_LEN (2 ms @ 1 MHz)


def _import_tf():
    try:
        import tensorflow as tf  # noqa: F401
    except ModuleNotFoundError:  # Windows: TF installed at C:\ztf (long-path)
        import sys
        sys.path.insert(0, r"C:\ztf")
    import tensorflow as tf
    return tf


def model_feature_dim(model_path: str) -> int:
    """Input feature dim the model expects (80 for v1/v2/v3, 88 for v4)."""
    tf = _import_tf()
    if str(model_path).endswith(".tflite"):
        it = tf.lite.Interpreter(str(model_path)); it.allocate_tensors()
        return int(it.get_input_details()[0]["shape"][-1])
    return int(tf.keras.models.load_model(model_path).input_shape[-1])


def make_eval_set(per_class: int = 400, seed: int = EVAL_SEED,
                  trace_len: int = TRACE_LEN, feature_version: int = 1):
    """Fresh, reseeded, class-balanced feature set (X float32, y int64).

    ``feature_version=2`` emits the 88-dim v4 vector; default 1 keeps the 80-dim
    v1/v2/v3 layout (byte-identical eval sets)."""
    rng = np.random.default_rng(seed)
    xs, ys = [], []
    for cls, gen in enumerate(CLASS_GENERATORS):
        raw = gen(per_class, trace_len, rng)
        xs.append(batch_power_features(raw, feature_version))
        ys.extend([cls] * per_class)
    X = np.concatenate(xs, axis=0).astype(np.float32)
    y = np.asarray(ys, dtype=np.int64)
    perm = rng.permutation(len(y))
    return X[perm], y[perm]


def load_dataset_test_split(path: str = "models/training_data/processed/dataset.h5"):
    """Stored held-out test split (same-generator, for the sanity baseline)."""
    import h5py
    p = Path(path)
    if not p.exists():
        return None, None
    with h5py.File(p, "r") as f:
        return f["X_test"][:].astype(np.float32), f["y_test"][:].astype(np.int64)


def feature_clip_values(X: np.ndarray, pad: float = 0.05):
    """Per-feature (min,max) clip box for ART, padded so clean samples sit inside."""
    lo = X.min(axis=0).astype(np.float32)
    hi = X.max(axis=0).astype(np.float32)
    span = np.maximum(hi - lo, 1e-6).astype(np.float32)
    return (lo - pad * span, hi + pad * span)


def build_wrapper_model(model_path: str = DEFAULT_MODEL):
    """Frozen Input(80) -> RepeatVector(100) -> v1 model (matches deployment tiling)."""
    tf = _import_tf()
    from tensorflow.keras import layers, models
    base = tf.keras.models.load_model(model_path)
    base.trainable = False
    feat_dim = int(base.input_shape[-1])           # 80 (v1/v2/v3) or 88 (v4)
    inp = layers.Input(shape=(feat_dim,), name="feat80")
    x = layers.RepeatVector(SEQ_LEN)(inp)          # (B,D) -> (B,100,D)
    out = base(x, training=False)
    wrapper = models.Model(inp, out, name="v1_feat80_wrapper")
    return wrapper


def build_art_classifier(model_path: str = DEFAULT_MODEL, clip_values=None):
    """Return (ART TensorFlowV2Classifier, wrapper keras model)."""
    tf = _import_tf()
    from art.estimators.classification import TensorFlowV2Classifier
    wrapper = build_wrapper_model(model_path)
    loss_object = tf.keras.losses.CategoricalCrossentropy(from_logits=False)
    clf = TensorFlowV2Classifier(
        model=wrapper,
        # class count from the model itself: hardened v3+ models append an
        # open-set UNKNOWN head (9 outputs); v1/v2 stay at len(ATTACK_CLASSES)
        nb_classes=int(wrapper.output_shape[-1]),
        input_shape=(int(wrapper.input_shape[-1]),),
        loss_object=loss_object,
        clip_values=clip_values,
    )
    return clf, wrapper

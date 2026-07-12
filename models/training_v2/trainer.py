"""Phase-B v2 trainer — hardened CNN-LSTM (fork of core/ai_defense/model_trainer.py).

v2 architecture = v1 backbone + an in-graph per-step feature normaliser:

    Input(100,80) -> LayerNormalization(axis=-1)  [the "input normaliser", punch #1]
                  -> Conv1D/BN/Pool/LSTM stack identical to v1 -> Dense(8, softmax)

``LayerNormalization(axis=-1)`` standardises EACH 80-dim feature vector
independently, so the deployed single-trace tiled window (100 identical rows)
and every bag-N mode are normalised identically per trace — absolute device
scale is removed in-graph. It is a stock Keras layer: the saved .h5 loads on a
stock ``tf.keras.models.load_model`` (no custom objects, InferenceEngine
unchanged) and converts to pure-builtin TFLite ops.

Stages
  1. clean fit on the augmented mixed-bag data (class-weighted, label-smoothed CE)
  2. PGD adversarial fine-tune (punch #4) on the DEPLOYED attack surface: an
     Input(80)->RepeatVector(100)->model wrapper (same construction as
     art_wrapper.build_wrapper_model), interleaved with clean mixed-bag batches
     so bag-mode accuracy is retained
  3. temperature calibration (punch #5): T fitted on validation single-trace
     logits, then FOLDED into the final Dense kernel/bias so the deployed
     engine (plain softmax argmax) benefits with no serving change.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
from loguru import logger

from models.training_v2.data import SEQ_LEN, FEATURE_DIM, N_CLASSES

CLASS_NAMES = ["NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT",
               "CACHE", "COMBINED"]
CLASS_NAMES_V3 = CLASS_NAMES + ["UNKNOWN"]   # v3 open-set head (index 8)


def _import_tf():
    try:
        import tensorflow as tf  # noqa: F401
    except ModuleNotFoundError:  # Windows: TF installed at C:\ztf (long-path)
        import sys
        sys.path.insert(0, r"C:\ztf")
    import tensorflow as tf
    return tf


# --------------------------------------------------------------------------- #
# model
# --------------------------------------------------------------------------- #
def build_model_v2(input_shape=(SEQ_LEN, FEATURE_DIM), num_classes=N_CLASSES,
                   learning_rate=1e-3, label_smoothing=0.05):
    tf = _import_tf()
    from tensorflow.keras import layers, models

    inp = layers.Input(shape=input_shape, name="trace_seq")
    # in-graph per-trace normaliser: z-scores each 80-dim step vector -> the
    # model never sees absolute device scale (raw real-trace OOD, punch #1)
    x = layers.LayerNormalization(axis=-1, epsilon=1e-5,
                                  name="input_normaliser")(inp)
    x = layers.Conv1D(64, 3, activation="relu", padding="same")(x)
    # momentum 0.9: moving stats must track fast under wide gain randomization
    x = layers.BatchNormalization(momentum=0.9)(x)
    x = layers.Conv1D(128, 3, activation="relu", padding="same")(x)
    x = layers.MaxPooling1D(pool_size=2)(x)
    x = layers.Dropout(0.25)(x)
    x = layers.Conv1D(256, 3, activation="relu", padding="same")(x)
    # momentum 0.9: moving stats must track fast under wide gain randomization
    x = layers.BatchNormalization(momentum=0.9)(x)
    x = layers.MaxPooling1D(pool_size=2)(x)
    x = layers.LSTM(128, return_sequences=True, unroll=True)(x)
    x = layers.LSTM(64, unroll=True)(x)
    x = layers.Dense(128, activation="relu")(x)
    x = layers.Dropout(0.4)(x)
    x = layers.Dense(64, activation="relu")(x)
    out = layers.Dense(num_classes, activation="softmax", name="attack_class")(x)

    model = models.Model(inp, out, name="cnn_lstm_sca_detector_v2")
    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=learning_rate,
                                           weight_decay=1e-5),
        loss=tf.keras.losses.CategoricalCrossentropy(
            label_smoothing=label_smoothing),
        metrics=["accuracy"],
    )
    return model


def build_feat80_wrapper(model, feature_dim: int = FEATURE_DIM):
    """Input(D) -> RepeatVector(100) -> model  (the deployed tiled path).

    D is 80 (v1/v2/v3) or 88 (v4 feature_version=2)."""
    _import_tf()
    from tensorflow.keras import layers, models
    inp = layers.Input(shape=(feature_dim,), name="feat80")
    out = model(layers.RepeatVector(SEQ_LEN)(inp))
    return models.Model(inp, out, name="v2_feat80_wrapper")


# --------------------------------------------------------------------------- #
# trainer
# --------------------------------------------------------------------------- #
class V2Trainer:
    def __init__(self, model_dir: str = "models/trained",
                 n_classes: int = N_CLASSES, feature_dim: int = FEATURE_DIM):
        self.model_dir = Path(model_dir)
        self.n_classes = n_classes           # 9 for v3 (UNKNOWN head)
        self.feature_dim = feature_dim       # 80 (v1/v2/v3) or 88 (v4)
        self.model = None
        self.history: dict = {}
        self.temperature: float = 1.0

    # ------------------------------- stage 1 ------------------------------- #
    def fit_clean(self, Xtr, ytr, Xva, yva, epochs=30, batch_size=256,
                  class_weight: dict | None = None, patience=8,
                  ckpt_name: str = "_v2_stage1.keras"):
        tf = _import_tf()
        if self.model is None:
            self.model = build_model_v2(
                input_shape=(SEQ_LEN, self.feature_dim),
                num_classes=self.n_classes)
        ytr_1h = np.eye(self.n_classes, dtype=np.float32)[ytr]
        yva_1h = np.eye(self.n_classes, dtype=np.float32)[yva]
        sw = None
        if class_weight:
            sw = np.asarray([class_weight.get(int(c), 1.0) for c in ytr],
                            dtype=np.float32)
        self.model_dir.mkdir(parents=True, exist_ok=True)
        ckpt = self.model_dir / ckpt_name
        cbs = [
            tf.keras.callbacks.EarlyStopping(patience=patience, monitor="val_accuracy",
                                             restore_best_weights=True),
            tf.keras.callbacks.ReduceLROnPlateau(factor=0.5, patience=4,
                                                 monitor="val_loss"),
            tf.keras.callbacks.ModelCheckpoint(str(ckpt), save_best_only=True,
                                               monitor="val_accuracy"),
        ]
        h = self.model.fit(Xtr, ytr_1h, sample_weight=sw,
                           validation_data=(Xva, yva_1h),
                           epochs=epochs, batch_size=batch_size,
                           callbacks=cbs, verbose=2)
        self.history["stage1"] = {k: [float(v) for v in vs]
                                  for k, vs in h.history.items()}
        logger.info(f"stage1 best val_acc="
                    f"{max(h.history.get('val_accuracy', [0])):.4f}")
        return self.history["stage1"]

    # ------------------------------- stage 2 ------------------------------- #
    def fit_adversarial(self, Xf, yf, Xbag, ybag, Xva, yva,
                        epochs=6, batch_size=128, lr=1e-4,
                        eps_choices=(0.1, 0.15, 0.15, 0.2, 0.25), pgd_steps=10,
                        adv_fraction=0.9, clip=None, ckpt_prefix="_v2_adv_ep",
                        label_smoothing=0.05):
        """PGD adversarial fine-tune on the tiled feat-80 path.

        Xf/yf: single 80-dim feature vectors (deployed attack surface).
        Xbag/ybag: clean mixed-bag (100,80) sequences interleaved every step to
        retain bag-mode accuracy. clip: (lo,hi) per-feature box (as ART uses).
        """
        tf = _import_tf()
        wrapper = build_feat80_wrapper(self.model, self.feature_dim)
        opt = tf.keras.optimizers.Adam(learning_rate=lr, weight_decay=1e-5)
        loss_fn = tf.keras.losses.CategoricalCrossentropy(
            label_smoothing=label_smoothing)
        lo = tf.constant(clip[0], tf.float32) if clip is not None else None
        hi = tf.constant(clip[1], tf.float32) if clip is not None else None

        @tf.function
        def pgd(x, y1h, eps, alpha):
            adv = x + tf.random.uniform(tf.shape(x), -eps, eps)
            if lo is not None:
                adv = tf.clip_by_value(adv, lo, hi)
            for _ in range(pgd_steps):   # python int -> unrolled, tape-safe
                with tf.GradientTape() as tape:
                    tape.watch(adv)
                    l = loss_fn(y1h, wrapper(adv, training=False))
                g = tape.gradient(l, adv)
                adv = adv + alpha * tf.sign(g)
                adv = tf.clip_by_value(adv, x - eps, x + eps)
                if lo is not None:
                    adv = tf.clip_by_value(adv, lo, hi)
            return tf.stop_gradient(adv)

        @tf.function
        def step_flat(xb, yb, eps, alpha, frac):
            n_adv = tf.cast(tf.cast(tf.shape(xb)[0], tf.float32) * frac, tf.int32)
            adv = pgd(xb[:n_adv], yb[:n_adv], eps, alpha)
            x_all = tf.concat([adv, xb[n_adv:]], axis=0)
            with tf.GradientTape() as tape:
                l = loss_fn(yb, wrapper(x_all, training=True))
            g = tape.gradient(l, wrapper.trainable_variables)
            opt.apply_gradients(zip(g, wrapper.trainable_variables))
            return l

        @tf.function
        def step_bag(xb, yb):
            with tf.GradientTape() as tape:
                l = loss_fn(yb, self.model(xb, training=True))
            g = tape.gradient(l, self.model.trainable_variables)
            opt.apply_gradients(zip(g, self.model.trainable_variables))
            return l

        yf_1h = np.eye(self.n_classes, dtype=np.float32)[yf]
        ybag_1h = np.eye(self.n_classes, dtype=np.float32)[ybag]
        yva_1h = np.eye(self.n_classes, dtype=np.float32)[yva]
        n_flat, n_bag = len(yf), len(ybag)
        rng = np.random.default_rng(0)
        # class-balanced flat batches: PGD steps that starve a class collapse
        # its boundary (esp. the tight NO_ATTACK<->TIMING pair). Draw batch_size
        # indices evenly across the 8 classes every step.
        by_cls = [np.where(yf == c)[0] for c in range(self.n_classes)
                  if (yf == c).any()]
        per_cls = max(1, batch_size // len(by_cls))
        log = {"adv_loss": [], "bag_loss": [], "val_acc": []}
        for ep in range(epochs):
            t0 = time.time()
            perm_b = rng.permutation(n_bag)
            al, bl = [], []
            # clean bag stream at FULL batch weight: adversarial pressure on
            # the flat (tiled) surface must not erode the augmented-domain
            # boundaries the bags carry (real-scale benign, families)
            bag_bs = batch_size
            n_steps = n_flat // batch_size
            for i in range(n_steps):
                fi = np.concatenate([rng.choice(ix, per_cls, replace=len(ix) < per_cls)
                                     for ix in by_cls])
                rng.shuffle(fi)
                eps = float(rng.choice(eps_choices))
                l1 = step_flat(Xf[fi], yf_1h[fi],
                               tf.constant(eps, tf.float32),
                               tf.constant(eps / 4.0, tf.float32),
                               tf.constant(adv_fraction, tf.float32))
                al.append(float(l1))
                bi = perm_b[(i * bag_bs) % n_bag:(i * bag_bs) % n_bag + bag_bs]
                if len(bi):
                    bl.append(float(step_bag(Xbag[bi], ybag_1h[bi])))
            va = float(np.mean(
                self.model.predict(Xva, batch_size=512, verbose=0).argmax(1) == yva))
            log["adv_loss"].append(float(np.mean(al)))
            log["bag_loss"].append(float(np.mean(bl)))
            log["val_acc"].append(va)
            logger.info(f"adv-ft epoch {ep + 1}/{epochs}: adv_loss={np.mean(al):.4f} "
                        f"bag_loss={np.mean(bl):.4f} val_acc={va:.4f} "
                        f"({time.time() - t0:.0f}s)")
            # per-epoch checkpoint: robustness-vs-boundary trade-off is picked
            # AFTERWARDS by evaluating each epoch on the proxy gates
            self.model.save(str(self.model_dir / f"{ckpt_prefix}{ep + 1}.keras"))
        self.history["stage2_adv"] = log
        return log

    # ---------------------------- calibration ------------------------------ #
    def calibrate_temperature(self, Xva, yva, t_grid=None,
                              ece_target: float = 0.03,
                              fixed_T: float | None = None) -> float:
        """Fold the LEAST-sharpening T that meets the ECE target into the Dense.

        NLL-optimal T over-sharpens an under-confident adversarially-trained
        model (logits x 1/T amplifies input gradients -> measurably easier
        PGD evasion). Calibration only needs ECE <= target, so among all T
        achieving it we take the one closest to 1 (fallback: NLL-optimal).
        """
        probs = self.model.predict(Xva, batch_size=512, verbose=0)
        logp = np.log(np.clip(probs, 1e-12, 1.0))
        onehot = np.eye(self.n_classes)[yva]
        correct = probs.argmax(1) == np.asarray(yva)
        grid = t_grid if t_grid is not None else np.linspace(0.15, 5.0, 195)

        def scaled(T):
            z = logp / T
            z -= z.max(1, keepdims=True)
            p = np.exp(z)
            return p / p.sum(1, keepdims=True)

        def nll(T):
            p = scaled(T)
            return -np.mean(np.log(np.clip((p * onehot).sum(1), 1e-12, 1.0)))

        def ece_of(T):
            conf = scaled(T).max(1)
            edges = np.linspace(0, 1, 11)
            e = 0.0
            for i in range(10):
                m = (conf > edges[i]) & (conf <= edges[i + 1])
                if m.any():
                    e += m.mean() * abs(correct[m].mean() - conf[m].mean())
            return float(e)

        if fixed_T is not None:
            # T pre-chosen on a proxy sweep balancing ECE against PGD-gradient
            # amplification (sharpening logits makes evasion easier)
            T = float(fixed_T)
        else:
            ok = [t for t in grid if ece_of(t) <= ece_target]
            if ok:
                T = float(min(ok, key=lambda t: abs(np.log(t))))
            else:
                T = float(grid[int(np.argmin([nll(t) for t in grid]))])
        self.temperature = T
        # fold: softmax((Wx+b)/T) — scale the final Dense kernel and bias
        final = self.model.get_layer("attack_class")
        W, b = final.get_weights()
        final.set_weights([W / T, b / T])
        logger.info(f"temperature calibration: T={T:.3f} folded into attack_class")
        return T

    # ------------------------------ save ----------------------------------- #
    def save(self, h5_path: str) -> str:
        Path(h5_path).parent.mkdir(parents=True, exist_ok=True)
        self.model.save(h5_path)
        logger.info(f"saved {h5_path}")
        return h5_path

    def convert_to_tflite(self, h5_path: str) -> str:
        tf = _import_tf()
        tflite_path = str(Path(h5_path).with_suffix(".tflite"))
        conv = tf.lite.TFLiteConverter.from_keras_model(self.model)
        conv.optimizations = [tf.lite.Optimize.DEFAULT]
        conv.target_spec.supported_types = [tf.float16]
        blob = conv.convert()
        Path(tflite_path).write_bytes(blob)
        # must load on the STOCK interpreter (pure-builtin graph, no Flex)
        interp = tf.lite.Interpreter(tflite_path)
        interp.allocate_tensors()
        logger.info(f"tflite (fp16, builtin-only) saved: {tflite_path} "
                    f"({len(blob) / 1e6:.2f} MB)")
        return tflite_path

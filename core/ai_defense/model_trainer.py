"""CNN-LSTM hybrid trainer for side-channel attack classification (Task 6.1).

Architecture (input (sequence_length=100, feature_dim=80) -> 8 classes):
  Conv1D(64,3) -> BN -> Conv1D(128,3) -> MaxPool -> Dropout(0.25)
  -> Conv1D(256,3) -> BN -> MaxPool -> LSTM(128, seq) -> LSTM(64)
  -> Dense(128) -> Dropout(0.4) -> Dense(64) -> Dense(8, softmax)

The two LSTM layers use ``unroll=True``: after two MaxPool1D(2) layers the
sequence is a fixed 25 steps, so unrolling is cheap and — crucially — lets the
model convert to a *pure-builtin* float16 TFLite graph that loads on the stock
interpreter (no Flex delegate).

NOTE (honesty / paper rigor): the Phase-5 dataset rows are independent 80-dim
feature vectors per class.  A training "sequence" here is a *bag* of 100 i.i.d.
same-class vectors, so the LSTM models bag statistics, not real temporal order.
The 8 synthetic classes are near-perfectly separable (a plain RandomForest
scores ~100%); reported accuracy reflects that separability, not validated
silicon. This is disclosed in the training report.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from loguru import logger

CLASS_NAMES = [
    "NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT", "CACHE", "COMBINED",
]
NUM_CLASSES = len(CLASS_NAMES)
SEQ_LEN = 100
FEATURE_DIM = 80


def _import_tf():
    try:
        import tensorflow as tf  # noqa: F401
    except ModuleNotFoundError:  # Windows: TF installed at C:\ztf (long-path)
        import sys
        sys.path.insert(0, r"C:\ztf")
    import tensorflow as tf
    return tf


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #
def build_model(input_shape: tuple = (SEQ_LEN, FEATURE_DIM),
                num_classes: int = NUM_CLASSES):
    """Build + compile the CNN-LSTM hybrid exactly per the Phase 6 spec."""
    tf = _import_tf()
    from tensorflow.keras import layers, models

    inp = layers.Input(shape=input_shape, name="trace_seq")
    x = layers.Conv1D(64, 3, activation="relu", padding="same")(inp)   # L1
    x = layers.BatchNormalization()(x)                                  # L2
    x = layers.Conv1D(128, 3, activation="relu", padding="same")(x)     # L3
    x = layers.MaxPooling1D(pool_size=2)(x)                             # L4
    x = layers.Dropout(0.25)(x)                                        # L5
    x = layers.Conv1D(256, 3, activation="relu", padding="same")(x)     # L6
    x = layers.BatchNormalization()(x)                                  # L7
    x = layers.MaxPooling1D(pool_size=2)(x)                            # L8
    x = layers.LSTM(128, return_sequences=True, unroll=True)(x)         # L9
    x = layers.LSTM(64, unroll=True)(x)                                # L10
    x = layers.Dense(128, activation="relu")(x)                        # L11
    x = layers.Dropout(0.4)(x)                                         # L12
    x = layers.Dense(64, activation="relu")(x)                         # L13
    out = layers.Dense(num_classes, activation="softmax",
                       name="attack_class")(x)                          # L14

    model = models.Model(inp, out, name="cnn_lstm_sca_detector")
    optimizer = tf.keras.optimizers.Adam(learning_rate=1e-3, weight_decay=1e-5)
    model.compile(
        optimizer=optimizer,
        loss="sparse_categorical_crossentropy",
        metrics=["accuracy"],
    )
    return model


# --------------------------------------------------------------------------- #
# Trainer
# --------------------------------------------------------------------------- #
class ModelTrainer:
    def __init__(self, model_dir: str = "models/trained",
                 input_shape: tuple = (SEQ_LEN, FEATURE_DIM)):
        self.model_dir = Path(model_dir)
        self.input_shape = input_shape
        self.model = None
        self._history = None
        self._confusion = None
        self._eval = None

    # ------------------------------ building ------------------------------- #
    def build_model(self, input_shape: tuple | None = None):
        self.model = build_model(input_shape or self.input_shape, NUM_CLASSES)
        return self.model

    # --------------------------- sequence builder -------------------------- #
    @staticmethod
    def _make_sequences(X: np.ndarray, y: np.ndarray, per_class: int,
                        seq_len: int, rng: np.random.Generator,
                        augment: bool = False) -> tuple[np.ndarray, np.ndarray]:
        """Build per-class bags of ``seq_len`` i.i.d. feature vectors."""
        seqs, labels = [], []
        for cls in range(NUM_CLASSES):
            pool = X[y == cls]
            if len(pool) == 0:
                continue
            for _ in range(per_class):
                idx = rng.integers(0, len(pool), size=seq_len)
                seq = pool[idx].astype(np.float32)
                if augment:
                    seq = seq + rng.normal(0.0, 0.01, seq.shape).astype(np.float32)
                    seq = np.roll(seq, int(rng.integers(-5, 6)), axis=0)  # time-shift +/-5
                seqs.append(seq)
                labels.append(cls)
        Xs = np.stack(seqs).astype(np.float32)
        ys = np.array(labels, dtype=np.int64)
        perm = rng.permutation(len(ys))
        return Xs[perm], ys[perm]

    # ------------------------------ training ------------------------------- #
    def train(self, dataset_path: str, epochs: int = 50, batch_size: int = 256,
              seq_per_class_train: int = 1000, seq_per_class_eval: int = 200,
              seed: int = 42, tensorboard: bool = False) -> dict:
        """Load the HDF5 dataset, build sequences, and train the CNN-LSTM."""
        import h5py
        tf = _import_tf()
        rng = np.random.default_rng(seed)

        with h5py.File(dataset_path, "r") as f:
            Xtr, ytr = f["X_train"][:], f["y_train"][:]
            Xva, yva = f["X_val"][:], f["y_val"][:]
            Xte, yte = f["X_test"][:], f["y_test"][:]

        Xtr_s, ytr_s = self._make_sequences(Xtr, ytr, seq_per_class_train,
                                             SEQ_LEN, rng, augment=True)
        Xva_s, yva_s = self._make_sequences(Xva, yva, seq_per_class_eval,
                                            SEQ_LEN, rng)
        self._test = self._make_sequences(Xte, yte, seq_per_class_eval, SEQ_LEN, rng)
        logger.info(f"Sequences: train={len(ytr_s)} val={len(yva_s)} test={len(self._test[1])}")

        if self.model is None:
            self.build_model()

        # balanced class weights
        from sklearn.utils.class_weight import compute_class_weight
        classes = np.arange(NUM_CLASSES)
        weights = compute_class_weight("balanced", classes=classes, y=ytr_s)
        class_weight = {int(c): float(w) for c, w in zip(classes, weights)}

        self.model_dir.mkdir(parents=True, exist_ok=True)
        ckpt = self.model_dir / "_best.keras"
        callbacks = [
            tf.keras.callbacks.EarlyStopping(patience=10, restore_best_weights=True,
                                             monitor="val_accuracy"),
            tf.keras.callbacks.ReduceLROnPlateau(factor=0.5, patience=5,
                                                 monitor="val_loss"),
            tf.keras.callbacks.ModelCheckpoint(str(ckpt), save_best_only=True,
                                               monitor="val_accuracy"),
        ]
        if tensorboard:
            callbacks.append(tf.keras.callbacks.TensorBoard(
                log_dir=str(self.model_dir / "tb_logs")))

        history = self.model.fit(
            Xtr_s, ytr_s,
            validation_data=(Xva_s, yva_s),
            epochs=epochs, batch_size=batch_size,
            class_weight=class_weight, callbacks=callbacks, verbose=2,
        )
        self._history = history.history
        logger.info(f"Training done: best val_acc="
                    f"{max(self._history.get('val_accuracy', [0])):.4f}")
        return self._history

    # ----------------------------- evaluation ------------------------------ #
    def evaluate(self, test_path: str | None = None) -> dict:
        """Evaluate on the held-out test sequences; returns rich metrics."""
        from sklearn.metrics import (accuracy_score, f1_score, precision_score,
                                     recall_score, confusion_matrix, roc_auc_score)
        if test_path is not None:
            import h5py
            rng = np.random.default_rng(7)
            with h5py.File(test_path, "r") as f:
                Xte, yte = f["X_test"][:], f["y_test"][:]
            X_seq, y_true = self._make_sequences(Xte, yte, 200, SEQ_LEN, rng)
        else:
            X_seq, y_true = self._test

        probs = self.model.predict(X_seq, batch_size=512, verbose=0)
        y_pred = probs.argmax(axis=1)

        self._confusion = confusion_matrix(y_true, y_pred, labels=range(NUM_CLASSES))
        # NO_ATTACK = class 0 ; attacks = classes 1..7
        normal = y_true == 0
        attack = ~normal
        fp = int(np.sum((y_pred[normal] != 0))) if normal.any() else 0
        fn = int(np.sum((y_pred[attack] == 0))) if attack.any() else 0
        fp_rate = fp / max(1, int(normal.sum()))
        fn_rate = fn / max(1, int(attack.sum()))
        try:
            auc = float(roc_auc_score(y_true, probs, multi_class="ovr"))
        except Exception:  # noqa: BLE001
            auc = float("nan")

        self._eval = {
            "test_accuracy": float(accuracy_score(y_true, y_pred)),
            "test_f1_macro": float(f1_score(y_true, y_pred, average="macro")),
            "test_precision_macro": float(precision_score(y_true, y_pred,
                                                          average="macro", zero_division=0)),
            "test_recall_macro": float(recall_score(y_true, y_pred,
                                                    average="macro", zero_division=0)),
            "test_auc_ovr": auc,
            "false_positive_rate": float(fp_rate),
            "false_negative_rate": float(fn_rate),
            "n_test": int(len(y_true)),
        }
        logger.info(f"Eval: acc={self._eval['test_accuracy']:.4f} "
                    f"f1={self._eval['test_f1_macro']:.4f} "
                    f"fp={fp_rate:.4f} fn={fn_rate:.4f}")
        return self._eval

    def get_confusion_matrix(self) -> np.ndarray:
        if self._confusion is None:
            raise RuntimeError("call evaluate() first")
        return self._confusion

    # ------------------------------ saving --------------------------------- #
    def save_model(self, model_path: str) -> bool:
        if self.model is None:
            raise RuntimeError("no model to save")
        Path(model_path).parent.mkdir(parents=True, exist_ok=True)
        self.model.save(model_path)
        logger.info(f"Model saved: {model_path}")
        return Path(model_path).exists()

    def convert_to_tflite(self, model_path: str) -> str:
        """Convert the in-memory model to a float16 TFLite file next to ``model_path``."""
        tf = _import_tf()
        if self.model is None:
            self.model = tf.keras.models.load_model(model_path)
        tflite_path = str(Path(model_path).with_suffix(".tflite"))
        converter = tf.lite.TFLiteConverter.from_keras_model(self.model)
        converter.optimizations = [tf.lite.Optimize.DEFAULT]
        converter.target_spec.supported_types = [tf.float16]
        blob = converter.convert()
        Path(tflite_path).write_bytes(blob)
        logger.info(f"TFLite (float16) saved: {tflite_path} ({len(blob)/1e6:.2f} MB)")
        return tflite_path

    # ------------------------------ plotting ------------------------------- #
    def plot_training_curves(self, history, output_path: str) -> str:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        h = history.history if hasattr(history, "history") else history
        fig, ax = plt.subplots(1, 2, figsize=(11, 4))
        ax[0].plot(h.get("accuracy", []), label="train")
        ax[0].plot(h.get("val_accuracy", []), label="val")
        ax[0].set_title("Accuracy"); ax[0].set_xlabel("epoch"); ax[0].legend()
        ax[1].plot(h.get("loss", []), label="train")
        ax[1].plot(h.get("val_loss", []), label="val")
        ax[1].set_title("Loss"); ax[1].set_xlabel("epoch"); ax[1].legend()
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        fig.tight_layout(); fig.savefig(output_path, dpi=120); plt.close(fig)
        return output_path

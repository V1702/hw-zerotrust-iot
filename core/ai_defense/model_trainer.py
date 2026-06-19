"""CNN-LSTM model trainer for side-channel attack classification."""
from __future__ import annotations
import numpy as np
from pathlib import Path
from loguru import logger


ATTACK_CLASSES = ["normal", "spa_attack", "dpa_attack", "timing_attack", "em_attack", "fault_injection"]
NUM_CLASSES = len(ATTACK_CLASSES)


def build_model(feature_dim: int = 256, num_classes: int = NUM_CLASSES):
    import tensorflow as tf
    from tensorflow.keras import layers, models

    inp = layers.Input(shape=(feature_dim, 1), name="trace_input")

    x = layers.Conv1D(64, 3, activation="relu", padding="same")(inp)
    x = layers.MaxPooling1D(2)(x)
    x = layers.Dropout(0.25)(x)

    x = layers.Conv1D(128, 3, activation="relu", padding="same")(x)
    x = layers.MaxPooling1D(2)(x)
    x = layers.Dropout(0.25)(x)

    x = layers.Conv1D(256, 3, activation="relu", padding="same")(x)
    x = layers.MaxPooling1D(2)(x)

    x = layers.LSTM(128, return_sequences=True)(x)
    x = layers.Dropout(0.3)(x)
    x = layers.LSTM(64)(x)
    x = layers.Dropout(0.3)(x)

    x = layers.Dense(128, activation="relu")(x)
    x = layers.Dropout(0.4)(x)
    x = layers.Dense(64, activation="relu")(x)
    out = layers.Dense(num_classes, activation="softmax", name="class_output")(x)

    model = models.Model(inp, out, name="side_channel_cnn_lstm")
    model.compile(
        optimizer="adam",
        loss="categorical_crossentropy",
        metrics=["accuracy"],
    )
    return model


class ModelTrainer:
    def __init__(self, model_dir: str = "models/trained", feature_dim: int = 256):
        self.model_dir = Path(model_dir)
        self.feature_dim = feature_dim
        self.model = None

    def train(self, X: np.ndarray, y: np.ndarray,
              epochs: int = 100, batch_size: int = 32,
              validation_split: float = 0.15) -> dict:
        import tensorflow as tf

        self.model = build_model(self.feature_dim)
        X_reshaped = X.reshape(X.shape[0], X.shape[1], 1)
        y_cat = tf.keras.utils.to_categorical(y, NUM_CLASSES)

        callbacks = [
            tf.keras.callbacks.EarlyStopping(patience=15, restore_best_weights=True),
            tf.keras.callbacks.ReduceLROnPlateau(factor=0.5, patience=5),
        ]

        history = self.model.fit(
            X_reshaped, y_cat,
            epochs=epochs, batch_size=batch_size,
            validation_split=validation_split,
            callbacks=callbacks, verbose=1,
        )
        logger.info(f"Training complete: val_acc={max(history.history.get('val_accuracy', [0])):.4f}")
        return history.history

    def save(self, name: str = "side_channel_detector"):
        if self.model is None:
            raise RuntimeError("No model trained yet")
        path = self.model_dir / name
        self.model.save(path)
        logger.info(f"Model saved: {path}")

    def load(self, name: str = "side_channel_detector"):
        import tensorflow as tf
        path = self.model_dir / name
        self.model = tf.keras.models.load_model(path)
        logger.info(f"Model loaded: {path}")

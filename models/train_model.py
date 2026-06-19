#!/usr/bin/env python3
"""Phase 6 training pipeline (Task 6.3).

Loads the Phase-5 HDF5 dataset, trains the CNN-LSTM side-channel attack
detector, evaluates it, and emits the trained artefacts + reports:

    models/trained/zerotrust_ai_v1.h5
    models/trained/zerotrust_ai_v1.tflite      (float16, pure-builtin)
    models/trained/model_metadata.json
    models/trained/confusion_matrix.png
    models/trained/training_report.json

A RandomForest single-vector baseline is also reported for comparison
(paper rigor), along with an explicit limitations note: the 8 synthetic
classes are near-perfectly separable, so these numbers reflect the
generator's class separability, NOT validated silicon measurements.

Usage:
    python models/train_model.py [--epochs N] [--seq-per-class-train N]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

# allow running as `python models/train_model.py` from the project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.ai_defense.model_trainer import (
    ModelTrainer, CLASS_NAMES, NUM_CLASSES, SEQ_LEN, FEATURE_DIM,
)

DATASET = "models/training_data/processed/dataset.h5"
OUT_DIR = Path("models/trained")
H5_PATH = OUT_DIR / "zerotrust_ai_v1.h5"


def randomforest_baseline(dataset_path: str) -> dict:
    """Single-vector RandomForest baseline (fast, for comparison)."""
    import h5py
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.metrics import accuracy_score, f1_score
    with h5py.File(dataset_path, "r") as f:
        Xtr, ytr = f["X_train"][:30000], f["y_train"][:30000]
        Xte, yte = f["X_test"][:10000], f["y_test"][:10000]
    rf = RandomForestClassifier(n_estimators=80, n_jobs=-1, random_state=0).fit(Xtr, ytr)
    p = rf.predict(Xte)
    return {"model": "RandomForest(single-vector)",
            "test_accuracy": float(accuracy_score(yte, p)),
            "test_f1_macro": float(f1_score(yte, p, average="macro"))}


def plot_confusion(cm: np.ndarray, output_path: str) -> str:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    cmn = cm.astype(float) / cm.sum(axis=1, keepdims=True).clip(min=1)
    fig, ax = plt.subplots(figsize=(7.5, 6.5))
    im = ax.imshow(cmn, cmap="Blues", vmin=0, vmax=1)
    ax.set_xticks(range(NUM_CLASSES)); ax.set_yticks(range(NUM_CLASSES))
    ax.set_xticklabels(CLASS_NAMES, rotation=45, ha="right")
    ax.set_yticklabels(CLASS_NAMES)
    ax.set_xlabel("Predicted"); ax.set_ylabel("True")
    ax.set_title("CNN-LSTM Side-Channel Attack Confusion Matrix (normalised)")
    for i in range(NUM_CLASSES):
        for j in range(NUM_CLASSES):
            ax.text(j, i, f"{cmn[i, j]:.2f}", ha="center", va="center",
                    color="white" if cmn[i, j] > 0.5 else "black", fontsize=8)
    fig.colorbar(im, ax=ax, fraction=0.046)
    fig.tight_layout(); fig.savefig(output_path, dpi=120); plt.close(fig)
    return output_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=DATASET)
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--batch-size", type=int, default=256)
    ap.add_argument("--seq-per-class-train", type=int, default=800)
    ap.add_argument("--seq-per-class-eval", type=int, default=200)
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    # 1-3. build + train
    trainer = ModelTrainer(model_dir=str(OUT_DIR))
    trainer.build_model()
    print(trainer.model.summary())
    history = trainer.train(
        args.dataset, epochs=args.epochs, batch_size=args.batch_size,
        seq_per_class_train=args.seq_per_class_train,
        seq_per_class_eval=args.seq_per_class_eval,
    )

    # 4-5. evaluate + confusion matrix
    metrics = trainer.evaluate()
    cm = trainer.get_confusion_matrix()
    plot_confusion(cm, str(OUT_DIR / "confusion_matrix.png"))
    trainer.plot_training_curves(history, str(OUT_DIR / "training_curves.png"))

    # 6. save keras + tflite (float16)
    trainer.save_model(str(H5_PATH))
    tflite_path = trainer.convert_to_tflite(str(H5_PATH))

    baseline = randomforest_baseline(args.dataset)
    elapsed = round(time.time() - t0, 1)

    # 7. reports
    report = {
        **metrics,
        "confusion_matrix": cm.tolist(),
        "class_names": CLASS_NAMES,
        "epochs_run": len(history.get("loss", [])),
        "baseline": baseline,
        "elapsed_s": elapsed,
        "limitations": (
            "Trained/evaluated on SYNTHETIC Phase-5 traces. The 8 classes are "
            "near-perfectly separable (RandomForest baseline ~100%), so these "
            "metrics reflect generator separability, not validated silicon. "
            "Training 'sequences' are bags of 100 i.i.d. same-class feature "
            "vectors (no real temporal order). For publication, validate on a "
            "real side-channel dataset (e.g. ASCAD/DPA-contest)."
        ),
    }
    (OUT_DIR / "training_report.json").write_text(json.dumps(report, indent=2))

    metadata = {
        "model_name": "zerotrust_ai_v1",
        "version": "v1",
        "architecture": "CNN-LSTM hybrid",
        "input_shape": [SEQ_LEN, FEATURE_DIM],
        "num_classes": NUM_CLASSES,
        "class_names": CLASS_NAMES,
        "feature_layout": "80-dim power features (64 FFT + 8 DWT + 8 stats)",
        "training_config": {
            "optimizer": "Adam(lr=1e-3, weight_decay=1e-5)",
            "loss": "sparse_categorical_crossentropy",
            "batch_size": args.batch_size,
            "epochs_run": report["epochs_run"],
            "augmentation": "gaussian_noise(std=0.01) + time_shift(+/-5)",
            "lstm_unroll": True,
        },
        "files": {"keras": H5_PATH.name, "tflite": Path(tflite_path).name},
        "test_accuracy": metrics["test_accuracy"],
        "test_f1_macro": metrics["test_f1_macro"],
    }
    (OUT_DIR / "model_metadata.json").write_text(json.dumps(metadata, indent=2))

    print("\n=== TRAINING COMPLETE ===")
    print(json.dumps({k: report[k] for k in
                      ["test_accuracy", "test_f1_macro", "test_precision_macro",
                       "test_recall_macro", "test_auc_ovr",
                       "false_positive_rate", "false_negative_rate",
                       "epochs_run", "elapsed_s"]}, indent=2))
    print("baseline:", baseline)


if __name__ == "__main__":
    main()

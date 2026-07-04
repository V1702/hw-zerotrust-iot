#!/usr/bin/env python3
"""Phase-B training driver — ``zerotrust_ai_v2`` (STEP 1 hardening).

Trains the hardened v2 detector against the PHASE_B_TRAINING_BRIEF.md §6 punch
list and emits NEW artifacts alongside the frozen v1 evidence:

    models/trained/zerotrust_ai_v2.h5
    models/trained/zerotrust_ai_v2.tflite       (float16, pure-builtin)
    models/trained/model_metadata_v2.json
    models/trained/training_report_v2.json
    models/trained/confusion_matrix_v2.png
    models/trained/training_curves_v2.png

v1 artifacts (zerotrust_ai_v1.*, model_metadata.json, training_report.json) are
NEVER touched. Training data is 100% SYNTHETIC (augmented Phase-5 generators +
parametric anomaly families); real ASCAD traces and the scripted A.3 zero-day
generators are evaluation-only. Training seed 20260703 != eval seed 20260702.

Usage:
    python models/train_model_v2.py [--epochs N] [--adv-epochs N] [--stage all|clean|adv]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models.training_v2 import data as D
from models.training_v2.trainer import V2Trainer, CLASS_NAMES, _import_tf

OUT_DIR = Path("models/trained")
H5_PATH = OUT_DIR / "zerotrust_ai_v2.h5"
STAGE1_CKPT = OUT_DIR / "_v2_stage1.keras"
TRAIN_SEED = 20260703

# punch #2 (CACHE/TIMING) + NO_ATTACK: its diversity grew (activity families
# x capture profiles), so it gets proportionally more sequence draws
OVERSAMPLE = {D.CACHE: 2.0, D.TIMING: 2.5, D.NO_ATTACK: 1.2}


def plot_confusion(cm, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    cmn = cm.astype(float) / cm.sum(axis=1, keepdims=True).clip(min=1)
    fig, ax = plt.subplots(figsize=(7.5, 6.5))
    im = ax.imshow(cmn, cmap="Blues", vmin=0, vmax=1)
    ax.set_xticks(range(8)); ax.set_yticks(range(8))
    ax.set_xticklabels(CLASS_NAMES, rotation=45, ha="right")
    ax.set_yticklabels(CLASS_NAMES)
    ax.set_xlabel("Predicted"); ax.set_ylabel("True")
    ax.set_title("v2 single-trace (tiled) confusion — clean synthetic (normalised)")
    for i in range(8):
        for j in range(8):
            ax.text(j, i, f"{cmn[i, j]:.2f}", ha="center", va="center",
                    color="white" if cmn[i, j] > 0.5 else "black", fontsize=8)
    fig.colorbar(im, ax=ax, fraction=0.046)
    fig.tight_layout(); fig.savefig(path, dpi=120); plt.close(fig)


def plot_curves(history, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    h = history.get("stage1", {})
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    ax[0].plot(h.get("accuracy", []), label="train")
    ax[0].plot(h.get("val_accuracy", []), label="val")
    ax[0].set_title("Stage-1 accuracy"); ax[0].set_xlabel("epoch"); ax[0].legend()
    ax[1].plot(h.get("loss", []), label="train")
    ax[1].plot(h.get("val_loss", []), label="val")
    a = history.get("stage2_adv", {})
    if a.get("adv_loss"):
        ax[1].plot(np.arange(len(h.get("loss", [])),
                             len(h.get("loss", [])) + len(a["adv_loss"])),
                   a["adv_loss"], label="stage-2 adv")
    ax[1].set_title("Loss"); ax[1].set_xlabel("epoch"); ax[1].legend()
    fig.tight_layout(); fig.savefig(path, dpi=120); plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool-per-class", type=int, default=9000)
    ap.add_argument("--val-pool-per-class", type=int, default=2000)
    ap.add_argument("--seq-per-class", type=int, default=1200)
    ap.add_argument("--val-seq-per-class", type=int, default=250)
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--adv-epochs", type=int, default=4)
    ap.add_argument("--adv-lr", type=float, default=1e-4)
    ap.add_argument("--adv-label-smoothing", type=float, default=0.05)
    ap.add_argument("--adv-ckpt-prefix", default="_v2_adv_ep")
    ap.add_argument("--adv-flat-samples", type=int, default=20000)
    ap.add_argument("--adv-bag-samples", type=int, default=3000)
    ap.add_argument("--batch-size", type=int, default=256)
    ap.add_argument("--seed", type=int, default=TRAIN_SEED)
    ap.add_argument("--stage", choices=["all", "clean", "adv", "calib"],
                    default="all",
                    help="'adv' resumes from the stage-1 checkpoint; 'calib' "
                         "loads --ckpt and only calibrates + saves artifacts")
    ap.add_argument("--ckpt", default=None,
                    help="checkpoint to finalize when --stage calib")
    ap.add_argument("--temperature", type=float, default=None,
                    help="fold this T directly instead of searching (chosen "
                         "on a proxy sweep; see ENG_NOTES Phase B)")
    args = ap.parse_args()

    tf = _import_tf()
    rng = np.random.default_rng(args.seed)
    np.random.seed(args.seed); tf.random.set_seed(args.seed)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    # ---------------- data ---------------- #
    # clean native-scale pool for calibration + confusion (gate-2/1 measurement
    # distribution: un-augmented synthetic, like the A.4 closed-set battery)
    print("[1/6] building feature pools ...", flush=True)
    Xc, yc, _ = D.build_feature_pool(600, args.seed + 2, augment=False)
    trainer = V2Trainer(model_dir=str(OUT_DIR))
    pool_stats = {}

    if args.stage == "calib":
        print(f"[2-4/6] skipped: finalizing checkpoint {args.ckpt}", flush=True)
        trainer.model = tf.keras.models.load_model(args.ckpt)
        trainer.history["resume_note"] = f"finalized from {args.ckpt}"
        pool_stats = {"note": f"calib-only run; see the training run that "
                              f"produced {args.ckpt}"}
    else:
        Xp, yp, pool_stats = D.build_feature_pool(args.pool_per_class, args.seed)
        Xv, yv, _ = D.build_feature_pool(args.val_pool_per_class, args.seed + 1)
        print(f"      pools: train={len(yp)} val={len(yv)} clean={len(yc)} "
              f"({time.time() - t0:.0f}s)", flush=True)

        print("[2/6] building mixed-bag sequences ...", flush=True)
        Xtr, ytr = D.make_mixed_bag_sequences(Xp, yp, args.seq_per_class, rng,
                                              oversample=OVERSAMPLE)
        Xva, yva = D.make_mixed_bag_sequences(Xv, yv, args.val_seq_per_class, rng)
        print(f"      sequences: train={len(ytr)} val={len(yva)} "
              f"({Xtr.nbytes / 1e6:.0f} MB)", flush=True)

    # ---------------- stage 1: clean ---------------- #
    if args.stage in ("all", "clean"):
        print("[3/6] stage-1 clean training ...", flush=True)
        trainer.fit_clean(Xtr, ytr, Xva, yva, epochs=args.epochs,
                          batch_size=args.batch_size)
    elif args.stage == "adv":
        src = args.ckpt or str(STAGE1_CKPT)
        print(f"[3/6] loading checkpoint {src} ...", flush=True)
        trainer.model = tf.keras.models.load_model(src)

    if args.stage == "clean":
        trainer.save(str(H5_PATH))
        print("stage-1 only: saved; stopping before adversarial fine-tune.")
        return

    # ---------------- stage 2: adversarial fine-tune ---------------- #
    if args.stage == "calib":
        return finalize(args, trainer, Xc, yc, rng, pool_stats, t0)
    # PGD examples live where the A.1 harness attacks: clean NATIVE-scale
    # features with that distribution's clip box (make_eval_set analogue)
    print("[4/6] stage-2 PGD adversarial fine-tune ...", flush=True)
    from models.robustness.art_wrapper import feature_clip_values
    # flat stream = 60% clean-native families (the A.1 attack surface) + 40%
    # fully-augmented samples so PGD eps-balls also protect the augmented
    # benign corridors (matched-real corner) instead of engulfing them
    n_adv_pc = max(500, int(args.adv_flat_samples * 0.6) // 8)
    Xa0, ya0, _ = D.build_feature_pool(n_adv_pc, args.seed + 3, augment=False,
                                       families=True)
    ai = rng.permutation(len(yp))[:int(args.adv_flat_samples * 0.4)]
    # NOTE: TIMING is now band-preserved (its period-7 tone survives aug), so it
    # no longer needs an adversarial oversample; the flat stream stays class-
    # balanced so PGD steps don't starve any class (earlier imbalance collapsed
    # NO_ATTACK/TIMING boundaries mid-run).
    Xa = np.concatenate([Xa0, Xp[ai]]).astype(np.float32)
    ya = np.concatenate([ya0, yp[ai]])
    sh = rng.permutation(len(ya))
    Xa, ya = Xa[sh], ya[sh]
    # tiled clean single-trace subset for the per-epoch val_acc readout
    vi = rng.permutation(len(yc))[:3000]
    Xva_flat = np.repeat(Xc[vi][:, None, :], D.SEQ_LEN, axis=1)
    # bag stream = the FULL augmented train set (boundary preservation)
    trainer.fit_adversarial(Xa, ya, Xtr, ytr,
                            Xva_flat, yc[vi],
                            epochs=args.adv_epochs, lr=args.adv_lr,
                            ckpt_prefix=args.adv_ckpt_prefix,
                            label_smoothing=args.adv_label_smoothing,
                            clip=feature_clip_values(Xa))
    return finalize(args, trainer, Xc, yc, rng, pool_stats, t0)


def finalize(args, trainer, Xc, yc, rng, pool_stats, t0):
    tf = _import_tf()  # noqa: F841  (kept: parity with main-path imports)
    # ---------------- stage 3: temperature calibration ---------------- #
    print("[5/6] temperature calibration ...", flush=True)
    ci = rng.permutation(len(yc))[:4000]
    Xcal = np.repeat(Xc[ci][:, None, :], D.SEQ_LEN, axis=1)
    T = trainer.calibrate_temperature(Xcal, yc[ci],
                                      fixed_T=getattr(args, "temperature", None))

    # ---------------- save + reports ---------------- #
    print("[6/6] saving artifacts + reports ...", flush=True)
    trainer.save(str(H5_PATH))
    tflite_path = trainer.convert_to_tflite(str(H5_PATH))

    # clean single-trace confusion for the report (native-scale synthetic)
    from sklearn.metrics import confusion_matrix, f1_score, accuracy_score
    Xct = np.repeat(Xc[:, None, :], D.SEQ_LEN, axis=1)
    pc = trainer.model.predict(Xct, batch_size=512, verbose=0).argmax(1)
    cm = confusion_matrix(yc, pc, labels=list(range(8)))
    plot_confusion(cm, str(OUT_DIR / "confusion_matrix_v2.png"))
    plot_curves(trainer.history, str(OUT_DIR / "training_curves_v2.png"))

    report = {
        "model_name": "zerotrust_ai_v2",
        "single_trace_clean_accuracy": round(float(accuracy_score(yc, pc)), 4),
        "single_trace_clean_macro_f1": round(float(
            f1_score(yc, pc, average="macro")), 4),
        "confusion_matrix": cm.tolist(),
        "class_names": CLASS_NAMES,
        "temperature": T,
        "history": trainer.history,
        "pool_stats": pool_stats,
        "elapsed_s": round(time.time() - t0, 1),
        "honesty": [
            "Training data is 100% SYNTHETIC: augmented Phase-5 generators plus "
            "parametric anomaly families (drift/sag->FAULT, chirp->EM, "
            "template->DPA). No real (ASCAD) trace was trained on.",
            "Domain randomization = coupled capture profiles (native / analog "
            "gain logU(0.2,5) / coarse gain logU(5,200), offsets to +-64, "
            "capture-length down/up-resampling == the deployment length-"
            "normaliser, noise sigma U(0,0.5), bandwidth smoothing) — a "
            "generic capture-chain envelope, not fitted to ASCAD statistics.",
            "The four scripted A.3 zero-day generators were never sampled for "
            "training. After Phase B their MORPHOLOGY FAMILIES are covered by "
            "the anomaly prior, so A.3 open-set numbers measure generalisation "
            "from that prior to unseen parameterisations, not true family-level "
            "novelty (disclosed in the paper/patent narrative).",
            "Metrics in this report are synthetic-only; real-trace and "
            "adversarial numbers come from the A.1-A.4 harness reports "
            "(robustness_v2_*.json / deployment_readiness_v2.json).",
        ],
    }
    (OUT_DIR / "training_report_v2.json").write_text(json.dumps(report, indent=2))

    metadata = {
        "model_name": "zerotrust_ai_v2",
        "version": "v2",
        "architecture": "CNN-LSTM hybrid + in-graph per-step LayerNormalization "
                        "input normaliser",
        "input_shape": [D.SEQ_LEN, D.FEATURE_DIM],
        "num_classes": 8,
        "class_names": CLASS_NAMES,
        "feature_layout": "80-dim power features (64 FFT + 8 DWT + 8 stats)",
        "training_config": {
            "optimizer": "Adam(lr=1e-3, weight_decay=1e-5)",
            "loss": "categorical_crossentropy(label_smoothing=0.05)",
            "batch_size": args.batch_size,
            "stage1_epochs_run": len(trainer.history.get("stage1", {})
                                     .get("loss", [])),
            "stage2_adv_epochs": args.adv_epochs,
            "adversarial_training": "PGD Linf eps in {0.05,0.1,0.15}, 7 steps, "
                                    "~50% of each batch, tiled feat-80 wrapper",
            "augmentation": "raw-trace domain randomization (offset/gain/noise/"
                            "shift) + anomaly families + mixed-bag N in "
                            "{1,2,5,10,25,50,100} (40% N=1)",
            "oversample": {CLASS_NAMES[k]: v for k, v in OVERSAMPLE.items()},
            "calibration": f"temperature T={T:.3f} folded into final Dense",
            "train_seed": args.seed,
            "lstm_unroll": True,
        },
        "files": {"keras": H5_PATH.name, "tflite": Path(tflite_path).name},
        "baseline_model": "zerotrust_ai_v1 (frozen; see model_metadata.json)",
    }
    (OUT_DIR / "model_metadata_v2.json").write_text(json.dumps(metadata, indent=2))

    print(f"\n=== v2 TRAINING COMPLETE ({report['elapsed_s']}s) ===")
    print(json.dumps({k: report[k] for k in
                      ("single_trace_clean_accuracy",
                       "single_trace_clean_macro_f1", "temperature")}, indent=2))


if __name__ == "__main__":
    main()

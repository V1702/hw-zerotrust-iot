#!/usr/bin/env python3
"""Phase-B/G3-closure training driver — ``zerotrust_ai_v3`` (9-class UNKNOWN head).

v3 = the v2 recipe (LayerNorm input normaliser + mixed-bag + anomaly families +
PGD adversarial fine-tune + folded temperature) PLUS a 9th open-set **UNKNOWN**
class that owns the intrinsically ambiguous NO_ATTACK<->TIMING faint-tone band
(``data.fam_faint_timing``). Rationale (ENG_NOTES Phase-B G3 OPEN ITEM): v2's
residual PGD eps=0.1 evasion (0.1133) was 100% benign NO_ATTACK<->TIMING
false-alarm flips because G1's TIMING-recall floor pins the NO_ATTACK/TIMING
boundary within PGD reach of clean benign samples. Giving the faint-tone middle
band its own class removes that constraint: UNKNOWN has no recall gate, so
adversarial training can push the benign decision core > eps away from every
neighbouring boundary while TIMING stays anchored on its strong-tone region.

Emits NEW artifacts alongside the frozen v1 + v2 evidence (never overwritten):

    models/trained/zerotrust_ai_v3.h5 / .tflite
    models/trained/model_metadata_v3.json / training_report_v3.json
    models/trained/confusion_matrix_v3.png / training_curves_v3.png

Training data is 100% SYNTHETIC. Train seed 20260705 != eval seed 20260702
!= proxy seed 20260801.

Usage:
    python models/train_model_v3.py [--epochs N] [--adv-epochs N] [--stage all|clean|adv|calib]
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
from models.training_v2.trainer import V2Trainer, CLASS_NAMES_V3, _import_tf

OUT_DIR = Path("models/trained")
H5_PATH = OUT_DIR / "zerotrust_ai_v3.h5"
STAGE1_CKPT = OUT_DIR / "_v3_stage1.keras"
TRAIN_SEED = 20260705
N_CLASSES = D.N_CLASSES_V3          # 9

# same class emphasis as v2; UNKNOWN gets a sub-unit share (it is a buffer
# class with no recall gate of its own — it must absorb the faint band without
# out-muscling TIMING or NO_ATTACK on their cores)
OVERSAMPLE = {D.CACHE: 2.0, D.TIMING: 3.5, D.NO_ATTACK: 1.2, D.UNKNOWN: 0.4}
UNKNOWN_POOL_FRAC = 0.5             # UNKNOWN pool size = frac * per-class size


def plot_confusion(cm, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    k = len(CLASS_NAMES_V3)
    cmn = cm.astype(float) / cm.sum(axis=1, keepdims=True).clip(min=1)
    fig, ax = plt.subplots(figsize=(8.2, 7))
    im = ax.imshow(cmn, cmap="Blues", vmin=0, vmax=1)
    ax.set_xticks(range(k)); ax.set_yticks(range(k))
    ax.set_xticklabels(CLASS_NAMES_V3, rotation=45, ha="right")
    ax.set_yticklabels(CLASS_NAMES_V3)
    ax.set_xlabel("Predicted"); ax.set_ylabel("True")
    ax.set_title("v3 single-trace (tiled) confusion — clean synthetic (normalised)")
    for i in range(k):
        for j in range(k):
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


def pool_with_unknown(per_class: int, seed: int, augment: bool = True,
                      families: bool | None = None):
    """8-class feature pool + the UNKNOWN faint-tone pool, shuffled together."""
    X8, y8, stats = D.build_feature_pool(per_class, seed, augment=augment,
                                         families=families)
    Xu, yu = D.build_unknown_pool(int(round(per_class * UNKNOWN_POOL_FRAC)),
                                  seed + 90, augment=augment)
    X = np.concatenate([X8, Xu]).astype(np.float32)
    y = np.concatenate([y8, yu])
    perm = np.random.default_rng(seed + 91).permutation(len(y))
    stats["unknown_pool"] = {"count": int(len(yu)),
                             "faint_tone_amp": list(D.FAINT_TONE_AMP),
                             "frac_of_per_class": UNKNOWN_POOL_FRAC}
    return X[perm], y[perm], stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool-per-class", type=int, default=9000)
    ap.add_argument("--val-pool-per-class", type=int, default=2000)
    ap.add_argument("--seq-per-class", type=int, default=1200)
    ap.add_argument("--val-seq-per-class", type=int, default=250)
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--adv-epochs", type=int, default=10)
    ap.add_argument("--adv-lr", type=float, default=1e-4)
    ap.add_argument("--adv-label-smoothing", type=float, default=0.05)
    ap.add_argument("--adv-ckpt-prefix", default="_v3_adv_ep")
    ap.add_argument("--adv-flat-samples", type=int, default=20000)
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
    # clean native-scale pool (calibration + confusion measurement distribution)
    print("[1/6] building feature pools (9-class, UNKNOWN head) ...", flush=True)
    Xc, yc, _ = pool_with_unknown(600, args.seed + 2, augment=False)
    trainer = V2Trainer(model_dir=str(OUT_DIR), n_classes=N_CLASSES)
    pool_stats = {}

    if args.stage == "calib":
        print(f"[2-4/6] skipped: finalizing checkpoint {args.ckpt}", flush=True)
        trainer.model = tf.keras.models.load_model(args.ckpt)
        trainer.history["resume_note"] = f"finalized from {args.ckpt}"
        pool_stats = {"note": f"calib-only run; see the training run that "
                              f"produced {args.ckpt}"}
    else:
        Xp, yp, pool_stats = pool_with_unknown(args.pool_per_class, args.seed)
        Xv, yv, _ = pool_with_unknown(args.val_pool_per_class, args.seed + 1)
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
                          batch_size=args.batch_size,
                          ckpt_name=STAGE1_CKPT.name)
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
    print("[4/6] stage-2 PGD adversarial fine-tune ...", flush=True)
    from models.robustness.art_wrapper import feature_clip_values
    # flat stream = 60% clean-native families + UNKNOWN (the A.1 attack
    # surface) + 40% fully-augmented samples (same recipe as v2)
    n_adv_pc = max(500, int(args.adv_flat_samples * 0.6) // N_CLASSES)
    Xa0, ya0, _ = pool_with_unknown(n_adv_pc, args.seed + 3, augment=False,
                                    families=True)
    ai = rng.permutation(len(yp))[:int(args.adv_flat_samples * 0.4)]
    Xa = np.concatenate([Xa0, Xp[ai]]).astype(np.float32)
    ya = np.concatenate([ya0, yp[ai]])
    sh = rng.permutation(len(ya))
    Xa, ya = Xa[sh], ya[sh]
    # tiled clean single-trace subset for the per-epoch val_acc readout
    vi = rng.permutation(len(yc))[:3000]
    Xva_flat = np.repeat(Xc[vi][:, None, :], D.SEQ_LEN, axis=1)
    trainer.fit_adversarial(Xa, ya, Xtr, ytr,
                            Xva_flat, yc[vi],
                            epochs=args.adv_epochs, lr=args.adv_lr,
                            ckpt_prefix=args.adv_ckpt_prefix,
                            label_smoothing=args.adv_label_smoothing,
                            clip=feature_clip_values(Xa))
    return finalize(args, trainer, Xc, yc, rng, pool_stats, t0)


def finalize(args, trainer, Xc, yc, rng, pool_stats, t0):
    tf = _import_tf()  # noqa: F841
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

    from sklearn.metrics import confusion_matrix, f1_score, accuracy_score
    Xct = np.repeat(Xc[:, None, :], D.SEQ_LEN, axis=1)
    pc = trainer.model.predict(Xct, batch_size=512, verbose=0).argmax(1)
    cm = confusion_matrix(yc, pc, labels=list(range(N_CLASSES)))
    plot_confusion(cm, str(OUT_DIR / "confusion_matrix_v3.png"))
    plot_curves(trainer.history, str(OUT_DIR / "training_curves_v3.png"))
    # headline metrics on the 8 PHYSICAL classes only (the §5 gate view);
    # UNKNOWN is a buffer class with no gate of its own
    m8 = yc < 8
    report = {
        "model_name": "zerotrust_ai_v3",
        "single_trace_clean_accuracy_8class": round(float(
            accuracy_score(yc[m8], pc[m8])), 4),
        "single_trace_clean_macro_f1_8class": round(float(
            f1_score(yc[m8], pc[m8], labels=list(range(8)), average="macro")), 4),
        "single_trace_clean_accuracy_9class": round(float(
            accuracy_score(yc, pc)), 4),
        "confusion_matrix": cm.tolist(),
        "class_names": CLASS_NAMES_V3,
        "temperature": T,
        "history": trainer.history,
        "pool_stats": pool_stats,
        "elapsed_s": round(time.time() - t0, 1),
        "honesty": [
            "Training data is 100% SYNTHETIC: augmented Phase-5 generators + "
            "parametric anomaly families + the v3 UNKNOWN faint-tone family "
            "(benign base + square-gated period-7 tone, |amp| in "
            f"{list(D.FAINT_TONE_AMP)} — the intrinsically ambiguous "
            "NO_ATTACK<->TIMING band). No real (ASCAD) trace was trained on.",
            "The UNKNOWN class is an OPEN-SET buffer: in the §5 gate metrics "
            "an UNKNOWN prediction on a labelled 8-class sample counts as an "
            "ERROR (strict scoring, no re-scoping); the deployed engine maps "
            "class 8 to name UNKNOWN / risk MEDIUM (anomaly alert).",
            "The four scripted A.3 zero-day generators were never sampled for "
            "training (same disclosure as v2).",
            "Metrics here are synthetic-only; real-trace and adversarial "
            "numbers come from the A.1-A.4 harness reports "
            "(robustness_v3_*.json / deployment_readiness_v3.json).",
        ],
    }
    (OUT_DIR / "training_report_v3.json").write_text(json.dumps(report, indent=2))

    metadata = {
        "model_name": "zerotrust_ai_v3",
        "version": "v3",
        "architecture": "CNN-LSTM hybrid + in-graph per-step LayerNormalization "
                        "input normaliser + 9th open-set UNKNOWN head",
        "input_shape": [D.SEQ_LEN, D.FEATURE_DIM],
        "num_classes": N_CLASSES,
        "class_names": CLASS_NAMES_V3,
        "feature_layout": "80-dim power features (64 FFT + 8 DWT + 8 stats)",
        "training_config": {
            "optimizer": "Adam(lr=1e-3, weight_decay=1e-5)",
            "loss": "categorical_crossentropy(label_smoothing=0.05)",
            "batch_size": args.batch_size,
            "stage1_epochs_run": len(trainer.history.get("stage1", {})
                                     .get("loss", [])),
            "stage2_adv_epochs": getattr(args, "adv_epochs", None),
            "adversarial_training": "PGD Linf eps in {0.1,0.15,0.15,0.2,0.25}, "
                                    "10 steps, adv_fraction 0.9, tiled feat-80 "
                                    "wrapper, class-balanced over 9 classes",
            "augmentation": "v2 domain randomization + anomaly families + "
                            "mixed-bag + UNKNOWN faint-tone family "
                            f"(amp {list(D.FAINT_TONE_AMP)}, pool frac "
                            f"{UNKNOWN_POOL_FRAC})",
            "oversample": {CLASS_NAMES_V3[k]: v for k, v in OVERSAMPLE.items()},
            "calibration": f"temperature T={T:.3f} folded into final Dense",
            "train_seed": args.seed,
            "lstm_unroll": True,
        },
        "files": {"keras": H5_PATH.name, "tflite": Path(tflite_path).name},
        "baseline_models": "zerotrust_ai_v1 + v2 (frozen; see model_metadata*.json)",
    }
    (OUT_DIR / "model_metadata_v3.json").write_text(json.dumps(metadata, indent=2))

    print(f"\n=== v3 TRAINING COMPLETE ({report['elapsed_s']}s) ===")
    print(json.dumps({k: report[k] for k in
                      ("single_trace_clean_accuracy_8class",
                       "single_trace_clean_macro_f1_8class",
                       "temperature")}, indent=2))


if __name__ == "__main__":
    main()

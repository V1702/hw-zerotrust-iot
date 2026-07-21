#!/usr/bin/env python3
"""Phase-V5 specificity-hardening training driver — ``zerotrust_ai_v5``.

v5 = the v4 recipe BYTE-IDENTICAL (88-dim feature_version=2, 9-class UNKNOWN
head, PGD adversarial fine-tune, folded temperature, OVERSAMPLE / SPREAD_FRAC /
FAINT band / clean pool / pink-camouflage constants unchanged, TRAIN_SEED
20260711) PLUS exactly ONE data change (V5_SPECIFICITY_PLAN.md §3/§4):

  ben_supply: a benign SUPPLY-FLUCTUATION family (elevated broadband WHITE
      noise + DC-DC ripple + load-step sigmoids + small SIGNED drift) labelled
      NO_ATTACK, share 0.15 INSIDE the NO_ATTACK class budget
      (``data.BENIGN_FAMILIES_V5``). It plants the missing
      "flat-broadband energy = benign" negative behind the v4 VRIPPLE
      false-alarm blind spot; the WHITE-vs-comb/coloured discipline keeps it
      separated from the UNKNOWN spread-spectrum family by the flatness/
      slope/comb features (unchanged extractor).

Emits NEW artifacts alongside frozen v1/v2/v3/v4 evidence (never overwritten):

    models/trained/zerotrust_ai_v5.h5 / .tflite
    models/trained/model_metadata_v5.json / training_report_v5.json
    models/trained/confusion_matrix_v5.png / training_curves_v5.png

Training data is 100% SYNTHETIC. Train seed 20260711.

Usage:
    python models/train_model_v5.py [--epochs N] [--adv-epochs N] [--stage all|clean|adv|calib]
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

# GUARD (V5_SPECIFICITY_PLAN.md §3.2): the training path must never import an
# eval-only generator. Import direction is eval -> training utils only.
assert not any(m.startswith("models.robustness") for m in sys.modules), \
    "training driver must not (transitively) import models.robustness eval generators"

OUT_DIR = Path("models/trained")
H5_PATH = OUT_DIR / "zerotrust_ai_v5.h5"
STAGE1_CKPT = OUT_DIR / "_v5_stage1.keras"
TRAIN_SEED = 20260711
N_CLASSES = D.N_CLASSES_V3           # 9
FEATURE_VERSION = 2                  # 88-dim energy/colour-preserving features
FEATURE_DIM = D.FEATURE_DIM_V2       # 88

# ALL v4 constants byte-identical (train_model_v4.py carries the 25-iteration
# tuning history; §3.4: do NOT move oversample on iteration 1 — the
# NO_ATTACK/TIMING/UNKNOWN boundary is bistable and changing family
# composition AND oversample simultaneously would be un-diagnosable).
OVERSAMPLE = {D.CACHE: 3.0, D.TIMING: 6.75, D.NO_ATTACK: 4.0, D.UNKNOWN: 0.20}
FAINT_AMP_V4 = (0.06, 0.09)
SPREAD_FRAC_V4 = 0.7
# V6 (AMCPA_HARDENING_PLAN.md §4): share of the UNKNOWN pool drawn from the
# AM-CPA family. Only applied when --amcpa-frac is passed; the 0.0 default
# keeps every flag-less invocation byte-identical to v5.
AMCPA_FRAC_V6 = 0.15
UNKNOWN_POOL_FRAC = 0.6
FAINT_NOISE_MAX = 0.10
CLEAN_POOL_FRAC = 0.30
KNOWN_COLOR_PROB = 0.20
BENIGN_LOWPASS_PROB = 0.25

# The single v5 recipe delta: benign family list including ben_supply.
BENIGN_FAMILIES = D.BENIGN_FAMILIES_V5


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
    ax.set_title("v5 single-trace (tiled) confusion — clean synthetic (normalised)")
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
                      families: bool | None = None, amcpa_frac: float = 0.0):
    """8-class feature pool (incl. ben_supply) + the UNKNOWN pool, shuffled.

    Identical to the v4 builder except ``benign_families=BENIGN_FAMILIES_V5``.
    All features are emitted at ``feature_version=2`` (88-dim).

    ``amcpa_frac`` (V6) carves that share of BOTH UNKNOWN pools (augmented and
    clean/native) for the AM-CPA family; 0.0 reproduces v5 exactly."""
    X8, y8, stats = D.build_feature_pool(per_class, seed, augment=augment,
                                         families=families,
                                         feature_version=FEATURE_VERSION,
                                         color_prob=KNOWN_COLOR_PROB if augment else 0.0,
                                         benign_lowpass_prob=BENIGN_LOWPASS_PROB if augment else 0.0,
                                         benign_families=BENIGN_FAMILIES)
    Xu, yu = D.build_unknown_pool(int(round(per_class * UNKNOWN_POOL_FRAC)),
                                  seed + 90, augment=augment,
                                  feature_version=FEATURE_VERSION,
                                  spread_frac=SPREAD_FRAC_V4,
                                  faint_noise_max=FAINT_NOISE_MAX,
                                  faint_amp=FAINT_AMP_V4,
                                  amcpa_frac=amcpa_frac)
    parts_X, parts_y = [X8, Xu], [y8, yu]
    if augment and CLEAN_POOL_FRAC > 0:
        # clean native-scale coverage (see train_model_v4.pool_with_unknown);
        # the clean pool also carries ben_supply so the clean-regime
        # "loud-but-flat benign" boundary is supervised, not defaulted
        n_clean = int(round(per_class * CLEAN_POOL_FRAC))
        Xc8, yc8, _ = D.build_feature_pool(n_clean, seed + 70, augment=False,
                                           families=True,
                                           feature_version=FEATURE_VERSION,
                                           benign_families=BENIGN_FAMILIES)
        Xcu, ycu = D.build_unknown_pool(
            int(round(n_clean * UNKNOWN_POOL_FRAC)), seed + 71, augment=False,
            feature_version=FEATURE_VERSION, spread_frac=1.0,
            amcpa_frac=amcpa_frac)
        parts_X += [Xc8, Xcu]; parts_y += [yc8, ycu]
        stats["clean_pool_frac"] = CLEAN_POOL_FRAC
    X = np.concatenate(parts_X).astype(np.float32)
    y = np.concatenate(parts_y)
    perm = np.random.default_rng(seed + 91).permutation(len(y))
    stats["unknown_pool"] = {"count": int(len(yu)),
                             "faint_tone_amp": list(FAINT_AMP_V4),
                             "spread_frac": SPREAD_FRAC_V4,
                             "faint_noise_max": FAINT_NOISE_MAX,
                             "amcpa_frac": amcpa_frac,
                             "frac_of_per_class": UNKNOWN_POOL_FRAC}
    stats["feature_version"] = FEATURE_VERSION
    stats["benign_lowpass"] = {"prob": BENIGN_LOWPASS_PROB,
                               "m_range": list(D.BENIGN_LOWPASS_RANGE),
                               "sampling": "log-uniform",
                               "timing_m_range": list(D.TIMING_LOWPASS_RANGE),
                               "timing_prob": 0.5 * BENIGN_LOWPASS_PROB}
    stats["benign_families_v5"] = {n: f for n, _, f in BENIGN_FAMILIES}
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
    ap.add_argument("--adv-ckpt-prefix", default="_v5_adv_ep")
    ap.add_argument("--amcpa-frac", type=float, nargs="?", default=0.0,
                    const=AMCPA_FRAC_V6,
                    help="V6 (AMCPA_HARDENING_PLAN.md): share of the UNKNOWN "
                         f"pool drawn from fam_amcpa (bare flag = "
                         f"{AMCPA_FRAC_V6}). 0.0 (default) reproduces the v5 "
                         "pools exactly.")
    ap.add_argument("--adv-flat-samples", type=int, default=20000)
    ap.add_argument("--batch-size", type=int, default=256)
    ap.add_argument("--seed", type=int, default=TRAIN_SEED)
    ap.add_argument("--stage", choices=["all", "clean", "adv", "calib", "aux"],
                    default="all",
                    help="'adv' resumes from the stage-1 checkpoint; 'calib' "
                         "loads --ckpt and only calibrates + saves artifacts; "
                         "'aux' (iter-14, V5_FORWARD_PLAN §4.2) trains the "
                         "frozen-trunk clock-phase aux head on --ckpt (default "
                         "the promoted h5), folds the open-set OR-term "
                         "in-graph, and finalizes")
    ap.add_argument("--aux-pos", type=int, default=12000,
                    help="aux stage: forced PM-mode fam_spread_spectrum positives")
    ap.add_argument("--aux-neg-per-class", type=int, default=3000,
                    help="aux stage: augmented negatives per labelled class")
    ap.add_argument("--aux-hidden", type=int, default=32)
    ap.add_argument("--aux-epochs", type=int, default=40)
    ap.add_argument("--aux-fp-quantile", type=float, default=0.999,
                    help="tau = this quantile of held-out NEGATIVE aux logits")
    ap.add_argument("--aux-sharpness", type=float, default=50.0,
                    help="k in a = sigmoid(k*(z_aux - tau)) folded in-graph")
    ap.add_argument("--ckpt", default=None,
                    help="checkpoint to finalize when --stage calib")
    ap.add_argument("--temperature", type=float, default=None,
                    help="fold this T directly instead of searching")
    ap.add_argument("--freeze-cnn", action="store_true",
                    help="freeze Conv1D/BatchNorm feature stack during adv "
                         "fine-tune (only input-norm + LSTM + head learn); "
                         "adds the PJDL sideband prior at the temporal layer "
                         "without perturbing benign clock-band spectral filters")
    ap.add_argument("--cnn-lr-scale", type=float, default=None,
                    help="DIFFERENTIAL LR (iter-13): train the Conv1D/BatchNorm "
                         "spectral stack at adv-lr*SCALE while head trains at "
                         "adv-lr, via two optimizers. Interpolates freeze "
                         "(scale=0) and uniform-LR (scale=1). Mutually exclusive "
                         "with --freeze-cnn.")
    args = ap.parse_args()
    if args.freeze_cnn and args.cnn_lr_scale is not None:
        ap.error("--freeze-cnn and --cnn-lr-scale are mutually exclusive "
                 "(a frozen CNN exposes no trainable vars to scale)")

    tf = _import_tf()
    rng = np.random.default_rng(args.seed)
    np.random.seed(args.seed); tf.random.set_seed(args.seed)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    # ---------------- data ---------------- #
    print("[1/6] building feature pools (9-class, 88-dim, +ben_supply) ...",
          flush=True)
    Xc, yc, _ = pool_with_unknown(600, args.seed + 2, augment=False,
                                  amcpa_frac=args.amcpa_frac)
    trainer = V2Trainer(model_dir=str(OUT_DIR), n_classes=N_CLASSES,
                        feature_dim=FEATURE_DIM)
    pool_stats = {}

    if args.stage in ("calib", "aux"):
        src = args.ckpt or str(H5_PATH)
        print(f"[2-4/6] skipped: {args.stage} run on checkpoint {src}", flush=True)
        trainer.model = tf.keras.models.load_model(src)
        trainer.history["resume_note"] = f"{args.stage} from {src}"
        pool_stats = {"note": f"{args.stage}-only run; see the training run "
                              f"that produced {src}"}
    else:
        Xp, yp, pool_stats = pool_with_unknown(args.pool_per_class, args.seed,
                                               amcpa_frac=args.amcpa_frac)
        Xv, yv, _ = pool_with_unknown(args.val_pool_per_class, args.seed + 1,
                                      amcpa_frac=args.amcpa_frac)
        print(f"      pools: train={len(yp)} val={len(yv)} clean={len(yc)} "
              f"dim={Xp.shape[1]} ({time.time() - t0:.0f}s)", flush=True)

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

    if getattr(args, "freeze_cnn", False) and args.stage in ("all", "adv"):
        frozen = []
        for lyr in trainer.model.layers:
            if lyr.__class__.__name__ in ("Conv1D", "BatchNormalization"):
                lyr.trainable = False
                frozen.append(lyr.name)
        print(f"[3/6] froze CNN feature stack ({len(frozen)} layers): "
              f"{frozen}", flush=True)

    if args.stage == "clean":
        trainer.save(str(H5_PATH))
        print("stage-1 only: saved; stopping before adversarial fine-tune.")
        return

    # ---------------- stage aux: frozen-trunk clock-phase head ---------------- #
    if args.stage == "aux":
        return run_aux(args, trainer, Xc, yc, rng, pool_stats, t0)

    # ---------------- stage 2: adversarial fine-tune ---------------- #
    if args.stage == "calib":
        return finalize(args, trainer, Xc, yc, rng, pool_stats, t0)
    print("[4/6] stage-2 PGD adversarial fine-tune ...", flush=True)
    from models.robustness.art_wrapper import feature_clip_values
    n_adv_pc = max(500, int(args.adv_flat_samples * 0.6) // N_CLASSES)
    Xa0, ya0, _ = pool_with_unknown(n_adv_pc, args.seed + 3, augment=False,
                                    families=True,
                                    amcpa_frac=args.amcpa_frac)
    ai = rng.permutation(len(yp))[:int(args.adv_flat_samples * 0.4)]
    Xa = np.concatenate([Xa0, Xp[ai]]).astype(np.float32)
    ya = np.concatenate([ya0, yp[ai]])
    sh = rng.permutation(len(ya))
    Xa, ya = Xa[sh], ya[sh]
    vi = rng.permutation(len(yc))[:3000]
    Xva_flat = np.repeat(Xc[vi][:, None, :], D.SEQ_LEN, axis=1)
    trainer.fit_adversarial(Xa, ya, Xtr, ytr,
                            Xva_flat, yc[vi],
                            epochs=args.adv_epochs, lr=args.adv_lr,
                            ckpt_prefix=args.adv_ckpt_prefix,
                            label_smoothing=args.adv_label_smoothing,
                            clip=feature_clip_values(Xa),
                            cnn_lr_scale=args.cnn_lr_scale)
    return finalize(args, trainer, Xc, yc, rng, pool_stats, t0)


def run_aux(args, trainer, Xc, yc, rng, pool_stats, t0):
    """Iter-14 (V5_FORWARD_PLAN §4.2): frozen-trunk aux clock-phase head.

    The loaded checkpoint (default: the promoted, T-folded ``zerotrust_ai_v5.h5``)
    is NEVER weight-updated — only the small aux MLP trains, on last-LSTM
    embeddings of the tiled deployed path. Positives = forced PM-mode
    ``fam_spread_spectrum`` (training family; the clock-locked eval PJDL stays
    held out). Negatives = benign (incl. ben_supply) + ALL 8 labelled attack
    classes (strict scoring: aux must not fire on labelled samples), augmented
    AND clean/native-scale. The OR-term is folded in-graph (builtin layers), so
    every deployed-path wrapper runs unchanged.
    """
    print("[4/6] aux stage: building PM positives + labelled negatives ...",
          flush=True)
    rga = np.random.default_rng(args.seed + 5)
    pos, done = [], 0
    while done < args.aux_pos:
        b = min(250, args.aux_pos - done)
        raw = D.fam_spread_spectrum(b, D.TRACE_LEN, rga, pm_prob=1.0)
        # same aug path as the UNKNOWN spread pool (full band + pink camouflage)
        raw = D.randomize_raw(raw, rga, D.PROFILES_FULLBAND,
                              preserve_band=True,
                              color_prob=D.SPREAD_COLOR_PROB)
        pos.append(D.batch_power_features(raw, FEATURE_VERSION))
        done += b
    Xpos = np.concatenate(pos).astype(np.float32)
    Xn1, _, _ = D.build_feature_pool(args.aux_neg_per_class, args.seed + 6,
                                     augment=True, families=True,
                                     feature_version=FEATURE_VERSION,
                                     color_prob=KNOWN_COLOR_PROB,
                                     benign_lowpass_prob=BENIGN_LOWPASS_PROB,
                                     benign_families=BENIGN_FAMILIES)
    Xn2, _, _ = D.build_feature_pool(max(200, args.aux_neg_per_class // 3),
                                     args.seed + 7, augment=False,
                                     families=True,
                                     feature_version=FEATURE_VERSION,
                                     benign_families=BENIGN_FAMILIES)
    Xneg = np.concatenate([Xn1, Xn2]).astype(np.float32)
    print(f"      aux pools: pos={len(Xpos)} neg={len(Xneg)}", flush=True)

    print("[4/6] training aux head (trunk frozen) ...", flush=True)
    trainer.fit_aux_head(Xpos, Xneg, hidden=args.aux_hidden,
                         epochs=args.aux_epochs,
                         fp_quantile=args.aux_fp_quantile,
                         seed=args.seed + 8)
    trainer.graft_aux(sharpness=args.aux_sharpness)
    if args.temperature is None:
        # base h5 already carries the folded T=0.25 — folding again would
        # double-sharpen; T=1.0 makes the calib fold a no-op
        args.temperature = 1.0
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
    plot_confusion(cm, str(OUT_DIR / "confusion_matrix_v5.png"))
    plot_curves(trainer.history, str(OUT_DIR / "training_curves_v5.png"))
    m8 = yc < 8
    report = {
        "model_name": "zerotrust_ai_v5",
        "single_trace_clean_accuracy_8class": round(float(
            accuracy_score(yc[m8], pc[m8])), 4),
        "single_trace_clean_macro_f1_8class": round(float(
            f1_score(yc[m8], pc[m8], labels=list(range(8)), average="macro")), 4),
        "single_trace_clean_accuracy_9class": round(float(
            accuracy_score(yc, pc)), 4),
        "confusion_matrix": cm.tolist(),
        "class_names": CLASS_NAMES_V3,
        "temperature": T,
        "feature_version": FEATURE_VERSION,
        "feature_dim": FEATURE_DIM,
        "history": trainer.history,
        "pool_stats": pool_stats,
        "elapsed_s": round(time.time() - t0, 1),
        "honesty": [
            "Training data is 100% SYNTHETIC: the full v4 recipe plus the v5 "
            "ben_supply benign supply-fluctuation family (elevated broadband "
            "WHITE noise + DC-DC ripple + load-step sigmoids + small SIGNED "
            "drift, labelled NO_ATTACK, share 0.15 inside the NO_ATTACK "
            "budget). No real (ASCAD) trace was trained on.",
            "The learned boundary is STRUCTURE, not ENERGY: flat-spectrum "
            "(white) broadband energy at high sigma is taught as NO_ATTACK, "
            "while comb-structured / coloured broadband (fam_spread_spectrum, "
            "SSEM-PN-like) stays UNKNOWN. The 88-dim feature extractor is "
            "byte-identical to v4.",
            "ben_supply ranges are DELIBERATELY DISJOINT on every axis from "
            "the eval-only models/robustness/vripple_specificity.gen_vripple "
            "(ripple count 1|3 vs fixed 2; period U(430,900)|U(950,1800) vs "
            "U(120,400) — iter-2: both ripple bands kept SLOW, far from the "
            "device-clock period 64, after the iter-1 fast band U(60,110) "
            "was found to bury the clock-locked PJDL attack; amp "
            "U(0.03,0.09)|U(0.16,0.28) vs U(0.05,0.15); load "
            "steps {2,3,5,6} vs 4; widths U(n/20,n/13)|U(n/3.5,n/3) vs "
            "U(n/12,n/4); levels +-0.22 vs +-0.30; drift signed "
            "linear+quadratic |cap| 0.20 vs linear +-0.30; noise sigma "
            "U(0.06,0.10)|U(0.14,0.80) with a guard band around the eval's "
            "fixed 0.12; per-term independent draws vs a single global "
            "severity scalar; train seed 20260711 vs eval seed 20260714). "
            "The eval generator is NEVER imported by the training pipeline — "
            "the G10 gate measures generalisation, not memorisation.",
            "ben_supply's drift term is small (|cap| ~0.20) and BIDIRECTIONAL, "
            "strictly below the monotonic-positive fam_drift (0.6-1.8) and "
            "thermal_trojan_ramp (0.6-1.0) regimes, so the G5 thermal-ramp "
            "zero-day stays flagged (checked per-attack every iteration).",
            "The UNKNOWN class is an OPEN-SET buffer: an UNKNOWN prediction on "
            "a labelled 8-class sample counts as an ERROR in the gate metrics "
            "(strict scoring).",
            "v5 is GATE-ONLY: the live pipeline stays on v1 until v5 passes "
            "EVERY gate in verify_v5_gates.py (all v4 gates at >= v4 values + "
            "G10). v1/v2/v3/v4 artifacts are untouched.",
        ],
    }
    (OUT_DIR / "training_report_v5.json").write_text(json.dumps(report, indent=2))

    metadata = {
        "model_name": "zerotrust_ai_v5",
        "version": "v5",
        "architecture": "CNN-LSTM hybrid + in-graph per-step LayerNormalization "
                        "input normaliser + 9th open-set UNKNOWN head "
                        "(broadband + faint-timing)",
        "input_shape": [D.SEQ_LEN, FEATURE_DIM],
        "num_classes": N_CLASSES,
        "class_names": CLASS_NAMES_V3,
        "feature_layout": "88-dim power features (64 FFT + 8 DWT + 8 stats + "
                          "8 spectral energy/colour descriptors)",
        "feature_version": FEATURE_VERSION,
        "training_config": {
            "optimizer": "Adam(lr=1e-3, weight_decay=1e-5)",
            "loss": "categorical_crossentropy(label_smoothing=0.05)",
            "batch_size": args.batch_size,
            "stage1_epochs_run": len(trainer.history.get("stage1", {})
                                     .get("loss", [])),
            "stage2_adv_epochs": getattr(args, "adv_epochs", None),
            "adversarial_training": "PGD Linf eps in {0.1,0.15,0.15,0.2,0.25}, "
                                    "10 steps, adv_fraction 0.9, tiled feat-88 "
                                    "wrapper, class-balanced over 9 classes",
            "augmentation": "v4 recipe (domain randomization + anomaly families "
                            "+ mixed-bag + UNKNOWN faint-tone/spread families + "
                            "1/f pink camouflage) + v5 ben_supply benign "
                            "supply-fluctuation family (WHITE broadband, share "
                            "0.15 of NO_ATTACK)",
            "oversample": {CLASS_NAMES_V3[k]: v for k, v in OVERSAMPLE.items()},
            "calibration": f"temperature T={T:.3f} folded into final Dense",
            "train_seed": args.seed,
            "lstm_unroll": True,
        },
        "files": {"keras": H5_PATH.name, "tflite": Path(tflite_path).name},
        "baseline_models": "zerotrust_ai_v1/v2/v3/v4 (frozen; see model_metadata*.json)",
    }
    (OUT_DIR / "model_metadata_v5.json").write_text(json.dumps(metadata, indent=2))

    print(f"\n=== v5 TRAINING COMPLETE ({report['elapsed_s']}s) ===")
    print(json.dumps({k: report[k] for k in
                      ("single_trace_clean_accuracy_8class",
                       "single_trace_clean_macro_f1_8class",
                       "temperature")}, indent=2))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""V4 acceptance harness — the SSEM-PN spread-spectrum blind-spot test.

Re-materialised (repo-tracked, ``--model``-parameterised) from the 2026-07-09
scratchpad ``custom_attack_eval.py`` + ``custom_attack_sweep.py`` that first
found the blind spot. Two stages, both routed through the DEPLOYED Predictor /
InferenceEngine exactly as the gateway runs:

  Stage 3   single-trace open-set detection on a burst of SSEM-PN traces
            (baseline contrast: any older model passed with --baseline).
  Stage 3b  stealth sweep (comb amplitude) + deployed sliding-window CAMPAIGN
            detector — a side-channel attack is a burst of many traces.

``gen_ssem_pn`` here is the EVAL-ONLY held-out zero-day. Its parameters are
DELIBERATELY DIFFERENT from the ``data.fam_spread_spectrum`` TRAINING family
(fixed K=9, periods 9..21, comb_amp 0.14, OOK-32, pink 0.18) so a pass measures
GENERALISATION to a held-out parameterisation, not memorisation. This generator
is NEVER imported by the training pipeline.

Feature extraction is model-driven: an 88-dim (v4, feature_version=2) model gets
the energy/colour-preserving features; an 80-dim (v1/v2/v3) model gets the
legacy vector — so the same harness scores every model version fairly.

EVALUATE-ONLY: touches no trained artifact. All traces are SIMULATED.

Usage:
    python models/robustness/spread_spectrum_eval.py --model models/trained/zerotrust_ai_v4.h5
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, r"C:\ztf")
sys.path.insert(0, os.path.abspath("."))

import numpy as np

from core.ai_defense.inference_engine import ATTACK_CLASSES
from models.training_data.generate_dataset import _base, batch_power_features
from models.robustness.evaluate_ood import Predictor, class_names_for

SEED = 20260711            # != train seed 20260711? train uses same but the
                           # eval attack params are held-out, so overlap is fine;
                           # attack draws use SEED+offsets distinct from training.
TRACE_LEN = 2000
LINES: list[str] = []
REPORT: dict = {}


def log(s=""):
    print(s, flush=True)
    LINES.append(s)


def feature_version_for(model_path: str) -> int:
    """88-dim (v4) -> feature_version 2; 80-dim (v1/v2/v3) -> 1."""
    import tensorflow as tf
    if model_path.endswith(".tflite"):
        it = tf.lite.Interpreter(model_path); it.allocate_tensors()
        dim = int(it.get_input_details()[0]["shape"][-1])
    else:
        dim = int(tf.keras.models.load_model(model_path).input_shape[-1])
    return 2 if dim >= 88 else 1


# --------------------------------------------------------------------------- #
# EVAL-ONLY zero-day  --  SSEM-PN (held-out parameterisation)
# --------------------------------------------------------------------------- #
def _pink_noise(B, n, rng):
    white = rng.normal(0.0, 1.0, (B, n))
    f = np.fft.rfftfreq(n); f[0] = f[1]
    spec = np.fft.rfft(white, axis=1) / np.sqrt(f)[None, :]
    pink = np.fft.irfft(spec, n=n, axis=1)
    pink /= (pink.std(axis=1, keepdims=True) + 1e-9)
    return pink


def gen_ssem_pn(B, n, rng, comb_amp=0.14):
    """Spread-Spectrum EM probe w/ Pink-Noise camouflage + OOK exfil (held-out).

    Fixed morphology (K=9 tones, periods 9..21, OOK-32, pink 0.18) — distinct
    from the randomised training family in data.fam_spread_spectrum."""
    sig = _base(B, n, rng, 1.6, 0.35).astype(np.float64)
    t = np.arange(n)
    periods = np.linspace(9.0, 21.0, 9)
    comb = np.zeros((B, n))
    for p in periods:
        ph = rng.uniform(0, 2 * np.pi, (B, 1))
        comb += np.sin(2 * np.pi * t[None, :] / p + ph)
    comb /= len(periods)
    n_sym = 32
    seglen = n // n_sym
    bits = rng.integers(0, 2, (B, n_sym)).astype(np.float64)
    env = np.repeat(bits, seglen, axis=1)
    if env.shape[1] < n:
        env = np.pad(env, ((0, 0), (0, n - env.shape[1])), mode="edge")
    k = 15
    kern = np.ones(k) / k
    env = np.apply_along_axis(lambda r: np.convolve(r, kern, mode="same"), 1, env)
    amp = comb_amp * rng.uniform(0.85, 1.15, (B, 1))
    sig += amp * env * comb
    sig += 0.18 * _pink_noise(B, n, rng)
    return sig.astype(np.float32)


# --------------------------------------------------------------------------- #
def _open_set(pred, feats, tag):
    dist = pred.distribution(feats)
    y = dist["class_ids"]; conf = dist["confidences"]
    names = class_names_for(dist["probs"].shape[1])
    counts = {names[c]: int((y == c).sum()) for c in range(len(names)) if (y == c).any()}
    recall = float((y >= 1).mean())
    dom = names[int(np.bincount(y, minlength=len(names)).argmax())]
    return {"tag": tag, "n": int(len(y)),
            "open_set_recall": round(recall, 4),
            "missed_as_NO_ATTACK": round(float((y == 0).mean()), 4),
            "dominant_prediction": dom,
            "collapse_counts": counts,
            "mean_confidence": round(float(conf.mean()), 4)}


def stage_singletrace(model, fv, baseline):
    log("=" * 74)
    log("STAGE 3 -- HELD-OUT SSEM-PN single-trace open-set detection")
    log("=" * 74)
    log(f"model            : {model}  (feature_version={fv})")
    N = 400
    rng = np.random.default_rng(SEED + 7)
    raw = gen_ssem_pn(N, TRACE_LEN, rng)
    feats = batch_power_features(raw, fv)

    r = _open_set(Predictor(model), feats, os.path.basename(model))
    log(f"    open-set detection P(flagged as attack): {r['open_set_recall']:.4f}  "
        f"({int(round(r['open_set_recall']*r['n']))}/{r['n']})")
    log(f"    missed as NO_ATTACK (blind)            : {r['missed_as_NO_ATTACK']:.4f}")
    log(f"    dominant prediction                    : {r['dominant_prediction']}")
    log(f"    predicted-class breakdown              : {r['collapse_counts']}")
    REPORT["stage3_singletrace"] = {"model": r}

    if baseline:
        fvb = feature_version_for(baseline)
        featsb = batch_power_features(raw, fvb)
        rb = _open_set(Predictor(baseline), featsb, os.path.basename(baseline))
        log(f"\n    [baseline {os.path.basename(baseline)}] open-set detection: "
            f"{rb['open_set_recall']:.4f}  (missed {rb['missed_as_NO_ATTACK']:.4f})")
        REPORT["stage3_singletrace"]["baseline"] = rb


def stage_sweep(model, fv):
    log("")
    log("=" * 74)
    log("STAGE 3b -- SSEM-PN stealth sweep + deployed sliding-window CAMPAIGN detector")
    log("=" * 74)
    log("comb_amp = coupling strength (lower = stealthier). EM (trained) tone ~0.40.")
    log("")
    log(f"{'comb_amp':>9} | {'frame-detect':>12} | {'dominant':>10} | "
        f"{'campaign?':>9} | {'win_alerts':>10}")
    log("-" * 74)
    pred = Predictor(model)
    rows = []
    for amp in [0.10, 0.14, 0.20, 0.30, 0.45, 0.60]:
        rng = np.random.default_rng(SEED + int(amp * 1000))
        raw = gen_ssem_pn(400, TRACE_LEN, rng, comb_amp=amp)
        feats = batch_power_features(raw, fv)
        dist = pred.distribution(feats)
        y = dist["class_ids"]
        names = class_names_for(dist["probs"].shape[1])
        frame_rate = float((y >= 1).mean())
        dom = names[int(np.bincount(y, minlength=len(names)).argmax())]
        sw = pred.sliding_window_alerts(feats, window=10, threshold=3, burst=120)
        log(f"{amp:>9.2f} | {frame_rate:>12.4f} | {dom:>10} | "
            f"{str(sw['campaign_detected']):>9} | {sw['window_alerts']:>10}")
        rows.append({"comb_amp": amp, "frame_detect_rate": round(frame_rate, 4),
                     "dominant": dom, "campaign_detected": sw["campaign_detected"],
                     "window_alerts": sw["window_alerts"],
                     "attack_frames": sw["attack_frames"]})
    REPORT["stage3b_sweep"] = rows
    # acceptance headline: campaign detection rate across the sweep
    camp = float(np.mean([r["campaign_detected"] for r in rows]))
    REPORT["campaign_detection_rate"] = round(camp, 4)
    log("")
    log(f"CAMPAIGN DETECTION RATE across sweep: {camp:.4f}  (gate >= 0.90)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="models/trained/zerotrust_ai_v4.h5")
    ap.add_argument("--baseline", default=None,
                    help="older model for contrast (e.g. v2) on the single-trace stage")
    ap.add_argument("--out-prefix", default="custom_attack_eval_v4")
    args = ap.parse_args()

    fv = feature_version_for(args.model)
    t0 = time.time()
    stage_singletrace(args.model, fv, args.baseline)
    stage_sweep(args.model, fv)
    log("")
    log("=" * 74)
    log(f"DONE in {time.time() - t0:.1f}s")
    log("=" * 74)

    REPORT["model"] = args.model
    REPORT["feature_version"] = fv
    REPORT["honesty"] = (
        "gen_ssem_pn is EVAL-ONLY (held-out params, never trained on); the "
        "training family data.fam_spread_spectrum uses different ranges. A pass "
        "measures generalisation to a held-out spread-spectrum parameterisation.")
    out_dir = Path("models/robustness/reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{args.out_prefix}.txt").write_text("\n".join(LINES) + "\n",
                                                    encoding="utf-8")
    (out_dir / f"{args.out_prefix}.json").write_text(
        json.dumps(REPORT, indent=2, default=str), encoding="utf-8")
    print(f"\nsaved: {out_dir / (args.out_prefix + '.txt')}")
    print(f"saved: {out_dir / (args.out_prefix + '.json')}")


if __name__ == "__main__":
    main()

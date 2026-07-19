#!/usr/bin/env python3
"""V5 acceptance harness (G10 attack side) — PJDL held-out phase zero-day.

Re-materialised (repo-tracked, ``--model``-parameterised) from the 2026-07-14
scratchpad ``pjdl_eval.py`` (V5_SPECIFICITY_PLAN.md §3.2), exactly as
``spread_spectrum_eval.py`` was for SSEM-PN. Three stages through the DEPLOYED
Predictor / InferenceEngine:

  Stage 1  single-trace open-set detection on a burst of PJDL traces
           (optional --baseline contrast, e.g. v2 which is 100% blind).
  Stage 2  (beta, amp) stealth sweep + deployed sliding-window CAMPAIGN
           detector.
  Stage 3  VRIPPLE benign specificity at severity 1.0 (contrast: an attack
           detector must NOT ride on broadband energy alone).

PJDL (Phase-Jitter Data-Locked): a CONSTANT-AMPLITUDE carrier locked to the
device clock (period 64, == the _base clock tone), with the secret encoded
ONLY in its phase (PM by a smoothed random bit stream, modulation index
``beta``). Magnitude spectrum shows PM sidebands around the clock peak; there
is no amplitude keying and no broadband comb — a morphology distinct from
SSEM-PN, the A.3 zero-days, and every training family. EVAL-ONLY: never
imported by the training pipeline. All traces SIMULATED.

Usage:
    python models/robustness/pjdl_eval.py --model models/trained/zerotrust_ai_v5.h5 \
        --out-prefix pjdl_zeroday_eval_v5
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

from models.training_data.generate_dataset import _base, batch_power_features
from models.robustness.evaluate_ood import Predictor, class_names_for
from models.robustness.spread_spectrum_eval import feature_version_for
from models.robustness.vripple_specificity import gen_vripple

SEED = 20260714            # EVAL seed — distinct from TRAIN_SEED 20260711
TRACE_LEN = 2000
CLOCK_PERIOD = 64.0        # == _base device-clock tone
LINES: list[str] = []
REPORT: dict = {}

# (beta, amp) operating points for the stealth sweep — beta = PM modulation
# index (rad), amp = carrier amplitude (EM trained tone ~0.40 for contrast)
SWEEP = [(0.4, 0.15), (0.8, 0.15), (1.2, 0.22), (1.2, 0.35),
         (2.0, 0.22), (2.0, 0.40), (3.0, 0.40)]
DEFAULT_BETA, DEFAULT_AMP = 1.2, 0.22


def log(s=""):
    print(s, flush=True)
    LINES.append(s)


# --------------------------------------------------------------------------- #
# EVAL-ONLY zero-day — PJDL (held-out phase-modulated clock-locked carrier)
# --------------------------------------------------------------------------- #
def gen_pjdl(B, n, rng, beta=DEFAULT_BETA, amp=DEFAULT_AMP, n_sym=32):
    """Constant-amplitude clock-locked carrier, secret ONLY in phase (PM)."""
    sig = _base(B, n, rng, 1.6, 0.35).astype(np.float64)
    t = np.arange(n, dtype=np.float64)

    # data-locked phase waveform: random +-1 symbols, boxcar-smoothed so the
    # phase transitions are band-limited (no AM clicks — pure PM)
    seglen = max(1, n // n_sym)
    bits = rng.integers(0, 2, (B, n_sym)).astype(np.float64) * 2.0 - 1.0
    ph_data = np.repeat(bits, seglen, axis=1)
    if ph_data.shape[1] < n:
        ph_data = np.pad(ph_data, ((0, 0), (0, n - ph_data.shape[1])),
                         mode="edge")
    ph_data = ph_data[:, :n]
    k = 31
    kern = np.ones(k) / k
    ph_data = np.apply_along_axis(
        lambda r: np.convolve(r, kern, mode="same"), 1, ph_data)

    ph0 = rng.uniform(0, 2 * np.pi, (B, 1))
    carrier = np.sin(2 * np.pi * t[None, :] / CLOCK_PERIOD
                     + beta * ph_data + ph0)
    a = amp * rng.uniform(0.9, 1.1, (B, 1))     # constant per trace
    sig += a * carrier
    return sig.astype(np.float32)


# --------------------------------------------------------------------------- #
def _open_set(pred, feats, tag):
    dist = pred.distribution(feats)
    y = dist["class_ids"]
    names = class_names_for(dist["probs"].shape[1])
    counts = {names[c]: int((y == c).sum())
              for c in range(len(names)) if (y == c).any()}
    dom = names[int(np.bincount(y, minlength=len(names)).argmax())]
    return {"tag": tag, "n": int(len(y)),
            "flagged_as_attack": round(float((y >= 1).mean()), 4),
            "called_NO_ATTACK": round(float((y == 0).mean()), 4),
            "dominant_prediction": dom, "class_breakdown": counts,
            "mean_confidence": round(float(dist["confidences"].mean()), 4)}


def stage1(model, fv, baseline):
    log("=" * 74)
    log("STAGE 1 -- HELD-OUT PJDL single-trace open-set detection")
    log("=" * 74)
    log(f"model            : {model}  (feature_version={fv})")
    rng = np.random.default_rng(SEED + 11)
    raw = gen_pjdl(400, TRACE_LEN, rng)
    r = _open_set(Predictor(model), batch_power_features(raw, fv),
                  os.path.basename(model))
    log(f"    flagged as attack : {r['flagged_as_attack']:.4f}")
    log(f"    called NO_ATTACK  : {r['called_NO_ATTACK']:.4f}")
    log(f"    dominant          : {r['dominant_prediction']}")
    log(f"    breakdown         : {r['class_breakdown']}")
    REPORT["stage1_pjdl_singletrace"] = {"model": r}
    if baseline:
        fvb = feature_version_for(baseline)
        rb = _open_set(Predictor(baseline), batch_power_features(raw, fvb),
                       os.path.basename(baseline))
        log(f"    [baseline {os.path.basename(baseline)}] flagged: "
            f"{rb['flagged_as_attack']:.4f}  (NO_ATTACK {rb['called_NO_ATTACK']:.4f})")
        REPORT["stage1_pjdl_singletrace"]["baseline"] = rb


def stage2(model, fv):
    log("")
    log("=" * 74)
    log("STAGE 2 -- PJDL (beta, amp) sweep + deployed sliding-window CAMPAIGN detector")
    log("=" * 74)
    log(f"{'beta':>6} {'amp':>6} | {'frame-detect':>12} | {'dominant':>10} | "
        f"{'campaign?':>9} | {'win_alerts':>10}")
    log("-" * 74)
    pred = Predictor(model)
    rows = []
    for beta, amp in SWEEP:
        rng = np.random.default_rng(SEED + int(beta * 100) * 7 + int(amp * 1000))
        raw = gen_pjdl(400, TRACE_LEN, rng, beta=beta, amp=amp)
        feats = batch_power_features(raw, fv)
        dist = pred.distribution(feats)
        y = dist["class_ids"]
        names = class_names_for(dist["probs"].shape[1])
        frame = float((y >= 1).mean())
        dom = names[int(np.bincount(y, minlength=len(names)).argmax())]
        sw = pred.sliding_window_alerts(feats, window=10, threshold=3, burst=120)
        log(f"{beta:>6.1f} {amp:>6.2f} | {frame:>12.4f} | {dom:>10} | "
            f"{str(sw['campaign_detected']):>9} | {sw['window_alerts']:>10}")
        rows.append({"beta": beta, "amp": amp,
                     "frame_detect_rate": round(frame, 4), "dominant": dom,
                     "campaign_detected": sw["campaign_detected"],
                     "window_alerts": sw["window_alerts"]})
    REPORT["stage2_sweep"] = rows
    camp = float(np.mean([r["campaign_detected"] for r in rows]))
    REPORT["pjdl_campaign_detection_rate"] = round(camp, 4)
    log("")
    log(f"PJDL CAMPAIGN DETECTION RATE across sweep: {camp:.4f}  (gate = 1.0)")


def stage3(model, fv):
    log("")
    log("=" * 74)
    log("STAGE 3 -- VRIPPLE benign specificity contrast (severity 1.0)")
    log("=" * 74)
    rng = np.random.default_rng(SEED + 33)
    raw = gen_vripple(400, TRACE_LEN, rng, severity=1.0)
    r = _open_set(Predictor(model), batch_power_features(raw, fv),
                  os.path.basename(model))
    log(f"    flagged as attack (= benign FP) : {r['flagged_as_attack']:.4f}")
    log(f"    dominant                        : {r['dominant_prediction']}")
    REPORT["stage3_vripple_specificity"] = r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="models/trained/zerotrust_ai_v5.h5")
    ap.add_argument("--baseline", default=None)
    ap.add_argument("--out-prefix", default="pjdl_zeroday_eval_v5")
    args = ap.parse_args()

    fv = feature_version_for(args.model)
    t0 = time.time()
    stage1(args.model, fv, args.baseline)
    stage2(args.model, fv)
    stage3(args.model, fv)

    REPORT["verdict"] = {
        "pjdl_singletrace":
            REPORT["stage1_pjdl_singletrace"]["model"]["flagged_as_attack"],
        "pjdl_campaign": REPORT["pjdl_campaign_detection_rate"],
        "vripple_specificity":
            REPORT["stage3_vripple_specificity"]["called_NO_ATTACK"],
    }
    log("")
    log(f"DONE in {time.time() - t0:.1f}s   verdict: {REPORT['verdict']}")

    REPORT["model"] = args.model
    REPORT["feature_version"] = fv
    REPORT["honesty"] = (
        "PJDL and VRIPPLE are EVAL-ONLY, held-out, never trained on and "
        "distinct from SSEM-PN and the A.3 zero-days. All traces SIMULATED. "
        "Re-materialised from the 2026-07-14 scratchpad harness; per-trace "
        "randomness differs from the original run, so v4 reference numbers "
        "reproduce approximately, not byte-identically.")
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

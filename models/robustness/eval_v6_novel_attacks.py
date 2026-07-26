#!/usr/bin/env python3
"""Evaluation of zerotrust_ai_v6 against a NEW battery of strictly unseen attack vectors.

Evaluates zerotrust_ai_v6 against 4 novel side-channel threat vectors distinct in
morphology, frequency distribution, and temporal structure from any trained signature
or prior OOD evaluation batteries:

  1. multi_tone_intermod      — Dual-carrier non-linear intermodulation distortion products
  2. stochastic_markov_glitch — Markov state-machine multi-level power steps
  3. fhss_power_burst         — Pseudo-random frequency-hopping sub-bursts
  4. subharmonic_resonance_sag— Sub-harmonic exponential resonance decay oscillation

Reports open-set recall, UNKNOWN 9th-head routing efficiency, sliding-window campaign
alert rate, and dominant class collapse. Writes results to:
  models/robustness/reports/robustness_v6_novel_battery.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.abspath("."))

import numpy as np

from models.robustness.evaluate_ood import Predictor
from models.training_data.generate_dataset import _base, batch_power_features

DEFAULT_MODEL_V6 = "models/trained/zerotrust_ai_v6.h5"
EVAL_SEED = 20260726
REPORT_PATH = Path("models/robustness/reports/robustness_v6_novel_battery.json")

ATTACK_CLASSES = [
    "NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT",
    "CACHE", "COMBINED", "UNKNOWN"
]


# --------------------------------------------------------------------------- #
# Novel Attack Waveform Generators
# --------------------------------------------------------------------------- #
def gen_multi_tone_intermod(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Multi-tone non-linear intermodulation distortion (IMD).
    Combines f1=1/9 and f2=1/14 plus intermodulation terms (f1-f2, f1+f2, 2f1-f2).
    Creates non-harmonic beat envelopes distinct from single-carrier EM or linear chirps.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n)
    f1, f2 = 1.0 / 9.0, 1.0 / 14.0
    f_imd1 = f1 - f2
    f_imd2 = 2 * f1 - f2

    amp1 = rng.uniform(0.2, 0.35, (B, 1))
    amp2 = rng.uniform(0.15, 0.30, (B, 1))
    amp_imd = rng.uniform(0.1, 0.25, (B, 1))

    ph1 = rng.uniform(0, 2 * np.pi, (B, 1))
    ph2 = rng.uniform(0, 2 * np.pi, (B, 1))

    carrier = amp1 * np.sin(2 * np.pi * f1 * t[None, :] + ph1) + \
              amp2 * np.sin(2 * np.pi * f2 * t[None, :] + ph2)
    imd = amp_imd * (np.cos(2 * np.pi * f_imd1 * t[None, :]) + np.sin(2 * np.pi * f_imd2 * t[None, :]))

    sig += (carrier + imd).astype(np.float32)
    return sig


def gen_stochastic_markov_glitch(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Markov state-machine multi-level power steps.
    Generates discrete step voltage shifts driven by a 4-state Markov transition chain.
    Simulates trojan state-machine switches or dynamic power domain shifts.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    n_states = 4
    levels = np.array([-0.6, -0.2, 0.3, 0.8], dtype=np.float32)
    step = max(1, n // 32)

    for b in range(B):
        state = 0
        for i in range(0, n, step):
            if rng.random() > 0.3:
                state = rng.choice(n_states)
            end = min(n, i + step)
            sig[b, i:end] += levels[state]
    return sig


def gen_fhss_power_burst(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Frequency-Hopping Spread-Spectrum (FHSS) power bursts.
    Hops carrier frequencies randomly across 8 sub-bands every 64 samples.
    Creates rapid localized spectral bursts distinct from continuous chirps or PJDL.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n)
    freqs = 1.0 / np.array([5.0, 8.0, 11.0, 15.0, 21.0, 27.0, 33.0, 42.0])
    step = 64

    for i in range(0, n, step):
        end = min(n, i + step)
        sub_t = t[i:end]
        chosen_freqs = rng.choice(freqs, size=B)
        amp = rng.uniform(0.3, 0.5, size=(B, 1))
        ph = rng.uniform(0, 2 * np.pi, size=(B, 1))
        wave = amp * np.sin(2 * np.pi * chosen_freqs[:, None] * sub_t[None, :] + ph)
        sig[:, i:end] += wave.astype(np.float32)
    return sig


def gen_subharmonic_resonance_sag(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Sub-harmonic power resonance sag with exponential ring-down.
    Simulates power delivery network (PDN) LC resonance ringing at sub-harmonic period (~256 samples).
    Differs from sharp FAULT spikes or smooth brown-out voltage sags.
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n)
    res_freq = 1.0 / 256.0
    decay_tau = 120.0
    envelope = np.exp(-t / decay_tau)
    ring = np.sin(2 * np.pi * res_freq * t) * envelope

    depth = rng.uniform(0.8, 1.3, (B, 1))
    sig -= (depth * ring[None, :]).astype(np.float32)
    return sig


NEW_NOVEL_GENERATORS = {
    "multi_tone_intermod": gen_multi_tone_intermod,
    "stochastic_markov_glitch": gen_stochastic_markov_glitch,
    "fhss_power_burst": gen_fhss_power_burst,
    "subharmonic_resonance_sag": gen_subharmonic_resonance_sag,
}


def evaluate_novel_battery(model_path: str = DEFAULT_MODEL_V6, seed: int = EVAL_SEED, per_attack: int = 300) -> dict:
    pred = Predictor(model_path)
    print(f"Loaded predictor for {model_path}, feature_version={pred.feature_version}")

    report = {
        "title": "Adversarial & OOD Robustness Evaluation — Novel Attack Battery",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": model_path,
        "eval_seed": seed,
        "n_traces_per_attack": per_attack,
        "per_attack": {},
    }

    recalls = []
    unknown_rates = []

    for i, (name, gen) in enumerate(NEW_NOVEL_GENERATORS.items()):
        rng = np.random.default_rng(seed + 500 + i)
        raw = gen(per_attack, 2000, rng)
        feats = batch_power_features(raw, feature_version=pred.feature_version)

        dist = pred.distribution(feats)
        y = dist["class_ids"]
        conf = dist["confidences"]

        names = ATTACK_CLASSES
        counts = {names[c]: int((y == c).sum()) for c in range(len(names))}
        detected = y >= 1
        unknown = y == 8
        conf_blind = (y == 0) & (conf >= 0.5)

        m = {
            "attack": name,
            "n": int(len(y)),
            "open_set_recall": round(float(detected.mean()), 4),
            "unknown_head_rate": round(float(unknown.mean()), 4),
            "missed_as_no_attack_rate": round(float(np.mean(y == 0)), 4),
            "confidently_no_attack_rate": round(float(conf_blind.mean()), 4),
            "collapse_to_class_counts": counts,
            "dominant_prediction": names[int(np.bincount(y, minlength=len(names)).argmax())],
            "mean_confidence": round(float(conf.mean()), 4),
            "bag_mode_pred": pred.bag_vote(feats, want_class=None),
            "sliding_window": pred.sliding_window_alerts(feats),
        }
        report["per_attack"][name] = m
        recalls.append(m["open_set_recall"])
        unknown_rates.append(m["unknown_head_rate"])
        print(f"  [{name}] Open-Set Recall: {m['open_set_recall']*100:.2f}% | UNKNOWN Routing: {m['unknown_head_rate']*100:.2f}% | Dominant Class: {m['dominant_prediction']}")

    report["mean_open_set_recall"] = round(float(np.mean(recalls)), 4)
    report["mean_unknown_head_rate"] = round(float(np.mean(unknown_rates)), 4)

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSaved novel attack evaluation report to {REPORT_PATH}")
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL_V6)
    ap.add_argument("--seed", type=int, default=EVAL_SEED)
    ap.add_argument("--per-attack", type=int, default=300)
    args = ap.parse_args()

    evaluate_novel_battery(model_path=args.model, seed=args.seed, per_attack=args.per_attack)

"""Phase A.2 & A.3 evaluation driver for zerotrust_ai_v6.h5.

Evaluates zerotrust_ai_v6 against:
  1. Real-trace OOD (ASCAD/ChipWhisperer raw and domain-matched cohorts)
  2. Canonical unseen/novel attacks (clock_freqscaling, thermal_trojan_ramp,
     template_repetition, voltage_glitch_novel)
  3. Extended novel attacks (phase_modulated_chirp, amplitude_modulated_glitch)

Operates with feature_version=2 (88-dim) and evaluates 9-class open-set routing
to measure open-set recall, UNKNOWN head classification, and remaining blindspots.
Writes models/robustness/reports/robustness_v6_ood.json and comparative plots.
"""
from __future__ import annotations

import argparse
import json
import platform
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import tensorflow as tf

from core.ai_defense.inference_engine import InferenceEngine
from models.robustness import real_trace_ood, unseen_attacks
from models.robustness.evaluate_ood import Predictor, _plots, _save_evidence
from models.robustness.fetch_real_traces import load_real_traces
from models.training_data.generate_dataset import _base, batch_power_features

DEFAULT_MODEL_V6 = "models/trained/zerotrust_ai_v6.h5"
EVAL_SEED = 20260702
REPORT_DIR = Path("models/robustness/reports")
OUT_PATH_V6 = REPORT_DIR / "robustness_v6_ood.json"

ATTACK_CLASSES = ["NO_ATTACK", "SPA", "DPA", "TIMING", "EM", "FAULT",
                  "CACHE", "COMBINED", "UNKNOWN"]


# --------------------------------------------------------------------------- #
# Extended novel attack generators (strictly held-out / eval-only)
# --------------------------------------------------------------------------- #
def gen_phase_modulated_chirp(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """Phase-modulated chirp: sinusoidal ripple with pseudo-random phase jumps.
    Different morphology from PJDL (no symbol encoding) and EM (non-constant phase).
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n)
    freq = 1.0 / 16.0
    phases = rng.choice([0.0, np.pi / 2, np.pi, 3 * np.pi / 2], size=(B, 8))
    phase_wave = np.repeat(phases, n // 8, axis=1)
    if phase_wave.shape[1] < n:
        pad = np.tile(phases[:, -1:], (1, n - phase_wave.shape[1]))
        phase_wave = np.hstack([phase_wave, pad])
    amp = rng.uniform(0.3, 0.5, (B, 1))
    sig += (amp * np.sin(2 * np.pi * freq * t[None, :] + phase_wave)).astype(np.float32)
    return sig


def gen_amplitude_modulated_glitch(B: int, n: int, rng: np.random.Generator) -> np.ndarray:
    """AM burst glitch: high-frequency burst under a Gaussian amplitude envelope.
    Different morphology from AM-CPA (which is low-depth LF modulation) and FAULT (spike pair).
    """
    sig = _base(B, n, rng, 1.6, 0.35)
    t = np.arange(n)
    fc = 1.0 / 6.0
    width = 150
    center = n // 2
    env = np.exp(-((t - center) ** 2) / (2 * (width / 4) ** 2))
    amp = rng.uniform(0.7, 1.2, (B, 1))
    burst = amp * env[None, :] * np.cos(2 * np.pi * fc * t[None, :])
    sig += burst.astype(np.float32)
    return sig


EXTENDED_NOVEL_GENERATORS = {
    "phase_modulated_chirp": gen_phase_modulated_chirp,
    "amplitude_modulated_glitch": gen_amplitude_modulated_glitch,
}


def _evaluate_novel_attack_battery(pred: Predictor, seed: int, per_attack: int = 300) -> dict:
    """Runs open-set evaluation across both canonical and extended novel attacks."""
    all_generators = {**unseen_attacks.NOVEL_GENERATORS, **EXTENDED_NOVEL_GENERATORS}
    result = {
        "per_attack": {},
        "note": "SIMULATED novel attacks; open-set behaviour & UNKNOWN 9th-head routing of v6 classifier.",
    }
    recalls = []
    unknown_rates = []

    for i, (name, gen) in enumerate(all_generators.items()):
        rng = np.random.default_rng(seed + 100 + i)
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
            "mean_no_attack_prob": round(float(dist["probs"][:, 0].mean()), 4),
            "mean_unknown_prob": round(float(dist["probs"][:, 8].mean()), 4) if dist["probs"].shape[1] > 8 else 0.0,
            "bag_mode_pred": pred.bag_vote(feats, want_class=None),
            "sliding_window": pred.sliding_window_alerts(feats),
        }
        result["per_attack"][name] = m
        recalls.append(m["open_set_recall"])
        unknown_rates.append(m["unknown_head_rate"])

    result["mean_open_set_recall"] = round(float(np.mean(recalls)), 4)
    result["mean_unknown_head_rate"] = round(float(np.mean(unknown_rates)), 4)
    result["worst_attack_open_set"] = min(
        result["per_attack"].items(), key=lambda kv: kv[1]["open_set_recall"]
    )[0]
    return result


def run_v6_eval(
    traces: str | None = None,
    seed: int = EVAL_SEED,
    max_traces: int = 2000,
    out_path: str = str(OUT_PATH_V6),
    model: str = DEFAULT_MODEL_V6,
) -> dict:
    np.random.seed(seed)
    tf.random.set_seed(seed)
    t0 = time.time()

    real_raw = load_real_traces(traces, max_traces=max_traces)
    pred = Predictor(model)
    print(f"Loaded predictor for {model}, feature_version={pred.feature_version}")

    out_dir = Path(out_path).parent
    out_dir.mkdir(parents=True, exist_ok=True)

    report = {
        "phase": "A.2/A.3 — V6 HARDENED EVAL",
        "phase_name": "Real-trace OOD + unseen-attack evaluation of zerotrust_ai_v6",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "goal": "MEASURE open-set recall, UNKNOWN head routing, and blindspots of v6 on untrained attacks.",
        "honesty": [
            "Novel attacks evaluated are STRICTLY EVAL-ONLY and were never included in v6 training.",
            "v6 contains a 9th UNKNOWN output head (aux gate) that routes out-of-distribution inputs.",
            "Real ASCAD traces evaluate cross-domain transfer in raw and domain-matched regimes.",
        ],
        "config": {
            "eval_seed": seed,
            "model": model,
            "trace_source": traces or "auto (data/real_traces cache)",
            "max_traces": max_traces,
        },
        "versions": {
            "tensorflow": tf.__version__,
            "numpy": np.__version__,
            "python": platform.python_version(),
        },
    }

    print("[1/2] Running A.2 real-trace OOD battery (RAW + DOMAIN-MATCHED)...", flush=True)
    report["real_trace_ood"] = real_trace_ood.battery(pred, real_raw, seed)

    print("[2/2] Running A.3 unseen/novel attack battery (canonical + extended)...", flush=True)
    report["unseen_attacks"] = _evaluate_novel_attack_battery(pred, seed)

    report["elapsed_s"] = round(time.time() - t0, 1)
    report["plots"] = _plots(report, out_dir, prefix="v6_")
    report["evidence_npz"] = _save_evidence(report, real_raw, out_dir, fname="ood_v6_evidence.npz")

    Path(out_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSaved v6 OOD report to {out_path} ({report['elapsed_s']}s)")
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--traces", default=None)
    ap.add_argument("--seed", type=int, default=EVAL_SEED)
    ap.add_argument("--max-traces", type=int, default=2000)
    ap.add_argument("--model", default=DEFAULT_MODEL_V6)
    ap.add_argument("--out", default=str(OUT_PATH_V6))
    args = ap.parse_args()

    run_v6_eval(
        traces=args.traces,
        seed=args.seed,
        max_traces=args.max_traces,
        out_path=args.out,
        model=args.model,
    )

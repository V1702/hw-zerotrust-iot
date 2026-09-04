#!/usr/bin/env python3
"""emi_unknown_source.py -- WHICH head emits the UNKNOWN? Correcting Gate 0.

Gate 0 attributed every UNKNOWN prediction to the AUX GATE. That is wrong, and
the error is structural: UNKNOWN is the model's own 9th OPEN-SET class, present
since v3 (inference_engine.py:190-193), and the v6 aux gate ORs *into that same
output*. A class name of UNKNOWN therefore cannot say which head produced it.

The tell that exposed it: after the G1 retrain the aux head scores fast-clock
benign at mean -2.2 -- BELOW clean benign (-2.0) and far below tau=2.08 -- while
those exact cohorts still route to UNKNOWN 99 % of the time. The aux gate is not
firing. The frozen BASE's open-set head is.

This script pins that directly: aux logit vs tau, side by side with the class the
engine returns. Read-only.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from core.ai_defense.inference_engine import InferenceEngine
from models.training_data.generate_dataset import batch_power_features, gen_normal
from gemini_claim_recheck import add_spi_emi
from emi_separability import aux_score

CAND = "models/trained/_v6_auxgate_emi.h5"
CKPT = "models/trained/_v6_auxhead_emi.npz"
OUT = REPO / "emi_unknown_source_results.json"
CELLS = [(12, 0.20, 6), (32, 0.35, 6), (7, 0.10, 6), (5, 0.10, 6), (12, 0.15, 6)]


def main():
    z = np.load(CKPT)
    tau = float(np.quantile(aux_score(z, z["tau_pool"].astype("float32")), 0.98))
    e = InferenceEngine(model_path=CAND, use_tflite=False, confidence_threshold=0.5)
    e.load_model()
    rng = np.random.default_rng(20260911); N, n = 200, 2000
    R = {"tau": round(tau, 4), "model": CAND, "cells": {},
         "note": "SYNTHETIC. aux_fires = aux logit > tau (the ONLY aux-driven route)."}
    print(f"tau = {tau:.4f}")
    print(f"{'cell':<20}{'UNKNOWN%':<11}{'aux>tau%':<11}{'aux mean':<11}verdict")
    for per, amp, w in CELLS:
        raw = add_spi_emi(gen_normal(N, n, rng), rng, amp=amp, period=per, width=w)
        X = batch_power_features(np.asarray(raw, dtype=np.float64),
                                 feature_version=2).astype("float32")
        s = aux_score(z, X)
        cls = [e.predict(X[i]).class_name for i in range(len(X))]
        unk = cls.count("UNKNOWN") / N
        fires = float((s > tau).mean())
        verdict = ("BASE open-set head" if unk > 0.5 and fires < 0.1
                   else "aux gate" if fires > 0.5 else "mixed/none")
        R["cells"][f"p{per}_a{amp}_w{w}"] = {
            "unknown_frac": round(unk, 4), "aux_fire_frac": round(fires, 4),
            "aux_logit_mean": round(float(s.mean()), 4),
            "aux_logit_q95": round(float(np.quantile(s, 0.95)), 4),
            "attributed_to": verdict,
            "class_counts": {c: cls.count(c) for c in sorted(set(cls))}}
        print(f"p{per}_a{amp}_w{w:<8}{unk:<11.3f}{fires:<11.3f}{s.mean():<11.3f}{verdict}")
    OUT.write_text(json.dumps(R, indent=2))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()

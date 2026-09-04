#!/usr/bin/env python3
"""emi_g2_screen.py -- G2 screen: EMI-hardened aux candidate vs the DEPLOYED v6.

Both sides are scored as .h5 through the same InferenceEngine, so the only
difference is the aux head. Comparing an h5 candidate against the deployed
.tflite would confound the aux retrain with quantisation.

Blockers checked here (the cheap ones); the full gauntlet follows only if this
screen passes:
  * EMI benign FP must FALL, and fall where Gate 0 said the aux gate owns it
  * clean benign FP must NOT rise
  * clean DPA / EM recall must NOT fall
  * the base-attributed cells are expected NOT to move -- that is the
    prediction Gate 0 makes, and if they DO move the attribution was wrong
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from core.ai_defense.inference_engine import InferenceEngine
from models.training_data.generate_dataset import (batch_power_features, gen_normal,
                                                   gen_dpa, gen_em)
from gemini_claim_recheck import add_spi_emi
from red_team_v6_audit2 import pin, cp, FEATV, WIN, THR

BASE = "models/trained/zerotrust_ai_v6.h5"
CAND = "models/trained/_v6_auxgate_emi.h5"
OUT = REPO / "emi_g2_screen_results.json"
ATTACK = {"SPA", "DPA", "EM", "TIMING", "CACHE", "FAULT", "COMBINED"}

# (period, amp, width, who Gate 0 says owns it)
CELLS = [(5, 0.35, 3, "base"), (7, 0.35, 3, "base"), (7, 0.60, 1, "base"),
         (9, 0.35, 3, "base"), (12, 0.60, 1, "base"), (32, 0.60, 3, "base"),
         (7, 0.10, 6, "aux"), (12, 0.20, 6, "aux"), (32, 0.35, 6, "aux"),
         (32, 0.20, 6, "aux"), (5, 0.10, 6, "aux"), (9, 0.10, 6, "aux"),
         (16, 0.15, 6, "aux"), (24, 0.20, 6, "aux"), (12, 0.15, 6, "aux")]


class Eng:
    def __init__(self, path):
        self.e = InferenceEngine(model_path=path, use_tflite=False,
                                 confidence_threshold=0.5)
        self.e.load_model()

    def run(self, traces):
        F = batch_power_features(np.asarray(traces, dtype=np.float64),
                                 feature_version=FEATV)
        self.e.enable_sliding_window(WIN, THR)
        cls, atk, alr = [], [], []
        for i in range(len(F)):
            p = self.e.predict(F[i])
            cls.append(p.class_name); atk.append(bool(p.is_attack))
            alr.append(bool(p.window_alert))
        N = len(F)
        unk = cls.count("UNKNOWN")
        nb = sum(1 for c in cls if c in ATTACK)
        return {"n": N, "per_trace": round(sum(atk) / N, 5),
                "consensus": round(sum(alr) / N, 5),
                "consensus_ci95": cp(sum(alr), N),
                "aux_frac": round(unk / N, 4), "base_frac": round(nb / N, 4),
                "class_counts": {c: cls.count(c) for c in sorted(set(cls))}}


def main():
    R = {"pin": pin(), "base_model": BASE, "candidate_model": CAND,
         "note": "SYNTHETIC. Both sides scored as .h5 through the same engine.",
         "controls": {}, "emi_cells": {}}
    b, c = Eng(BASE), Eng(CAND)
    rng = np.random.default_rng(20260909); N, n = 300, 2000

    print("\n== CONTROLS ==")
    for tag, gen, want in (("clean_benign", gen_normal, "FP must not rise"),
                           ("clean_dpa", gen_dpa, "recall must not fall"),
                           ("clean_em", gen_em, "recall must not fall")):
        tr = gen(N, n, rng)
        rb, rc = b.run(tr), c.run(tr)
        R["controls"][tag] = {"deployed": rb, "candidate": rc, "requirement": want}
        print(f"  {tag:<14} deployed cons={rb['consensus']:<9} candidate cons={rc['consensus']:<9} ({want})")

    print("\n== EMI CELLS  (deployed -> candidate) ==")
    print(f"  {'cell':<20}{'owner':<7}{'deployed':<11}{'candidate':<11}delta")
    for per, amp, w, owner in CELLS:
        tr = add_spi_emi(gen_normal(N, n, rng), rng, amp=amp, period=per, width=w)
        rb, rc = b.run(tr), c.run(tr)
        key = f"p{per}_a{amp}_w{w}"
        d = round(rc["consensus"] - rb["consensus"], 5)
        R["emi_cells"][key] = {"gate0_owner": owner, "deployed": rb,
                               "candidate": rc, "delta_consensus": d}
        print(f"  {key:<20}{owner:<7}{rb['consensus']:<11}{rc['consensus']:<11}{d:+}")

    OUT.write_text(json.dumps(R, indent=2))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()

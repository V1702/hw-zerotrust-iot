#!/usr/bin/env python3
"""emi_attribution.py -- Gate 0 ADDENDUM: which HEAD produces the EMI false alarm?

EMI_HARDENING_PLAN.md G1 proposes an AUX-HEAD-ONLY fine-tune on a frozen base.
That is only a coherent plan for the part of the false-alarm rate the AUX GATE
actually causes. v6 routes to UNKNOWN when the aux gate fires; a benign trace
classified FAULT or TIMING was called an attack by the FROZEN v5 BASE, and no
aux-head retrain can move it.

This project has attributed a limit to the wrong head before (§3.1 measured the
teacher on the students' axis; markov §3.2-2 measured at the wrong rung). So the
split is measured BEFORE any training is done, not inferred from it.

Read-only. No training.
"""
from __future__ import annotations
import json, re, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from models.training_data.generate_dataset import gen_normal
from gemini_claim_recheck import H, add_spi_emi
from red_team_v6_audit2 import pin

OUT = REPO / "emi_attribution_results.json"
CELLS = [(7, 0.20, 3), (7, 0.35, 3), (7, 0.60, 1), (7, 0.10, 6),
         (12, 0.20, 3), (12, 0.35, 3), (12, 0.60, 1), (12, 0.20, 6),
         (32, 0.35, 3), (32, 0.20, 6), (32, 0.35, 6), (32, 0.60, 3),
         (16, 0.35, 3), (24, 0.35, 3), (9, 0.35, 3), (5, 0.35, 3)]
ATTACK_CLASSES = {"SPA", "DPA", "EM", "TIMING", "CACHE", "FAULT", "COMBINED"}


def main():
    R = {"pin": pin(), "note": "SYNTHETIC benign cohorts only", "cells": {}}
    h = H(); rng = np.random.default_rng(20260906); N, n = 300, 2000
    print(f"{'cell':<20}{'benFP':<8}{'AUX(UNK)':<10}{'BASE(atk)':<10}{'top base class'}")
    for per, amp, w in CELLS:
        ben = add_spi_emi(gen_normal(N, n, rng), rng, amp=amp, period=per, width=w)
        r = h.run(f"p{per} a{amp} w{w}", ben, benign=True)
        cc = r["class_counts"]
        unk = cc.get("UNKNOWN", 0)
        base_atk = {k: v for k, v in cc.items() if k in ATTACK_CLASSES}
        nb = sum(base_atk.values())
        top = max(base_atk, key=base_atk.get) if base_atk else "-"
        key = f"p{per}_a{amp}_w{w}"
        R["cells"][key] = {
            "consensus_FP": r["consensus_10_3_rate"],
            "per_trace_FP": r["per_trace_attack_rate"],
            "n": N,
            "aux_unknown": unk, "aux_unknown_frac": round(unk / N, 4),
            "base_attack": nb, "base_attack_frac": round(nb / N, 4),
            "no_attack": cc.get("NO_ATTACK", 0),
            "class_counts": cc,
            "fixable_by_aux_retrain": round(unk / max(1, unk + nb), 4),
        }
        print(f"{key:<20}{r['consensus_10_3_rate']:<8}{unk/N:<10.3f}{nb/N:<10.3f}{top} ({nb})")
    OUT.write_text(json.dumps(R, indent=2))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()

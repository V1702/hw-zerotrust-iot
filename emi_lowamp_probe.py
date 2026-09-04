#!/usr/bin/env python3
"""emi_lowamp_probe.py -- is the REALISTIC-amplitude regime aux-fixable?

The Gate 0 envelope swept amp 0.10-0.60 against a carrier whose noise sigma is
0.35 (``_base(B, n, rng, 1.6, 0.35)``). So amp 0.60 is ~1.7 sigma of the noise
and ~38 % of the carrier level -- an enormous disturbance, and arguably not a
"benign" trace at all. Realistic board crosstalk is the LOW end.

The aux/base attribution differs across that range, and which head owns the
REALISTIC regime decides whether G1 is worth running at all. Measured, not
assumed.

Read-only. No training.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from models.training_data.generate_dataset import gen_normal
from gemini_claim_recheck import H, add_spi_emi
from red_team_v6_audit2 import pin

OUT = REPO / "emi_lowamp_results.json"
ATTACK = {"SPA", "DPA", "EM", "TIMING", "CACHE", "FAULT", "COMBINED"}


def main():
    R = {"pin": pin(), "note": "SYNTHETIC. carrier _base(1.6, 0.35): noise sigma 0.35",
         "cells": {}}
    h = H(); rng = np.random.default_rng(20260908); N, n = 300, 2000
    print(f"{'cell':<22}{'FP':<9}{'aux':<8}{'base':<8}{'sigma_ratio':<12}top")
    for amp in [0.05, 0.10, 0.15, 0.20]:
        for per in [5, 7, 9, 12, 16, 24, 32]:
            for w in [1, 3, 6]:
                ben = add_spi_emi(gen_normal(N, n, rng), rng, amp=amp,
                                  period=per, width=w)
                r = h.run(f"a{amp} p{per} w{w}", ben, benign=True)
                cc = r["class_counts"]
                unk = cc.get("UNKNOWN", 0)
                b = {k: v for k, v in cc.items() if k in ATTACK}
                nb = sum(b.values())
                key = f"a{amp}_p{per}_w{w}"
                R["cells"][key] = {
                    "consensus_FP": r["consensus_10_3_rate"],
                    "aux_frac": round(unk / N, 4), "base_frac": round(nb / N, 4),
                    "class_counts": cc, "amp": amp, "period": per, "width": w,
                    "duty": round(w / per, 4), "sigma_ratio": round(amp / 0.35, 3)}
                if r["consensus_10_3_rate"] > 0.05:
                    top = max(b, key=b.get) if b else "-"
                    print(f"{key:<22}{r['consensus_10_3_rate']:<9}{unk/N:<8.3f}"
                          f"{nb/N:<8.3f}{amp/0.35:<12.2f}{top}")
    OUT.write_text(json.dumps(R, indent=2))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()

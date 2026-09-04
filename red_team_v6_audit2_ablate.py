#!/usr/bin/env python3
"""red_team_v6_audit2_ablate.py -- decompose the M0 collapse.

M0 (benign carrier, independent implementation) produced a 98.2% false-attack
rate. carrier_ref() differs from the corpus _base() in THREE ways at once:
  (a) capture noise: Student-t(6) instead of Gaussian (same variance, heavy tails)
  (b) second line: clk/3 (=21.33) instead of the corpus's fixed period 17.0
  (c) DC: per-trace U(0.9,1.1)*1.6 instead of the fixed 1.6
This turns each knob on ALONE, from the corpus _base, so the collapse is
attributed rather than asserted.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from models.training_data.generate_dataset import gen_normal
from red_team_v6_audit2 import Harness, pin

N, n = 500, 2000
SWING, DC = 0.35, 1.6


def build(rng, noise="gauss", second="p17", dcjit=False, nu=6, tone_amp=0.04):
    t = np.arange(n)
    clock = 0.08 * SWING * np.sin(2 * np.pi * t / 64.0)
    per2 = 17.0 if second == "p17" else 64.0 / 3.0
    harm = tone_amp * SWING * np.sin(2 * np.pi * t / per2)
    dc = DC * (rng.uniform(0.9, 1.1, (N, 1)) if dcjit else np.ones((N, 1)))
    sig = dc + (clock + harm)[None, :]
    if noise == "gauss":
        e = rng.normal(0.0, 1.0, (N, n))
    else:
        e = rng.standard_t(nu, (N, n)) / np.sqrt(nu / (nu - 2.0))
    return (sig + SWING * 0.5 * e).astype(np.float32)


def main():
    R = {"pin": pin(), "rows": {}}
    H = Harness()
    rng = np.random.default_rng(4242)

    cases = {
        "A0 corpus gen_normal (reference)":        lambda: gen_normal(N, n, rng),
        "A1 corpus formula, own code (gauss/p17)": lambda: build(rng),
        "A2 + DC jitter only":                     lambda: build(rng, dcjit=True),
        "A3 + second line 21.33 only":             lambda: build(rng, second="clk3"),
        "A4 + Student-t(6) noise only":            lambda: build(rng, noise="t"),
        "A5 + Student-t(10) noise only":           lambda: build(rng, noise="t", nu=10),
        "A6 + Student-t(30) noise only":           lambda: build(rng, noise="t", nu=30),
        "A7 all three (== carrier_ref)":           lambda: build(rng, noise="t", second="clk3", dcjit=True),
    }
    for name, f in cases.items():
        d = H.run(name, f(), benign=True)
        R["rows"][name] = d
        print(f"  {name:<44} trace={d['per_trace_attack_rate']:<8} "
              f"cons={d['consensus_10_3_rate']:<8} {d['class_counts']}")

    # kurtosis of each cohort, to tie the effect to a measurable statistic
    from scipy.stats import kurtosis
    R["kurtosis"] = {name: round(float(np.mean(kurtosis(f(), axis=1))), 3)
                     for name, f in cases.items()}
    print("\n mean per-trace excess kurtosis:", json.dumps(R["kurtosis"], indent=1))

    out = REPO / "red_team_v6_audit2_ablate_results.json"
    out.write_text(json.dumps(R, indent=2))
    print("wrote", out, "| RE-PIN", pin()["all_match"])


if __name__ == "__main__":
    main()

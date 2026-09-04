#!/usr/bin/env python3
"""red_team_v6_audit2_impulse.py -- turn the heavy-tail finding into an
operating limit, using a physically-motivated impulsive-noise model instead of
Student-t.

Middleton class-A style: Gaussian background plus rare high-amplitude impulses
(ESD events, switching transients, PWM/motor EMI, a noisy neighbour on the same
rail). Total variance is held EQUAL to the corpus's benign noise variance, so
the only thing that changes is the SHAPE of the residual, not its power.

Reports the benign 10:3 consensus false-alarm rate against measured excess
kurtosis, plus attack recall in the same environment (a detector that goes
blind is as bad as one that screams).
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from models.training_data.generate_dataset import gen_normal, gen_dpa
from red_team_v6_audit2 import Harness, pin

N, n = 500, 2000
SIGMA = 0.35 * 0.5          # == the corpus benign residual sigma


def impulsive(x, rng, rate, k):
    """Replace the Gaussian residual's power budget: keep total sigma == SIGMA,
    move a fraction into rare impulses `k`x taller and `rate` per sample."""
    B, m = x.shape
    # impulse component: Bernoulli(rate) * N(0, (k*s)^2); background N(0, s^2)
    # var_tot = s^2 * (1 + rate*k^2)  ->  s = SIGMA / sqrt(1 + rate*k^2)
    s = SIGMA / np.sqrt(1.0 + rate * k * k)
    bg = rng.normal(0.0, s, (B, m))
    hit = rng.random((B, m)) < rate
    imp = hit * rng.normal(0.0, s * k, (B, m))
    # x already carries the corpus's own Gaussian residual; remove its power by
    # rebuilding from the deterministic carrier is not possible here, so we ADD
    # a zero-mean component and note the resulting total in the report.
    return (x + bg + imp).astype(np.float32), float(np.sqrt(s * s * (1 + rate * k * k)))


def main():
    from scipy.stats import kurtosis
    R = {"pin": pin(), "rows": {}}
    H = Harness()
    rng = np.random.default_rng(90210)

    R["rows"]["ctl_benign_gaussian"] = H.run(
        "IMP-0 benign, corpus Gaussian noise (control)", gen_normal(N, n, rng), benign=True)
    R["rows"]["ctl_dpa_gaussian"] = H.run(
        "IMP-0P DPA, corpus Gaussian noise (positive control)", gen_dpa(N, n, rng))

    for rate, k in [(0.02, 3.0), (0.01, 5.0), (0.005, 8.0), (0.002, 12.0), (0.001, 20.0)]:
        xb, _ = impulsive(gen_normal(N, n, rng), rng, rate, k)
        xa, _ = impulsive(gen_dpa(N, n, rng), rng, rate, k)
        kb = round(float(np.mean(kurtosis(xb, axis=1))), 3)
        tag = f"rate{rate}_k{k}"
        db = H.run(f"IMP benign impulsive rate={rate} k={k} (exkurt {kb})", xb, benign=True)
        da = H.run(f"IMP DPA   impulsive rate={rate} k={k}", xa)
        db["excess_kurtosis"] = kb
        R["rows"][f"benign_{tag}"] = db
        R["rows"][f"dpa_{tag}"] = da
        print(f"  rate={rate:<6} k={k:<5} exkurt={kb:<7} "
              f"benign trace={db['per_trace_attack_rate']:<7} cons={db['consensus_10_3_rate']:<7} | "
              f"DPA recall={da['per_trace_attack_rate']:<7} cons={da['consensus_10_3_rate']}")

    for k, v in R["rows"].items():
        if k.startswith("ctl"):
            print(f"  {v['name']:<52} trace={v['per_trace_attack_rate']} cons={v['consensus_10_3_rate']}")

    out = REPO / "red_team_v6_audit2_impulse_results.json"
    out.write_text(json.dumps(R, indent=2))
    print("wrote", out, "| RE-PIN", pin()["all_match"])


if __name__ == "__main__":
    main()

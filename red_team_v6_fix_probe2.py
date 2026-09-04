#!/usr/bin/env python3
"""red_team_v6_fix_probe2.py -- (a) diagnose the drift/resample FP mechanism,
(b) tune DESPECKLE, (c) confirm DESPECKLE on real ASCAD silicon.

Q4  Constant 500 ppm drift gave 59% benign FP. 500 ppm is a 1-sample shift over
    a 2000-sample window -- far too small to matter as a *shift*. Hypothesis:
    it is not the drift, it is the LINEAR INTERPOLATION, which low-pass filters
    the white capture noise. Tested by (i) a ppm ladder down to identity and
    (ii) repeating the drift with the capture noise set to ZERO. If the
    zero-noise cohort is clean, the mechanism is the noise spectrum, which makes
    Q4 and the kurtosis blocker the same underlying fragility.
Q5  DESPECKLE k / max_run operating point.
Q6  DESPECKLE on real ASCAD -- it must not disturb the 0/500 benign result or
    the leakage recall.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from models.training_data.generate_dataset import _base, gen_normal, gen_dpa, gen_fault
from models.robustness.real_trace_ood import resample_to, synthetic_benign_stats, domain_match, superimpose_dpa
from red_team_v6_audit2 import Harness, pin
from red_team_v6_fix_probe import despeckle, impulsive, drift_constant
import h5py

N, n = 500, 2000


def base_noiseless(B, m, rng):
    t = np.arange(m)
    sig = 1.6 + 0.08 * 0.35 * np.sin(2 * np.pi * t / 64.0) + 0.04 * 0.35 * np.sin(2 * np.pi * t / 17.0)
    return np.broadcast_to(sig, (B, m)).astype(np.float32).copy()


def main():
    R = {"pin": pin(), "Q4": {}, "Q5": {}, "Q6": {}}
    H = Harness()
    rng = np.random.default_rng(555)

    print("== Q4: is it the drift, or the interpolation of the NOISE? ==")
    for ppm in (0.0, 1.0, 10.0, 100.0, 500.0, 3000.0):
        a = H.run(f"Q4 benign(noisy) drift {ppm} ppm",
                  drift_constant(gen_normal(N, n, rng), rng, ppm) if ppm else gen_normal(N, n, rng),
                  benign=True)
        b = H.run(f"Q4 benign(NOISELESS) drift {ppm} ppm",
                  drift_constant(base_noiseless(N, n, rng), rng, ppm) if ppm else base_noiseless(N, n, rng),
                  benign=True)
        R["Q4"][f"noisy_{ppm}"] = a; R["Q4"][f"noiseless_{ppm}"] = b
        print(f"  {ppm:>8} ppm  noisy: trace={a['per_trace_attack_rate']:<7} cons={a['consensus_10_3_rate']:<7}"
              f" | noiseless: trace={b['per_trace_attack_rate']:<7} cons={b['consensus_10_3_rate']}")
    # does despeckle rescue drift? (it should NOT -- different mechanism)
    d = H.run("Q4 benign drift 500ppm + DESPECKLE",
              despeckle(drift_constant(gen_normal(N, n, rng), rng, 500.0)), benign=True)
    R["Q4"]["despeckled_500"] = d
    print(f"  despeckle on drifted benign: trace={d['per_trace_attack_rate']} cons={d['consensus_10_3_rate']}")

    print("\n== Q5: DESPECKLE operating point (k, max_run) ==")
    for k in (4.0, 6.0, 8.0, 10.0):
        for mr in (2, 3):
            bi = H.run(f"Q5 benign impulsive k={k} run<={mr}",
                       despeckle(impulsive(gen_normal(N, n, rng), rng), k=k, max_run=mr), benign=True)
            bc = H.run(f"Q5 benign clean k={k} run<={mr}",
                       despeckle(gen_normal(N, n, rng), k=k, max_run=mr), benign=True)
            fa = H.run(f"Q5 FAULT clean k={k} run<={mr}",
                       despeckle(gen_fault(N, n, rng), k=k, max_run=mr))
            R["Q5"][f"k{k}_r{mr}"] = {"benign_impulsive": bi, "benign_clean": bc, "fault": fa}
            print(f"  k={k:<5} run<={mr}  benign_imp trace={bi['per_trace_attack_rate']:<7} cons={bi['consensus_10_3_rate']:<7}"
                  f"| benign_clean trace={bc['per_trace_attack_rate']:<7} cons={bc['consensus_10_3_rate']:<7}"
                  f"| FAULT recall={fa['per_trace_attack_rate']}")

    print("\n== Q6: DESPECKLE on real ASCAD ==")
    ref_mean, ref_std = synthetic_benign_stats(np.random.default_rng(7))
    with h5py.File(REPO / "data" / "real_traces" / "ASCAD_v1_fixed_desync0.h5", "r") as f:
        raw = np.asarray(f["Profiling_traces"]["traces"][:N], dtype=np.float64)
    dm = domain_match(resample_to(raw, 2000), ref_mean, ref_std)
    lk = superimpose_dpa(dm, np.random.default_rng(11))
    for tag, x in (("real_benign_RAW", dm), ("real_benign_FIX", despeckle(dm, k=8.0)),
                   ("real_dpa_RAW", lk), ("real_dpa_FIX", despeckle(lk, k=8.0)),
                   ("real_benign_impulsive_RAW", impulsive(dm, rng)),
                   ("real_benign_impulsive_FIX", despeckle(impulsive(dm, rng), k=8.0))):
        d = H.run(f"Q6 {tag}", x, benign="benign" in tag)
        R["Q6"][tag] = d
        print(f"  {tag:<28} trace={d['per_trace_attack_rate']:<8} cons={d['consensus_10_3_rate']:<8} {d['class_counts']}")

    out = REPO / "red_team_v6_fix_probe2_results.json"
    out.write_text(json.dumps(R, indent=2))
    print("\nwrote", out, "| RE-PIN", pin()["all_match"])


if __name__ == "__main__":
    main()

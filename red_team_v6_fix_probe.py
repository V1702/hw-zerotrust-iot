#!/usr/bin/env python3
"""red_team_v6_fix_probe.py -- characterise the two benign-side blockers
precisely, and prototype a fix for the one that is a real gap.

Q1  Is the "clock drift" FP a property of oscillator drift (a CONSTANT frequency
    offset over a 2 ms window, which is what a real crystal does) or only of the
    intra-window CHIRP my audit generator happened to produce?
Q2  The corpus deliberately confines benign supply tones to periods 430-1800
    (data.py ben_supply: a fast benign band once collapsed PJDL from 1.0 to
    0.20). So which tone periods actually false-alarm? Sweep it, and produce a
    spectral exclusion mask a deployer can check a rail against.
Q3  Prototype DESPECKLE: a run-length-guarded Hampel stage that removes ISOLATED
    impulses (cheap-ADC / ESD / EMI spikes) while preserving multi-sample
    transients (a FAULT spike pair is 4+4 samples wide). Gate on: benign
    impulsive FP must collapse AND FAULT recall must not.

Read-only w.r.t. all model artefacts. No training, no threshold change.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from models.training_data.generate_dataset import gen_normal, gen_dpa, gen_spa, gen_em, gen_fault
from red_team_v6_audit2 import Harness, pin, art_clock_drift

N, n = 500, 2000
SIGMA = 0.35 * 0.5


# ------------------------------ Q1 helpers -------------------------------- #
def drift_constant(x, rng, ppm):
    """Physical oscillator drift: a CONSTANT fractional frequency offset."""
    B, m = x.shape
    t = np.arange(m)
    out = np.empty_like(x)
    for b in range(B):
        d = rng.uniform(-ppm, ppm) * 1e-6
        out[b] = np.interp(np.clip(t * (1.0 + d), 0, m - 1), t, x[b])
    return out.astype(np.float32)


def drift_chirp(x, rng, ppm):
    """Intra-window quadratic chirp (what the audit's art_clock_drift did)."""
    B, m = x.shape
    t = np.arange(m)
    out = np.empty_like(x)
    for b in range(B):
        d = rng.uniform(-ppm, ppm) * 1e-6
        out[b] = np.interp(np.clip(t * (1.0 + d) + 0.5 * d * t**2 / m, 0, m - 1), t, x[b])
    return out.astype(np.float32)


def tone(x, rng, per, amp):
    t = np.arange(x.shape[1])
    ph = rng.uniform(0, 2 * np.pi, (x.shape[0], 1))
    return (x + amp * np.sin(2 * np.pi * t[None, :] / per + ph)).astype(np.float32)


# ------------------------------ Q3: DESPECKLE ------------------------------ #
def despeckle(x, k=6.0, max_run=2, win=5):
    """Run-length-guarded Hampel filter.

    Replace samples that are >k robust sigmas from a local median, but ONLY
    where the outlier run is at most `max_run` samples long. A FAULT spike pair
    (gw = n//500 = 4 samples down, 4 up) is a run of 4 and is PRESERVED; an
    isolated ADC/ESD impulse is a run of 1-2 and is removed.

    Deterministic, per-window, attack-blind in the sense that it uses no label
    and no learned parameter -- it is a capture-chain repair, like the existing
    AffineFrontEnd is a capture-chain calibration.
    """
    from scipy.ndimage import median_filter, label
    x = np.asarray(x, dtype=np.float64)
    med = median_filter(x, size=(1, win), mode="nearest")
    resid = x - med
    # robust per-window sigma from the residual itself
    mad = np.median(np.abs(resid - np.median(resid, axis=1, keepdims=True)),
                    axis=1, keepdims=True)
    sig = 1.4826 * mad + 1e-12
    out_mask = np.abs(resid) > k * sig
    fixed = x.copy()
    for b in range(x.shape[0]):
        if not out_mask[b].any():
            continue
        lab, nlab = label(out_mask[b])
        if nlab == 0:
            continue
        counts = np.bincount(lab.ravel())
        short = np.isin(lab, np.where((counts <= max_run) & (np.arange(len(counts)) > 0))[0])
        fixed[b, short] = med[b, short]
    return fixed.astype(np.float32)


def impulsive(x, rng, rate=0.01, k=5.0):
    B, m = x.shape
    s = SIGMA / np.sqrt(1.0 + rate * k * k)
    bg = rng.normal(0.0, s, (B, m))
    hit = rng.random((B, m)) < rate
    return (x + bg + hit * rng.normal(0.0, s * k, (B, m))).astype(np.float32)


def main():
    R = {"pin": pin(), "Q1": {}, "Q2": {}, "Q3": {}}
    H = Harness()
    rng = np.random.default_rng(31337)

    print("== Q1: constant oscillator drift vs intra-window chirp (benign) ==")
    for ppm in (500, 3000, 20000):
        a = H.run(f"Q1 benign, CONSTANT offset {ppm} ppm", drift_constant(gen_normal(N, n, rng), rng, ppm), benign=True)
        b = H.run(f"Q1 benign, CHIRP {ppm} ppm", drift_chirp(gen_normal(N, n, rng), rng, ppm), benign=True)
        R["Q1"][f"const_{ppm}"] = a; R["Q1"][f"chirp_{ppm}"] = b
        print(f"  {ppm:>6} ppm  const: trace={a['per_trace_attack_rate']:<7} cons={a['consensus_10_3_rate']:<7} | "
              f"chirp: trace={b['per_trace_attack_rate']:<7} cons={b['consensus_10_3_rate']}")

    print("\n== Q2: benign tone period sweep (amp 0.10 == 0.57 sigma) ==")
    for per in (3.0, 5.3, 7.0, 9.0, 12.7, 20.0, 32.0, 64.0, 128.0, 300.0, 600.0, 1200.0):
        d = H.run(f"Q2 benign + tone period {per}", tone(gen_normal(N, n, rng), rng, per, 0.10), benign=True)
        R["Q2"][f"per_{per}"] = d
        print(f"  period {per:>7}  trace={d['per_trace_attack_rate']:<7} cons={d['consensus_10_3_rate']:<7} {d['class_counts']}")

    print("\n== Q3: DESPECKLE prototype ==")
    cases = {}
    # the failure it must fix
    cases["benign_impulsive_RAW"] = (impulsive(gen_normal(N, n, rng), rng), True)
    cases["benign_impulsive_FIX"] = (despeckle(impulsive(gen_normal(N, n, rng), rng)), True)
    # the recall it must not break
    for nm, g in (("fault", gen_fault), ("dpa", gen_dpa), ("spa", gen_spa), ("em", gen_em)):
        cases[f"{nm}_clean_RAW"] = (g(N, n, rng), False)
        cases[f"{nm}_clean_FIX"] = (despeckle(g(N, n, rng)), False)
        cases[f"{nm}_impulsive_FIX"] = (despeckle(impulsive(g(N, n, rng), rng)), False)
    # the benign floor it must not raise
    cases["benign_clean_RAW"] = (gen_normal(N, n, rng), True)
    cases["benign_clean_FIX"] = (despeckle(gen_normal(N, n, rng)), True)
    for k, (x, ben) in cases.items():
        d = H.run(f"Q3 {k}", x, benign=ben)
        R["Q3"][k] = d
        print(f"  {k:<26} trace={d['per_trace_attack_rate']:<7} cons={d['consensus_10_3_rate']:<7} {d['class_counts']}")

    out = REPO / "red_team_v6_fix_probe_results.json"
    out.write_text(json.dumps(R, indent=2))
    print("\nwrote", out, "| RE-PIN", pin()["all_match"])


if __name__ == "__main__":
    main()

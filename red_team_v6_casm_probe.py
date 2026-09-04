#!/usr/bin/env python3
"""red_team_v6_casm_probe.py -- can HARMONIC-SHADOW be closed WITHOUT a retrain?

NV-2 (HARMONIC-SHADOW) modulates the amplitude of a spectral line the benign
carrier ALREADY has (the period-17 harmonic in _base), with real S-box Hamming
weights. No new bin appears, and the 64 FFT bins are peak-normalised against the
unchanged dominant period-64 line, so the cue is divided away before the network
ever sees it. Measured: 0.00% consensus detection across a 7x depth range.

Fixing that inside the model means a new feature dimension and a full base
retrain. This probe asks whether a DETERMINISTIC statistic outside the model
separates it instead:

    CASM -- carrier amplitude stability monitor.
    Complex-demodulate the window at each known carrier period P, low-pass to
    recover the envelope of that line, and measure the envelope's coefficient of
    variation. A benign carrier line has a near-constant amplitude; a line whose
    amplitude carries 16 key-dependent symbols does not.

The threshold is a quantile of a BENIGN-ONLY pool -- attack-blind, the same
discipline as the aux gate's TAU_Q. Nothing inside the model is retuned.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from models.training_data.generate_dataset import (
    _base, gen_normal, gen_dpa, gen_spa, gen_em, gen_fault, gen_timing, gen_cache)
from models.training_v2.data import ben_supply, ben_bursts, ben_rounds, ben_wander
from red_team_v6_audit2 import nv_harmonic_shadow, nv_crdl, pin
from models.robustness.real_trace_ood import resample_to, synthetic_benign_stats, domain_match

CARRIERS = (64.0, 17.0)      # the two lines _base actually contains
N, n = 500, 2000


def casm(x, carriers=CARRIERS, lp=64):
    """Max over carriers of the envelope coefficient of variation."""
    from scipy.ndimage import uniform_filter1d
    x = np.asarray(x, dtype=np.float64)
    x = x - x.mean(axis=1, keepdims=True)
    t = np.arange(x.shape[1])
    best = np.zeros(x.shape[0])
    for P in carriers:
        ref = np.exp(-2j * np.pi * t / P)[None, :]
        z = x * ref
        # low-pass the I and Q arms to recover the line's complex envelope
        env = np.abs(uniform_filter1d(z.real, lp, axis=1, mode="nearest")
                     + 1j * uniform_filter1d(z.imag, lp, axis=1, mode="nearest"))
        # trim the filter's edge transient before measuring stability
        e = env[:, lp:-lp] if env.shape[1] > 2 * lp else env
        cv = e.std(axis=1) / (e.mean(axis=1) + 1e-12)
        best = np.maximum(best, cv)
    return best


def main():
    R = {"pin": pin(), "scores": {}}
    rng = np.random.default_rng(20260904)

    # ---- benign-only calibration pool (attack-blind) ---------------------- #
    pool = np.concatenate([gen_normal(400, n, rng), ben_supply(300, n, rng),
                           ben_bursts(200, n, rng), ben_rounds(200, n, rng),
                           ben_wander(200, n, rng)])
    cal = casm(pool)
    tau = float(np.quantile(cal, 0.999))
    R["tau_benign_q999"] = tau
    R["calibration_pool_n"] = int(len(pool))
    print(f"CASM tau (benign-only q0.999 over {len(pool)} traces) = {tau:.4f}")

    cohorts = {
        "benign_normal": gen_normal(N, n, rng),
        "benign_supply": ben_supply(N, n, rng),
        "benign_bursts": ben_bursts(N, n, rng),
        "benign_rounds": ben_rounds(N, n, rng),
        "benign_wander": ben_wander(N, n, rng),
        "known_dpa": gen_dpa(N, n, rng),
        "known_spa": gen_spa(N, n, rng),
        "known_em": gen_em(N, n, rng),
        "known_fault": gen_fault(N, n, rng),
        "known_timing": gen_timing(N, n, rng),
        "known_cache": gen_cache(N, n, rng),
    }
    for d in (0.3, 0.6, 1.0, 2.0):
        cohorts[f"NV2_harmonic_shadow_d{d}"] = nv_harmonic_shadow(N, n, rng, depth=d)
    for im in (0.02, 0.05):
        cohorts[f"NV3_crdl_i{im}"] = nv_crdl(N, n, rng, imbalance=im)

    # real silicon benign, the control that matters most
    try:
        import h5py
        ref_mean, ref_std = synthetic_benign_stats(np.random.default_rng(7))
        with h5py.File(REPO / "data" / "real_traces" / "ASCAD_v1_fixed_desync0.h5", "r") as f:
            raw = np.asarray(f["Profiling_traces"]["traces"][:N], dtype=np.float64)
        cohorts["real_ascad_benign"] = domain_match(resample_to(raw, 2000), ref_mean, ref_std)
    except Exception as exc:  # noqa: BLE001
        print("real ASCAD cohort skipped:", exc)

    print(f"\n{'cohort':<28} {'fire rate':>10}  {'median CASM':>12}  {'p95':>8}")
    for k, x in cohorts.items():
        sc = casm(x)
        fire = float(np.mean(sc > tau))
        R["scores"][k] = {"fire_rate": round(fire, 5),
                          "median": round(float(np.median(sc)), 5),
                          "p95": round(float(np.percentile(sc, 95)), 5),
                          "n": int(len(sc))}
        print(f"  {k:<26} {fire*100:>8.2f}%  {np.median(sc):>12.4f}  {np.percentile(sc,95):>8.4f}")

    out = REPO / "red_team_v6_casm_probe_results.json"
    out.write_text(json.dumps(R, indent=2))
    print("\nwrote", out, "| RE-PIN", pin()["all_match"])


if __name__ == "__main__":
    main()

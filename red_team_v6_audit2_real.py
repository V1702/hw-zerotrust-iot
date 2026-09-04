#!/usr/bin/env python3
"""red_team_v6_audit2_real.py -- part 2 of the v6 red-team, on REAL traces.

The repo's existing real-trace battery (models/robustness/real_trace_ood.py)
superimposes leakage with `superimpose_dpa`, which its own docstring says
"Mirrors gen_dpa EXACTLY". That measures the corpus generator on a real
substrate, not the physics. Here the SAME real ASCAD substrate carries the
INDEPENDENT AES-128 leakage implementation from red_team_v6_audit2.py, plus
the desync-50/100 variants (real capture misalignment the corpus never saw).

Read-only. No training, no threshold change.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np
import h5py

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))

from models.robustness.real_trace_ood import resample_to, synthetic_benign_stats, domain_match, superimpose_dpa
from red_team_v6_audit2 import Harness, pin, aes_sbox_hw, cp

RT = REPO / "data" / "real_traces"
N = 500


def load_ascad(fname: str, n: int = N) -> np.ndarray:
    with h5py.File(RT / fname, "r") as f:
        tr = f["Profiling_traces"]["traces"][:n]
    return np.asarray(tr, dtype=np.float64)


def superimpose_ref(base, rng, depth=0.60, clk=64.0, cyc_per_byte=110, tau_rc=9.0):
    """The independent AES-128 round-1 SubBytes leakage, onto a real baseline."""
    sig = base.astype(np.float64).copy()
    B, n = sig.shape
    hw = aes_sbox_hw(B, rng)
    h = np.exp(-np.arange(0, int(6 * tau_rc)) / tau_rc)
    imp = np.zeros((B, n))
    t0 = int(0.08 * n)
    for i in range(16):
        idx = t0 + int(round(i * cyc_per_byte * clk / 8.0))
        if idx >= n:
            break
        imp[:, idx] += depth * hw[:, i]
    lk = np.apply_along_axis(lambda r: np.convolve(r, h)[:n], 1, imp)
    # scale the leakage to the substrate's own dynamic range (a real device's
    # leakage is a fraction of its own swing, not of a synthetic unit carrier)
    return (sig + lk * sig.std(axis=1, keepdims=True) / 0.35).astype(np.float32)


def main():
    R = {"pin": pin(), "cohorts": {}}
    H = Harness()
    rng = np.random.default_rng(20260904)
    ref_mean, ref_std = synthetic_benign_stats(np.random.default_rng(7))
    R["domain_match_ref"] = {"mean": round(ref_mean, 4), "std": round(ref_std, 4)}

    for tag, fn in (("desync0", "ASCAD_v1_fixed_desync0.h5"),
                    ("desync50", "ASCAD_v1_fixed_desync50.h5"),
                    ("desync100", "ASCAD_v1_fixed_desync100.h5")):
        raw = load_ascad(fn)
        r2000 = resample_to(raw, 2000)
        dm = domain_match(r2000, ref_mean, ref_std)
        R["cohorts"][f"{tag}_benign_dm"] = H.run(
            f"R-BEN {tag} real ASCAD benign, domain-matched", dm, benign=True,
            note=f"native len {raw.shape[1]} -> 2000")
        R["cohorts"][f"{tag}_dpa_corpusgen"] = H.run(
            f"R-P {tag} + CORPUS gen_dpa leakage (positive control)",
            superimpose_dpa(dm, np.random.default_rng(11)),
            note="superimpose_dpa: mirrors gen_dpa exactly")
        R["cohorts"][f"{tag}_dpa_independent"] = H.run(
            f"R-X {tag} + INDEPENDENT AES leakage",
            superimpose_ref(dm, rng),
            note="same physics, different implementation")
        for k in (f"{tag}_benign_dm", f"{tag}_dpa_corpusgen", f"{tag}_dpa_independent"):
            d = R["cohorts"][k]
            print(f"  {d['name']:<62} trace={d['per_trace_attack_rate']:<8} "
                  f"cons={d['consensus_10_3_rate']:<8} {d['class_counts']}")

        # RAW regime (no domain match) -- the regime the metadata warns about
        if tag == "desync0":
            R["cohorts"]["desync0_benign_RAW"] = H.run(
                "R-RAW desync0 real ASCAD benign, NO domain match", r2000, benign=True,
                note="ZT_RAW_FRONTEND is OFF in the live env")
            d = R["cohorts"]["desync0_benign_RAW"]
            print(f"  {d['name']:<62} trace={d['per_trace_attack_rate']:<8} "
                  f"cons={d['consensus_10_3_rate']:<8} {d['class_counts']}")

    out = REPO / "red_team_v6_audit2_real_results.json"
    out.write_text(json.dumps(R, indent=2))
    print("wrote", out)
    print("RE-PIN OK:", pin()["all_match"])


if __name__ == "__main__":
    main()

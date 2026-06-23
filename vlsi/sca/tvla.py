#!/usr/bin/env python3
"""
tvla.py — TVLA-style leakage proxy (Phase V8.2).

Test Vector Leakage Assessment (Goodwill et al., 2011): fixed-vs-random
plaintext under a FIXED key.  For each encryption we build the Hamming-distance
power proxy of the AES working-state register (the textbook leakage node),
add a small Gaussian sensor-noise term (identical model for both cores), and
run Welch's two-sample t-test per cycle.  |t| > 4.5 at any cycle => the design
leaks data-dependent information at the 1st order.

Expected: the unmasked core leaks strongly (|t| >> 4.5); the first-order masked
core — driven with a FRESH random mask per encryption — shows |t| pushed back
toward the ~4.5 null band, i.e. max|t|_masked << max|t|_unmasked.

Output: vlsi/reports/tvla_proxy.json
  {max_abs_t_unmasked, max_abs_t_masked, n_traces_per_group, leakage_threshold,
   unmasked_leaks, masked_leaks, reduction_factor, ...}
"""
import json
from pathlib import Path
import numpy as np

import aes_rt_model as rt

REPORTS = Path(__file__).resolve().parents[1] / "reports"

KEY    = 0x000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f
PT_FIX = 0x00112233445566778899aabbccddeeff
THRESHOLD = 4.5


def welch_t(a, b):
    """Per-column Welch t between trace matrices a,b (rows=traces, cols=cycles)."""
    ma, mb = a.mean(0), b.mean(0)
    va, vb = a.var(0, ddof=1), b.var(0, ddof=1)
    na, nb = a.shape[0], b.shape[0]
    denom = np.sqrt(va / na + vb / nb)
    denom[denom == 0] = np.nan          # undefined where both groups are constant
    return (ma - mb) / denom


def rand128(rng, n):
    hi = rng.integers(0, 1 << 32, size=(n, 4), dtype=np.uint64)
    return [int((int(r[0]) << 96) | (int(r[1]) << 64) | (int(r[2]) << 32) | int(r[3]))
            for r in hi]


def campaign(n=2000, noise_std=2.0, seed=8):
    rng = np.random.default_rng(seed)

    # plaintexts: group F all-fixed, group R random; key fixed throughout
    ptF = [PT_FIX] * n
    ptR = rand128(rng, n)
    mFu, mRu = rand128(rng, n), rand128(rng, n)   # fresh masks (masked core)
    mFf, mRf = rand128(rng, n), rand128(rng, n)

    # ---- unmasked reference core ----
    tF_u = rt.hd_traces(rt.state_seq_unmasked(KEY, ptF))
    tR_u = rt.hd_traces(rt.state_seq_unmasked(KEY, ptR))

    # ---- first-order masked core (fresh mask per encryption) ----
    smF, _ = rt.state_seq_masked(KEY, ptF, mFf)
    smR, _ = rt.state_seq_masked(KEY, ptR, mRf)
    tF_m = rt.hd_traces(smF)
    tR_m = rt.hd_traces(smR)

    # identical sensor-noise model on every trace
    tF_u = tF_u + rng.normal(0, noise_std, tF_u.shape)
    tR_u = tR_u + rng.normal(0, noise_std, tR_u.shape)
    tF_m = tF_m + rng.normal(0, noise_std, tF_m.shape)
    tR_m = tR_m + rng.normal(0, noise_std, tR_m.shape)

    t_u = welch_t(tF_u, tR_u)
    t_m = welch_t(tF_m, tR_m)
    return t_u, t_m


def main():
    n = 2000
    t_u, t_m = campaign(n=n)
    max_u = float(np.nanmax(np.abs(t_u)))
    max_m = float(np.nanmax(np.abs(t_m)))

    result = {
        "phase": "V8.2",
        "method": "TVLA fixed-vs-random (Welch t) on AES working-register "
                  "Hamming-distance power proxy; traces from RT-faithful model "
                  "(aes_rt_model, bit-exact vs NIST KAT). xsim host-sim "
                  "unavailable in this Vivado install.",
        "leakage_node": "AES working-state register (st / sm), HD model",
        "n_traces_per_group": n,
        "n_cycles": int(t_u.shape[0]),
        "leakage_threshold": THRESHOLD,
        "max_abs_t_unmasked": round(max_u, 3),
        "max_abs_t_masked": round(max_m, 3),
        "unmasked_leaks": bool(max_u > THRESHOLD),
        "masked_leaks": bool(max_m > THRESHOLD),
        "reduction_factor": round(max_u / max_m, 2) if max_m > 0 else None,
        "per_cycle_t_unmasked": [round(float(x), 2) for x in t_u],
        "per_cycle_t_masked": [round(float(x), 2) for x in np.nan_to_num(t_m)],
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "tvla_proxy.json").write_text(json.dumps(result, indent=2))
    print(json.dumps({k: result[k] for k in
          ("max_abs_t_unmasked", "max_abs_t_masked", "unmasked_leaks",
           "masked_leaks", "reduction_factor")}, indent=2))
    print(f"-> {REPORTS / 'tvla_proxy.json'}")


if __name__ == "__main__":
    main()

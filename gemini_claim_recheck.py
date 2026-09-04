#!/usr/bin/env python3
"""gemini_claim_recheck.py -- verify the two FATAL claims of INDEPENDENT_ADVERSARIAL_AUDIT_V6.md.

Claim A (Exp 2.1): physical AES-128 DPA (S-box HD + RC decay) -> 0.0% consensus.
  Their cohort had NO benign control from its own implementation, and no depth
  ladder. Here the CORPUS carrier is held fixed (_base 1.6/0.35) and ONLY the
  leakage mechanism is swapped, with a matched benign control and a depth ladder.
  That isolates "did it learn DPA physics" from "is the carrier off-distribution".

Claim B (Exp 2.6): peripheral SPI/I2C EMI -> 98.5% consensus FP.
  Re-measured with ZT_DESPECKLE off vs the promotion candidate 6:2.

Read-only w.r.t. models/ and certs/.
"""
from __future__ import annotations
import hashlib, json, os, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from core.ai_defense.inference_engine import InferenceEngine
from models.training_data.generate_dataset import _base, batch_power_features, gen_normal, gen_dpa
from red_team_v6_audit2 import aes_sbox_hw, cp, pin, FEATV, WIN, THR


def phys_leak(B, n, rng, depth, cyc_per_byte=110, clk=64.0, tau_rc=9.0):
    """Real AES-128 S-box Hamming-weight leakage, RC-shaped, cycle-spaced."""
    hw = aes_sbox_hw(B, rng)
    h = np.exp(-np.arange(0, int(6 * tau_rc)) / tau_rc)
    imp = np.zeros((B, n))
    t0 = int(0.08 * n)
    for i in range(16):
        idx = t0 + int(round(i * cyc_per_byte * clk / 8.0))
        if idx >= n:
            break
        imp[:, idx] += depth * hw[:, i]
    return np.apply_along_axis(lambda r: np.convolve(r, h)[:n], 1, imp)


def gen_phys_dpa(B, n, rng, depth):
    """CORPUS carrier + PHYSICAL leakage. Only the mechanism differs from gen_dpa."""
    return (_base(B, n, rng, 1.6, 0.35) + phys_leak(B, n, rng, depth)).astype(np.float32)


def add_spi_emi(x, rng, amp=0.35, period=64, width=3):
    """Bursty peripheral digital switching transients (Gemini Exp 2.6 shape)."""
    B, n = x.shape
    out = np.asarray(x, dtype=np.float64).copy()
    for b in range(B):
        start = rng.integers(0, period)
        for idx in range(start, n - width, period):
            out[b, idx:idx + width] += amp * rng.choice([-1.0, 1.0])
    return out.astype(np.float32)


class H:
    def __init__(self):
        self.e = InferenceEngine(use_tflite=True, confidence_threshold=0.5)
        self.e.load_model()

    def run(self, name, traces, benign=False):
        F = batch_power_features(np.asarray(traces, dtype=np.float64), feature_version=FEATV)
        self.e.enable_sliding_window(WIN, THR)
        cls, atk, alr = [], [], []
        for i in range(len(F)):
            p = self.e.predict(F[i])
            cls.append(p.class_name); atk.append(bool(p.is_attack)); alr.append(bool(p.window_alert))
        B = len(F); k, m = sum(atk), sum(alr)
        d = {"name": name, "n": B, "benign_ground_truth": benign,
             "per_trace_attack_rate": round(k / B, 5), "per_trace_k": k, "per_trace_ci95": cp(k, B),
             "consensus_10_3_rate": round(m / B, 5), "consensus_10_3_k": m,
             "consensus_10_3_ci95": cp(m, B),
             "class_counts": {c: cls.count(c) for c in sorted(set(cls))},
             "per_window_is_attack": [int(v) for v in atk[:60]],
             "per_window_alert": [int(v) for v in alr[:60]]}
        print(f"  {name:<52} trace={d['per_trace_attack_rate']!s:<8} cons={d['consensus_10_3_rate']!s:<8} {d['class_counts']}")
        return d


def main():
    R = {"pin": pin(), "claimA_physical_dpa": {}, "claimB_emi": {}}
    print("PIN OK")
    h = H(); rng = np.random.default_rng(20260904); N, n = 400, 2000

    print("\n== CLAIM A: physical AES DPA, corpus carrier held fixed ==")
    A = R["claimA_physical_dpa"]
    A["ctl_benign_corpus"] = h.run("CTL benign (gen_normal) [matched control]", gen_normal(N, n, rng), benign=True)
    A["ctl_dpa_synth"] = h.run("CTL synthetic DPA (gen_dpa) [positive]", gen_dpa(N, n, rng))
    for d in [0.05, 0.10, 0.15, 0.30, 0.60]:
        A[f"phys_dpa_depth{d}"] = h.run(f"PHYS AES DPA depth={d}", gen_phys_dpa(N, n, rng, d))

    print("\n== CLAIM B: peripheral SPI/I2C EMI, despeckle OFF vs 6:2 ==")
    B_ = R["claimB_emi"]
    ben = gen_normal(N, n, rng)
    emi_ben = add_spi_emi(ben, rng)
    emi_dpa = add_spi_emi(gen_dpa(N, n, rng), rng)
    from core.sidechannel.despeckle import Despeckler
    ds = Despeckler(k=6.0, max_run=2)
    B_["emi_benign_despeckle_off"] = h.run("EMI benign, despeckle OFF", emi_ben, benign=True)
    B_["emi_benign_despeckle_6_2"] = h.run("EMI benign, ZT_DESPECKLE=6:2", ds.apply(emi_ben), benign=True)
    B_["emi_dpa_despeckle_off"] = h.run("EMI + DPA, despeckle OFF", emi_dpa)
    B_["emi_dpa_despeckle_6_2"] = h.run("EMI + DPA, ZT_DESPECKLE=6:2", ds.apply(emi_dpa))
    B_["clean_dpa_despeckle_6_2"] = h.run("clean DPA, ZT_DESPECKLE=6:2 [recall guard]", ds.apply(gen_dpa(N, n, rng)))
    B_["clean_benign_despeckle_6_2"] = h.run("clean benign, ZT_DESPECKLE=6:2 [FP guard]", ds.apply(gen_normal(N, n, rng)), benign=True)

    out = REPO / "gemini_claim_recheck_results.json"
    out.write_text(json.dumps(R, indent=2))
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()

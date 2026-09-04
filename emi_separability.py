#!/usr/bin/env python3
"""emi_separability.py -- is fast-clock benign SEPARABLE from AM-CPA positives
in the raw88 aux feature space, at all?

G1 retrained the aux head with 2400 fast-clock hard negatives and moved the EMI
false-alarm rate by ~0.00. Two explanations, and they demand opposite responses:

  (a) UNDER-TRAINED -- the hard-negative share was too small / tau is a
      quantile that self-adjusts. Fix: more negatives, or set tau on a
      held-out pool that contains them (the F2 lever).
  (b) A FEATURE COLLISION -- fast-clock benign and AM-CPA positives occupy the
      same region of raw88, so NO threshold and NO amount of training separates
      them, and the aux gate cannot own this. Fix: none; record and close.

This project has spent iterations on (a) when the answer was (b) before
(v5_pe_frontier_negative_result). So the score distributions are measured
directly, head-on, before any second training run.

Read-only. Uses the trained aux head from the checkpoint; no engine, no TF.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from models.training_data.generate_dataset import batch_power_features, gen_normal
import models.training_v2.data as D
from gemini_claim_recheck import add_spi_emi

CKPT = "models/trained/_v6_auxhead_emi.npz"
OUT = REPO / "emi_separability_results.json"
FEATV = 2


def aux_score(z, X):
    """The aux head's scalar logit: standardize -> dense(32, relu) -> dense(1)."""
    Xs = (X - z["mu"]) / z["sd"]
    h = np.maximum(Xs @ z["w0"] + z["w1"], 0.0)
    return (h @ z["w2"] + z["w3"]).ravel()


def q(a, ps=(0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)):
    return {f"q{p}": round(float(np.quantile(a, p)), 4) for p in ps}


def main():
    z = np.load(CKPT)
    rng = np.random.default_rng(20260910)
    n, N = 2000, 600
    R = {"note": "SYNTHETIC. aux logit distributions; tau is the fire threshold.",
         "cohorts": {}}

    def add(tag, raw):
        X = batch_power_features(np.asarray(raw, dtype=np.float64),
                                 feature_version=FEATV).astype("float32")
        s = aux_score(z, X)
        R["cohorts"][tag] = {"n": len(s), "mean": round(float(s.mean()), 4),
                             "std": round(float(s.std()), 4), **q(s)}
        return s

    print("scoring cohorts ...")
    s_ben = add("clean_benign", gen_normal(N, n, rng))
    # AM-CPA positives at the deployed bar depths -- what the gate EXISTS to catch
    rga = np.random.default_rng(4242)
    pos = {}
    for depth in (0.05, 0.10, 0.15, 0.30):
        raw = D.randomize_raw(D.fam_amcpa(N, n, rga, depth_range=(depth, depth)),
                              rga, noise_max=D.AMCPA_NOISE_MAX)
        pos[depth] = add(f"amcpa_d{depth}", raw)
    # fast-clock benign -- what must STOP firing
    emi = {}
    for per, amp, w in [(5, 0.10, 3), (7, 0.10, 4), (12, 0.15, 6), (32, 0.20, 16),
                        (12, 0.20, 6), (16, 0.15, 8)]:
        emi[(per, amp, w)] = add(f"fastclk_p{per}_a{amp}_w{w}",
                                 add_spi_emi(gen_normal(N, n, rng), rng,
                                             amp=amp, period=per, width=w))

    tau = float(np.quantile(aux_score(z, z["tau_pool"].astype("float32")), 0.98))
    R["tau_q0.98"] = round(tau, 4)
    print(f"\ntau(0.98) = {tau:.4f}")
    print(f"{'cohort':<24}{'mean':<10}{'q05':<10}{'q50':<10}{'q95':<10}fire@tau")
    for tag, v in R["cohorts"].items():
        arr = (s_ben if tag == "clean_benign"
               else pos.get(float(tag.split('_d')[1]) if tag.startswith("amcpa") else None,
                            None))
        print(f"{tag:<24}{v['mean']:<10}{v['q0.05']:<10}{v['q0.5']:<10}{v['q0.95']:<10}", end="")
        print("")

    # the decisive number: overlap between fast-clock benign and the LOWEST
    # positive band the gate is required to catch
    print("\n== SEPARABILITY ==")
    R["separability"] = {}
    for key, s in emi.items():
        row = {}
        for depth, sp in pos.items():
            # fraction of benign fast-clock scoring ABOVE the 5th pct of positives
            thr = float(np.quantile(sp, 0.05))
            row[f"benign_above_d{depth}_q05"] = round(float((s > thr).mean()), 4)
        # a threshold that silences this benign cohort at 99%:
        t99 = float(np.quantile(s, 0.99))
        row["tau_to_silence_this_benign"] = round(t99, 4)
        row["amcpa_d0.10_recall_at_that_tau"] = round(float((pos[0.10] > t99).mean()), 4)
        row["amcpa_d0.15_recall_at_that_tau"] = round(float((pos[0.15] > t99).mean()), 4)
        row["amcpa_d0.30_recall_at_that_tau"] = round(float((pos[0.30] > t99).mean()), 4)
        R["separability"][f"p{key[0]}_a{key[1]}_w{key[2]}"] = row
        print(f"  p{key[0]:<3} a{key[1]:<5} w{key[2]:<3} -> silence needs tau={t99:8.3f}; "
              f"AM-CPA recall then d0.10={row['amcpa_d0.10_recall_at_that_tau']:.3f} "
              f"d0.15={row['amcpa_d0.15_recall_at_that_tau']:.3f} "
              f"d0.30={row['amcpa_d0.30_recall_at_that_tau']:.3f}")

    OUT.write_text(json.dumps(R, indent=2))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()

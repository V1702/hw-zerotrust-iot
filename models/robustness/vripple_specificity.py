#!/usr/bin/env python3
"""V5 acceptance harness (G10) — benign supply-fluctuation FALSE-POSITIVE test.

Re-materialised (repo-tracked, ``--model``-parameterised) from the 2026-07-14
scratchpad ``vripple_specificity.py`` that found the v4 benign-noise blind spot
(V5_SPECIFICITY_PLAN.md §1), exactly as ``spread_spectrum_eval.py`` was
re-materialised for SSEM-PN. Three stages, routed through the DEPLOYED
Predictor / InferenceEngine:

  Stage A  graded SEVERITY SWEEP — VRIPPLE at sev 0..1 (sev scales ALL terms);
           FP = fraction of benign traces flagged as any attack/UNKNOWN.
  Stage B  COMPONENT ISOLATION — each benign fluctuation alone, full strength.
  Stage C  benign-burst sliding-window CAMPAIGN false-alarm check + pure
           training-benign sanity.

``gen_vripple`` is the EVAL-ONLY held-out benign generator: DC-DC ripple +
load-step sigmoids + small thermal drift + elevated WHITE noise, NO data
dependence — normal hardware, not an attack. Its parameterisation is
DELIBERATELY DISJOINT from the ``data.ben_supply`` TRAINING family on every
axis (V5_SPECIFICITY_PLAN.md §3.2 table: ripple count/period/amp bands,
load-step count/width/level, drift model, noise-sigma guard band, severity
model, seed), so a v5 pass measures GENERALISATION, not memorisation. This
generator is NEVER imported by the training pipeline.

EVALUATE-ONLY: touches no trained artifact. All traces are SIMULATED.

Usage:
    python models/robustness/vripple_specificity.py --model models/trained/zerotrust_ai_v5.h5 \
        --live models/trained/zerotrust_ai_v1.h5 --out-prefix vripple_specificity_sweep_v5
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, r"C:\ztf")
sys.path.insert(0, os.path.abspath("."))

import numpy as np

from models.training_data.generate_dataset import _base, batch_power_features
from models.robustness.evaluate_ood import Predictor, class_names_for
from models.robustness.spread_spectrum_eval import feature_version_for

SEED = 20260714            # EVAL seed — distinct from TRAIN_SEED 20260711
TRACE_LEN = 2000
SEVERITIES = [0.0, 0.10, 0.25, 0.50, 0.75, 1.00]
N_TRACES = 400
LINES: list[str] = []
REPORT: dict = {}


def log(s=""):
    print(s, flush=True)
    LINES.append(s)


# --------------------------------------------------------------------------- #
# EVAL-ONLY held-out BENIGN generator — VRIPPLE (supply fluctuation, no data)
# --------------------------------------------------------------------------- #
def gen_vripple(B, n, rng, severity=1.0,
                components=("ripple", "load", "drift", "noise")):
    """Benign supply fluctuation: ripple + load steps + drift + WHITE noise.

    Fixed morphology (2 ripple sinusoids, 4 load steps, linear drift, white
    sigma 0.12), every term scaled by ONE continuous ``severity`` scalar —
    both properties deliberately different from the training family
    ``data.ben_supply`` (random per-term draws, disjoint ranges, no global
    severity scalar). sev=0 is the plain training-benign substrate."""
    sig = _base(B, n, rng, 1.6, 0.35).astype(np.float64)
    t = np.arange(n, dtype=np.float64)
    sev = float(severity)

    if "ripple" in components and sev > 0:
        # DC-DC converter ripple: 2 slow sinusoids
        for _ in range(2):
            per = rng.uniform(120.0, 400.0)
            amp = sev * rng.uniform(0.05, 0.15, (B, 1))
            ph = rng.uniform(0, 2 * np.pi, (B, 1))
            sig += amp * np.sin(2 * np.pi * t[None, :] / per + ph)

    if "load" in components and sev > 0:
        # 4 smooth sigmoid load-step transients
        for _ in range(4):
            centre = rng.uniform(0.10 * n, 0.90 * n, (B, 1))
            width = rng.uniform(n / 12.0, n / 4.0, (B, 1))
            level = sev * rng.uniform(-0.30, 0.30, (B, 1))
            sig += level / (1.0 + np.exp(-(t[None, :] - centre) / (width / 6.0)))

    if "drift" in components and sev > 0:
        # small signed thermal drift
        slope = sev * rng.uniform(-0.30, 0.30, (B, 1))
        sig += slope * (t[None, :] / n)

    if "noise" in components and sev > 0:
        # elevated broadband WHITE noise (flat spectrum — the FP driver on v4)
        sig += sev * 0.12 * rng.standard_normal((B, n))

    return sig.astype(np.float32)


# --------------------------------------------------------------------------- #
def _score(pred, feats, tag):
    dist = pred.distribution(feats)
    y = dist["class_ids"]
    names = class_names_for(dist["probs"].shape[1])
    counts = {names[c]: int((y == c).sum())
              for c in range(len(names)) if (y == c).any()}
    fp = float((y >= 1).mean())          # anything != NO_ATTACK is a false alarm
    dom = names[int(np.bincount(y, minlength=len(names)).argmax())]
    return {"tag": tag, "n": int(len(y)), "fp": round(fp, 4),
            "dominant": dom, "class_breakdown": counts,
            "mean_confidence": round(float(dist["confidences"].mean()), 4)}


def stage_sweep(model, fv, live, fv_live):
    log("=" * 78)
    log("GRADED SEVERITY SWEEP -- benign VRIPPLE false-positive onset")
    log("=" * 78)
    log("sev=0 -> ~clean training benign (MUST clear ~0 FP). Higher = more supply wobble.")
    log("")
    hdr = f" severity | {'candidate FP':>16}"
    if live:
        hdr += f" | {'live FP':>16}"
    log(hdr)
    log("-" * len(hdr))
    pred = Predictor(model)
    pred_live = Predictor(live) if live else None
    rows = []
    for sev in SEVERITIES:
        rng = np.random.default_rng(SEED + int(sev * 1000))
        raw = gen_vripple(N_TRACES, TRACE_LEN, rng, severity=sev)
        r = _score(pred, batch_power_features(raw, fv), os.path.basename(model))
        row = {"severity": sev, "candidate": r}
        line = f"{sev:>9.2f} | {r['fp']:.4f} ({r['dominant']})".ljust(30)
        if pred_live:
            rl = _score(pred_live, batch_power_features(raw, fv_live),
                        os.path.basename(live))
            row["live"] = rl
            line += f" | {rl['fp']:.4f} ({rl['dominant']})"
        log(line)
        rows.append(row)
    REPORT["severity_sweep"] = rows


def stage_isolation(model, fv):
    log("")
    log("=" * 78)
    log("COMPONENT ISOLATION -- each benign fluctuation ALONE at full strength")
    log("=" * 78)
    pred = Predictor(model)
    rows = []
    for k, comp in enumerate(("ripple", "load", "drift", "noise")):
        rng = np.random.default_rng(SEED + 2000 + k)
        raw = gen_vripple(N_TRACES, TRACE_LEN, rng, severity=1.0,
                          components=(comp,))
        r = _score(pred, batch_power_features(raw, fv), comp)
        log(f"{comp:>12} only : FP={r['fp']:.4f}  dominant={r['dominant']}  "
            f"{r['class_breakdown']}")
        rows.append({"component": comp, **{k: r[k] for k in
                                           ("fp", "dominant", "class_breakdown")}})
    REPORT["component_isolation"] = rows


def stage_campaign_and_sanity(model, fv):
    log("")
    log("=" * 78)
    log("BENIGN BURST -- sliding-window CAMPAIGN false-alarm + pure-benign sanity")
    log("=" * 78)
    pred = Predictor(model)
    # campaign-FP: an ordered burst of benign VRIPPLE traces at realistic sev
    camp_rows = []
    for sev in (0.5, 1.0):
        rng = np.random.default_rng(SEED + 555 + int(sev * 10))
        raw = gen_vripple(200, TRACE_LEN, rng, severity=sev)
        sw = pred.sliding_window_alerts(batch_power_features(raw, fv),
                                        window=10, threshold=3, burst=120)
        log(f"  benign burst sev={sev:.1f}: campaign_detected={sw['campaign_detected']}"
            f"  window_alerts={sw['window_alerts']}  attack_frames={sw['attack_frames']}")
        camp_rows.append({"severity": sev, **sw})
    REPORT["benign_burst_campaign_fp"] = camp_rows

    rng = np.random.default_rng(SEED + 999)
    raw = _base(N_TRACES, TRACE_LEN, rng, 1.6, 0.35)
    r = _score(pred, batch_power_features(raw, fv), "pure_benign")
    log(f"\nSANITY  pure training benign: FP={r['fp']:.4f} dominant={r['dominant']}"
        f"  (expect ~0)")
    REPORT["sanity_pure_benign_fp"] = r["fp"]
    REPORT["sanity_pure_benign"] = r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="models/trained/zerotrust_ai_v5.h5")
    ap.add_argument("--live", default=None,
                    help="deployed model for contrast (e.g. v1) on the sweep")
    ap.add_argument("--out-prefix", default="vripple_specificity_sweep_v5")
    args = ap.parse_args()

    fv = feature_version_for(args.model)
    fv_live = feature_version_for(args.live) if args.live else None
    t0 = time.time()
    stage_sweep(args.model, fv, args.live, fv_live)
    stage_isolation(args.model, fv)
    stage_campaign_and_sanity(args.model, fv)
    log("")
    log(f"DONE in {time.time() - t0:.1f}s")

    REPORT["model"] = args.model
    REPORT["feature_version"] = fv
    REPORT["honesty"] = (
        "gen_vripple is EVAL-ONLY (held-out parameterisation, seed 20260714, "
        "never trained on). The training family data.ben_supply uses ranges "
        "DISJOINT on every axis (V5_SPECIFICITY_PLAN.md §3.2) and no global "
        "severity scalar — a pass measures generalisation to a held-out benign "
        "supply-noise parameterisation, not memorisation. All traces SIMULATED. "
        "Re-materialised from the 2026-07-14 scratchpad harness; per-trace "
        "randomness differs from the original run, so v4 reference numbers "
        "reproduce approximately, not byte-identically.")
    out_dir = Path("models/robustness/reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{args.out_prefix}.txt").write_text("\n".join(LINES) + "\n",
                                                    encoding="utf-8")
    (out_dir / f"{args.out_prefix}.json").write_text(
        json.dumps(REPORT, indent=2, default=str), encoding="utf-8")
    print(f"\nsaved: {out_dir / (args.out_prefix + '.txt')}")
    print(f"saved: {out_dir / (args.out_prefix + '.json')}")


if __name__ == "__main__":
    main()

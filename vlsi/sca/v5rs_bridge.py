#!/usr/bin/env python3
"""v5rs_bridge.py — V5-RS real-silicon validation of ``zerotrust_ai_v5``.

Bridges REAL Nexys A7-50T ILA captures (vlsi/reports/factor3_runs/run*.csv,
on-chip power_proxy_sensor SIM_MODE=0, RO edge-count per AES encryption) into
the deployed detector's 88-dim feature_version=2 space and asks the deployed
``InferenceEngine`` (zerotrust_ai_v5) the operational questions from the V5-RS
plan:

  1. REAL benign FP rate         — real AES-running windows, expect NO_ATTACK.
  2. REAL DPA-condition recall   — training DPA leakage superimposed on the real
                                   substrate (real_trace_ood.superimpose_dpa),
                                   the deployed detector must flag it.
  3. Benign fabric-switching     — masked-phase-only windows (extra LFSR/XOR
     stress (VRIPPLE analogue)     toggling = higher on-die switching) must NOT
                                   raise false alarms.

Bridge = raw ILA per-encryption RO sequence -> fixed-length windows -> resample
to 2000 -> batch_power_features(v2). Two domain regimes are reported per the
established real_trace_ood honesty convention:
  * raw            — real device scale/offset (mean~2860) untouched: worst case.
  * domain_matched — per-window z-score rescaled to the synthetic benign moments:
                     isolates trace SHAPE generalisation from pure DC mismatch.

REAL vs SYNTHETIC labelling (per project-patent-research-goal):
  * benign substrate + RO counts        = REAL SILICON.
  * superimposed DPA leakage (cohort 2) = SYNTHETIC leakage on REAL substrate
                                          (cross-domain recall, clearly marked).

EVALUATE-ONLY: v5 weights are untouched. Run from repo root:
  python vlsi/sca/v5rs_bridge.py
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from models.robustness.evaluate_ood import Predictor        # deployed engine
from models.robustness import real_trace_ood as rto

FACTOR3 = ROOT / "vlsi" / "reports" / "factor3_runs"
OUT = ROOT / "vlsi" / "reports" / "v5rs_realsilicon.json"
MODEL = str(ROOT / "models" / "trained" / "zerotrust_ai_v5.h5")

WIN_LEN = 128     # per-encryption samples per window
WIN_STRIDE = 64   # 50% overlap -> 15 windows / 1024-sample phase


def load_real_sequences(files: list[str] | None = None) -> dict[str, list[np.ndarray]]:
    """Return per-encryption RO-count sequences per phase from every real run.

    phase 0 = unprotected (fixed-vs-random leakage present)
    phase 1 = plaintext-masked (leakage suppressed; extra LFSR/XOR switching)

    ``files`` pins an explicit capture set. Default (``None``) globs
    ``run*.csv`` exactly as before, so every committed number reproduces
    byte-identically. It exists because that glob is NOT stable: ``run20.csv``
    is a later capture of undocumented provenance that the glob silently
    includes (213 windows instead of the 183 every published six-capture figure
    assumes), so a caller that needs a defensible n must be able to say which
    captures it means. See §4.8 L2.

    CENSUS FOOTNOTE (close-out item (4b), 2026-08-07). Three of the canonical six
    captures — ``run01``, ``run08`` and ``run11`` — hold 2048 rows but only 2047
    strobes, splitting ``dbg_phase`` 1024/1023 rather than 1024/1024. That is the
    ILA trigger-position artefact (``ATTACKED_CAPTURE_RESULT.md`` §4.2,
    ``QUEUE_VOLUME_RESULT.md`` §4c). **This function is why it changes nothing:**
    the artefact row carries ``dbg_strobe = 0`` and the filter below keeps only
    ``dbg_strobe == "1"``, so the null sample never reaches a feature vector. The
    sole material effect is 1023 masked encryptions instead of 1024 in those three
    captures. Do NOT "fix" this by relaxing the filter, and do not drop the three
    captures: every published real-silicon figure reproduces from all six.
    """
    seqs = {"all": [], "unprotected": [], "masked": []}
    files = sorted(files) if files else sorted(glob.glob(str(FACTOR3 / "run*.csv")))
    if not files:
        raise SystemExit(f"no real captures under {FACTOR3}")
    for f in files:
        rows = [r for r in csv.DictReader(open(f)) if r.get("dbg_strobe") == "1"]
        samp = np.array([int(r["dbg_sample[15:0]"]) for r in rows], dtype=np.float64)
        ph = np.array([int(r["dbg_phase"]) for r in rows], dtype=np.int64)
        seqs["all"].append(samp)
        seqs["unprotected"].append(samp[ph == 0])
        seqs["masked"].append(samp[ph == 1])
    return seqs


def window(seqs: list[np.ndarray]) -> np.ndarray:
    """Slice each run's per-encryption sequence into (B, WIN_LEN) trace windows."""
    out = []
    for s in seqs:
        for start in range(0, len(s) - WIN_LEN + 1, WIN_STRIDE):
            out.append(s[start:start + WIN_LEN])
    return np.stack(out).astype(np.float64)


def main(frontend: str | None = None, model_path: str | None = None) -> None:
    mp = model_path or MODEL
    pred = Predictor(mp)
    seqs = load_real_sequences()

    report = {
        "phase": "V5-RS real-silicon validation",
        "model": Path(mp).stem,
        "board": "Nexys A7-50T (xc7a50t-1csg324), Digilent 210292B578F2A",
        "jtag_target": "localhost:3121/xilinx_tcf/Digilent/210292B578F2A",
        "data_provenance": "REAL SILICON — on-chip power_proxy_sensor SIM_MODE=0 "
                           "(N_RO=16 RO edge counter), factor3_runs/run*.csv, "
                           "6 real ILA campaigns (2048 strobes each)",
        "bridge": {
            "win_len": WIN_LEN, "win_stride": WIN_STRIDE,
            "resample_len": rto.TRACE_LEN, "feature_version": pred.feature_version,
        },
        "labels": {
            "cohort_NO_ATTACK": "REAL benign silicon (AES running, no attack)",
            "cohort_DPA": "SYNTHETIC training-DPA leakage superimposed on REAL "
                          "substrate (cross-domain recall)",
        },
        "tests": {},
    }

    # ---- Test 1+2: benign FP rate + real DPA-condition recall (all windows) --
    raw_all = window(seqs["all"])
    report["tests"]["t1_benign_fp_and_t2_dpa_recall"] = {
        "note": "real_trace_ood battery: NO_ATTACK=real benign FP rate, "
                "DPA=training leakage on real substrate. Both regimes.",
        "n_windows": int(raw_all.shape[0]),
        **rto.battery(pred, raw_all, seed=20260719),
    }

    # ---- Test 3: benign fabric-switching stress (masked-phase windows only) --
    raw_masked = window(seqs["masked"])
    from models.training_data.generate_dataset import batch_power_features
    cohorts, meta = rto.build_cohorts(raw_masked, seed=20260719)
    sw = {"meta": meta, "note": "masked phase = extra LFSR/XOR switching "
          "(silicon VRIPPLE analogue); expect NO false alarms.", "regimes": {}}
    from models.robustness.evaluate_ood import ATTACK_CLASSES
    want_na = ATTACK_CLASSES.index("NO_ATTACK")
    for regime, cohs in cohorts.items():
        feats = batch_power_features(cohs["NO_ATTACK"], pred.feature_version)
        dist = pred.distribution(feats)
        y = dist["class_ids"]
        spec = float(np.mean(y == want_na))
        sw["regimes"][regime] = {
            "n": int(len(y)),
            "specificity_no_attack": round(spec, 4),
            "false_positive_rate": round(1.0 - spec, 4),
            "pred_fractions": {ATTACK_CLASSES[c]: round(float(np.mean(y == c)), 4)
                               for c in range(len(ATTACK_CLASSES))
                               if int((y == c).sum())},
        }
    report["tests"]["t3_benign_switching_stress"] = sw

    # ---- OPT-IN: third regime via the affine RAW normalization front-end ----
    # Absent the flag this block is skipped entirely and both the report content
    # and the output path are byte-compatible with the committed V5-RS report.
    out = OUT if mp == MODEL else OUT.with_name(f"v5rs_realsilicon_{Path(mp).stem}.json")
    if frontend:
        from vlsi.sca.raw_frontend import AffineFrontEnd
        fe = AffineFrontEnd.from_calibration_file(frontend)
        benign = rto.resample_to(fe.transform(raw_all), rto.TRACE_LEN)
        dpa = rto.superimpose_dpa(benign, np.random.default_rng(20260719 + 1))
        block = {}
        for cohort, batch, want in (("NO_ATTACK", benign, want_na),
                                    ("DPA", dpa, ATTACK_CLASSES.index("DPA"))):
            block[cohort] = rto._cohort_metrics(
                pred, batch_power_features(batch, pred.feature_version), want, cohort)
        report["front_end"] = {**fe.meta(), "calibration_file": str(frontend)}
        report["tests"]["t1_benign_fp_and_t2_dpa_recall"]["regimes"]["raw_frontend"] = block
        sw_feats = batch_power_features(
            rto.resample_to(fe.transform(raw_masked), rto.TRACE_LEN), pred.feature_version)
        y = pred.distribution(sw_feats)["class_ids"]
        spec = float(np.mean(y == want_na))
        sw["regimes"]["raw_frontend"] = {
            "n": int(len(y)), "specificity_no_attack": round(spec, 4),
            "false_positive_rate": round(1.0 - spec, 4)}
        out = OUT.with_name("v5rs_realsilicon_frontend.json")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    print(f"\n[v5rs] saved -> {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--frontend", metavar="CALIB.JSON", default=None,
                    help="opt-in: add a 'raw_frontend' regime using the affine "
                         "normalization front-end from this calibration file "
                         "(writes v5rs_realsilicon_frontend.json instead; the "
                         "default flagless path is unchanged)")
    ap.add_argument("--model", metavar="MODEL.h5", default=None,
                    help="opt-in: recheck a different model (e.g. the V6 aux-gate) "
                         "on the SAME real captures; writes "
                         "v5rs_realsilicon_<stem>.json. Default = frozen v5, "
                         "byte-compatible output path.")
    args = ap.parse_args()
    main(args.frontend, args.model)

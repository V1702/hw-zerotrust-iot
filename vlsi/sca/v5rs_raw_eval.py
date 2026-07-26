#!/usr/bin/env python3
"""v5rs_raw_eval.py — validate the affine RAW front-end against gates RF-1..RF-8.

Adds a third domain regime, ``raw_frontend``, alongside the established
``raw`` (honest worst case) and ``domain_matched`` (per-window z-score,
EVALUATION ORACLE only) regimes of ``real_trace_ood``:

    sensor -> AffineFrontEnd.transform -> window -> resample(2000)
           -> batch_power_features(v2) -> FROZEN detector

The certified detector DEFAULTS to the artefact the live stack actually serves
(zerotrust_ai_v6, Workstream B cutover), re-pointed from v5 in Workstream C2.2:
RF gates that certify an undeployed model certify nothing. ``--model`` selects
any known frozen artefact, so the 2026-07-20 v5 evidence stays reproducible:

    python vlsi/sca/v5rs_raw_eval.py                                 # v6 (served)
    python vlsi/sca/v5rs_raw_eval.py --model models/trained/zerotrust_ai_v5.h5

The front-end constants come from vlsi/reports/frontend_calibration.json, built
from BENIGN calibration runs (run01-03) that are DISJOINT from the evaluation
runs used here (run06/08/11/20) — gate RF-6.

REAL vs SYNTHETIC labelling (per project-patent-research-goal):
  * benign substrate + RO counts        = REAL SILICON.
  * superimposed DPA leakage (cohort 2) = SYNTHETIC training leakage on a REAL
                                          substrate (cross-domain recall).

EVALUATE-ONLY: no weights are ever touched (md5 verified before AND after).
Run from repo root.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from models.robustness.evaluate_ood import ATTACK_CLASSES, Predictor  # noqa: E402
from models.robustness import real_trace_ood as rto                   # noqa: E402
from models.training_data.generate_dataset import batch_power_features  # noqa: E402
from vlsi.sca.raw_frontend import AffineFrontEnd, calibrate           # noqa: E402
from vlsi.sca.v5rs_bridge import WIN_LEN, WIN_STRIDE, window          # noqa: E402
from vlsi.sca.calibrate_frontend import (                             # noqa: E402
    CALIB_ALLOWLIST, EVAL_RUNS, FACTOR3, load_strobed,
)

CALIB = ROOT / "vlsi" / "reports" / "frontend_calibration.json"
OUT = ROOT / "vlsi" / "reports" / "v5rs_raw_frontend.json"
OUT_TXT = OUT.with_suffix(".txt")

# Frozen artefacts this harness knows how to verify. The DEFAULT is the model
# the live stack actually serves (Workstream B cutover: ZT_MODEL_VERSION=v6),
# re-pointed from v5 in Workstream C2.2 — the RF gates below are meaningless if
# they certify a model that is not deployed. v5 stays selectable via --model so
# the 2026-07-20 evidence remains reproducible rather than overwritten.
FROZEN_MD5 = {
    "zerotrust_ai_v5": "ed267812f9e67ba38bb8923175a4759e",
    "zerotrust_ai_v6": "9379447d2f3aad9d366f64db994389df",
}
DEFAULT_MODEL = ROOT / "models" / "trained" / "zerotrust_ai_v6.h5"
MODEL = DEFAULT_MODEL              # rebound by main() when --model is passed
MODEL_MD5 = FROZEN_MD5[DEFAULT_MODEL.stem]
SEED = 20260720
WANT_NA = ATTACK_CLASSES.index("NO_ATTACK")
WANT_DPA = ATTACK_CLASSES.index("DPA")


BRIDGE_REPORT = ROOT / "vlsi" / "reports" / "v5rs_realsilicon.json"
# md5 of the committed V5-RS report. RF-7 (do-not-regress): re-running the
# bridge WITHOUT --frontend must reproduce this file byte-for-byte, verified on
# the six TRACKED benign captures that produced it. (The bridge globs run*.csv,
# so any later untracked capture changes the window count — a data change, not a
# code regression; such captures are excluded from this work on both sides.)
BRIDGE_REPORT_MD5 = "0dddd6e588a360cbd3e4a67326fd18a1"


def model_md5() -> str:
    return hashlib.md5(MODEL.read_bytes()).hexdigest()


def bridge_md5() -> str:
    return hashlib.md5(BRIDGE_REPORT.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- #
# Stage 1 unit tests on the front-end itself
# --------------------------------------------------------------------------- #
def unit_tests(fe: AffineFrontEnd) -> dict:
    rng = np.random.default_rng(0)
    x = rng.normal(2860.0, 2.0, (32, 128))

    # shape preservation: affine => Pearson r == 1 per window
    xt = fe.transform(x)
    r = np.array([np.corrcoef(x[i], xt[i].astype(np.float64))[0, 1]
                  for i in range(x.shape[0])])
    shape_ok = bool(np.all(np.abs(r - 1.0) < 1e-9))

    # moments land on the reference domain
    moments_ok = bool(abs(float(xt.mean()) - fe.ref_mean) < 0.2)

    # sd_floor guard: a degenerate (near-constant) benign calibration must not
    # produce an exploding gain
    flat, _ = calibrate(np.full(4096, 2860.0), fe.ref_mean, fe.ref_std, 0.5)
    floor_ok = bool(flat.sd_eff == 0.5 and np.isfinite(flat.transform(x)).all())

    # float64 path: sub-LSB structure survives the large-DC subtraction
    fine = np.full((1, 128), 2860.0)
    fine[0, ::2] += 1e-3
    ft = fe.transform(fine).astype(np.float64)
    f64_ok = bool(ft.std() > 0)

    # drift flag fires on offset, never alters the transform
    drift = fe.drift_flags(x + 100.0)
    drift_ok = bool(drift.all() and not fe.drift_flags(x).any()
                    and np.allclose(fe.transform(x), xt))

    # determinism of the map
    det_ok = bool(np.array_equal(fe.transform(x), fe.transform(x)))

    tests = {"shape_preserving_pearson_r1": shape_ok, "moments_match_ref": moments_ok,
             "sd_floor_guard": floor_ok, "float64_sub_lsb_path": f64_ok,
             "drift_flag_non_adaptive": drift_ok, "transform_deterministic": det_ok,
             "min_pearson_r": round(float(r.min()), 12)}
    tests["all_pass"] = all(v for k, v in tests.items() if isinstance(v, bool))
    return tests


# --------------------------------------------------------------------------- #
# regime evaluation
# --------------------------------------------------------------------------- #
def load_eval_sequences() -> dict[str, list[np.ndarray]]:
    """Per-phase strobed sequences from the HELD-OUT evaluation runs only."""
    seqs = {"all": [], "masked": []}
    for name in EVAL_RUNS:
        p = FACTOR3 / name
        if not p.exists():
            raise SystemExit(f"missing declared evaluation run: {p}")
        with open(p, newline="") as fh:
            rows = [r for r in csv.DictReader(fh) if r.get("dbg_strobe") == "1"]
        samp = np.array([int(r["dbg_sample[15:0]"]) for r in rows], dtype=np.float64)
        ph = np.array([int(r["dbg_phase"]) for r in rows], dtype=np.int64)
        seqs["all"].append(samp)
        seqs["masked"].append(samp[ph == 1])
    return seqs


def frontend_cohorts(fe: AffineFrontEnd, raw_windows: np.ndarray) -> dict:
    """Front-end FIRST (native length), then resample -> deployment order.

    Affine and linear interpolation commute, so this matches the domain-matched
    pipeline's geometry while reflecting real sensor ordering.
    """
    benign = rto.resample_to(fe.transform(raw_windows), rto.TRACE_LEN)
    dpa = rto.superimpose_dpa(benign, np.random.default_rng(SEED + 1))
    return {"NO_ATTACK": benign, "DPA": dpa}


def eval_frontend_regime(pred, fe: AffineFrontEnd, raw_windows: np.ndarray) -> dict:
    cohs = frontend_cohorts(fe, raw_windows)
    want = {"NO_ATTACK": WANT_NA, "DPA": WANT_DPA}
    block = {}
    for cohort, batch in cohs.items():
        feats = batch_power_features(batch, pred.feature_version)
        block[cohort] = rto._cohort_metrics(pred, feats, want[cohort], cohort)
    flags = fe.drift_flags(raw_windows)
    block["calib_drift"] = {
        "n_windows": int(flags.size),
        "n_flagged": int(flags.sum()),
        "flagged_rate": round(float(flags.mean()), 4),
        "note": "advisory only — never alters the transform",
    }
    return block


def switching_fp(pred, fe: AffineFrontEnd, raw_masked: np.ndarray) -> dict:
    benign = rto.resample_to(fe.transform(raw_masked), rto.TRACE_LEN)
    y = pred.distribution(batch_power_features(benign, pred.feature_version))["class_ids"]
    spec = float(np.mean(y == WANT_NA))
    return {"n": int(len(y)), "specificity_no_attack": round(spec, 4),
            "false_positive_rate": round(1.0 - spec, 4),
            "pred_fractions": {ATTACK_CLASSES[c]: round(float(np.mean(y == c)), 4)
                               for c in range(len(ATTACK_CLASSES)) if int((y == c).sum())}}


def _select_model(argv=None) -> None:
    """Bind MODEL/MODEL_MD5/OUT from --model. Default: the served v6 artefact."""
    global MODEL, MODEL_MD5, OUT, OUT_TXT
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", metavar="MODEL.h5", default=None,
                    help=f"frozen artefact to certify (default: "
                         f"{DEFAULT_MODEL.name}; known: {sorted(FROZEN_MD5)})")
    args = ap.parse_args(argv)
    p = DEFAULT_MODEL if args.model is None else Path(args.model)
    if not p.is_absolute():
        p = ROOT / p
    if p.stem not in FROZEN_MD5:
        raise SystemExit(f"unknown artefact {p.stem!r}; known: {sorted(FROZEN_MD5)}")
    MODEL, MODEL_MD5 = p, FROZEN_MD5[p.stem]
    # v5 keeps the legacy report name (the committed 2026-07-20 evidence);
    # every other artefact writes its own file, so no run can ever clobber
    # another model's evidence.
    if p.stem != "zerotrust_ai_v5":
        OUT = OUT.with_name(f"v5rs_raw_frontend_{p.stem}.json")
        OUT_TXT = OUT.with_suffix(".txt")


def main() -> None:
    md5_before = model_md5()
    if md5_before != MODEL_MD5:
        raise SystemExit(f"RF-1 FAIL: model md5 {md5_before} != frozen {MODEL_MD5}")

    calib_doc = json.loads(CALIB.read_text())
    fe = AffineFrontEnd.from_calibration_file(CALIB)
    pred = Predictor(str(MODEL))

    seqs = load_eval_sequences()
    raw_all = window(seqs["all"])
    raw_masked = window(seqs["masked"])

    ut = unit_tests(fe)
    ref_battery = rto.battery(pred, raw_all, seed=SEED)   # raw + domain_matched
    fe_block = eval_frontend_regime(pred, fe, raw_all)
    sw_fe = switching_fp(pred, fe, raw_masked)

    # RF-5: recompute the whole front-end regime from the same calibration file
    # and require bit-identical metrics (nothing here is seeded from wall clock).
    rf5 = json.dumps(eval_frontend_regime(pred, fe, raw_all), sort_keys=True) == \
        json.dumps(fe_block, sort_keys=True)

    # --- RF-8 sd_floor sensitivity sweep ---------------------------------- #
    sweep = {}
    for floor in (0.25, 0.5, 1.0):
        f2 = AffineFrontEnd(fe.mu_dev, fe.sd_dev, floor, fe.ref_mean, fe.ref_std, fe.drift_k)
        b = eval_frontend_regime(pred, f2, raw_all)
        sweep[str(floor)] = {
            "sd_eff": f2.sd_eff,
            "benign_fp": b["NO_ATTACK"]["false_positive_rate"],
            "dpa_any_attack_recall": b["DPA"]["any_attack_recall"],
            "switching_fp": switching_fp(pred, f2, raw_masked)["false_positive_rate"],
        }
    floor_inactive = all(v["sd_eff"] == fe.sd_eff for v in sweep.values())

    md5_after = model_md5()
    fp = fe_block["NO_ATTACK"]["false_positive_rate"]
    rec = fe_block["DPA"]["any_attack_recall"]
    swfp = sw_fe["false_positive_rate"]
    disjoint = not (set(CALIB_ALLOWLIST) & set(EVAL_RUNS))

    gates = {
        "RF-1_model_md5_unchanged": md5_before == MODEL_MD5 == md5_after,
        "RF-2_frontend_benign_fp_le_2pct": fp <= 0.02,
        "RF-3_frontend_dpa_recall_ge_0.98": rec >= 0.98,
        "RF-4_frontend_switching_fp_zero": swfp == 0.0,
        "RF-5_determinism": rf5,
        "RF-6_calib_eval_disjoint": disjoint,
        "RF-7_bridge_untouched_default_path": bridge_md5() == BRIDGE_REPORT_MD5,
        "RF-8_sd_floor_sweep": all(v["benign_fp"] <= 0.02 and v["dpa_any_attack_recall"] >= 0.98
                                   and v["switching_fp"] == 0.0 for v in sweep.values()),
        "unit_tests_all_pass": ut["all_pass"],
    }

    report = {
        "phase": "V5-RS RAW amplitude/offset fix — affine normalization front-end",
        "model": MODEL.stem,
        "model_md5_before": md5_before, "model_md5_after": md5_after,
        "data_provenance": "REAL SILICON benign substrate (Nexys A7-50T "
                           "power_proxy_sensor SIM_MODE=0, factor3_runs held-out "
                           "evaluation runs); DPA cohort = SYNTHETIC training "
                           "leakage superimposed on REAL substrate (cross-domain "
                           "recall). Front-end calibrated on DISJOINT benign runs.",
        "front_end": {
            **fe.meta(),
            "description": "deterministic, benign-calibrated, attack-blind affine "
                           "sensor calibration — NOT model adaptation, retraining, "
                           "or attack-aware preprocessing",
            "calibration_file": "vlsi/reports/frontend_calibration.json",
        },
        "split": {"calibration_runs": CALIB_ALLOWLIST, "evaluation_runs": EVAL_RUNS,
                  "disjoint": disjoint, "note": calib_doc["split_note"]},
        "bridge": {"win_len": WIN_LEN, "win_stride": WIN_STRIDE,
                   "resample_len": rto.TRACE_LEN,
                   "feature_version": pred.feature_version,
                   "n_windows_all": int(raw_all.shape[0]),
                   "n_windows_masked": int(raw_masked.shape[0]),
                   "order": "sensor -> affine front-end -> window -> resample -> features"},
        "unit_tests": ut,
        "regimes": {
            "raw": ref_battery["regimes"]["raw"],
            "domain_matched": ref_battery["regimes"]["domain_matched"],
            "raw_frontend": fe_block,
        },
        "regime_notes": {
            "raw": "PRE-FIX honest worst case: real device scale untouched.",
            "domain_matched": "per-window z-score — EVALUATION ORACLE only, not "
                              "deployable (normalizes amplitude evidence away).",
            "raw_frontend": "DEPLOYABLE claim: fixed affine front-end on raw counts.",
        },
        "switching_stress_masked_phase": {
            "raw_frontend": sw_fe,
            "note": "masked phase = extra LFSR/XOR switching (silicon VRIPPLE "
                    "analogue); expect NO false alarms.",
        },
        "sd_floor_sweep": sweep,
        "sd_floor_note": ("sd_dev=%.4f LSB exceeds every candidate floor, so the "
                          "floor is INACTIVE here and all three settings are "
                          "numerically identical; the guard matters only for a "
                          "degenerate (near-constant) calibration capture."
                          % fe.sd_dev) if floor_inactive else "floor active in sweep",
        "limitations": [
            "Recall validated for SYNTHETIC training-DPA leakage superimposed on a "
            "REAL substrate; native real attack captures remain future silicon work.",
            "Calibration/evaluation split is a held-out split of existing benign "
            "runs, not a fresh dedicated calibration campaign (needs human BTNU press).",
        ],
        "gates": gates,
        "headline": {"frontend_benign_fp": fp, "frontend_dpa_any_attack_recall": rec,
                     "frontend_switching_fp": swfp,
                     "prefix_raw_benign_fp": ref_battery["regimes"]["raw"]["NO_ATTACK"]["false_positive_rate"],
                     "domain_matched_benign_fp": ref_battery["regimes"]["domain_matched"]["NO_ATTACK"]["false_positive_rate"]},
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        "V5-RS RAW amplitude/offset fix — affine normalization front-end",
        f"model {MODEL.stem} FROZEN md5 {md5_after} (unchanged)",
        f"front-end: x' = (x - {fe.mu_dev:.4f}) * {fe.gain:.6f} + {fe.ref_mean:.4f}",
        f"calibration runs {CALIB_ALLOWLIST} | evaluation runs {EVAL_RUNS} (disjoint={disjoint})",
        "",
        f"benign FP   raw(pre-fix)={report['headline']['prefix_raw_benign_fp']}  "
        f"domain_matched(oracle)={report['headline']['domain_matched_benign_fp']}  "
        f"raw_frontend(deployable)={fp}",
        f"DPA any-attack recall (raw_frontend) = {rec}",
        f"switching-stress FP   (raw_frontend) = {swfp}",
        "",
        "GATES:",
        *[f"  {k}: {'PASS' if v else ('n/a' if v is None else 'FAIL')}" for k, v in gates.items()],
    ]
    OUT_TXT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n[v5rs-raw] saved -> {OUT}")


if __name__ == "__main__":
    _select_model()
    main()

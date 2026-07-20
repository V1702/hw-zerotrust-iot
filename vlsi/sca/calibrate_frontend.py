#!/usr/bin/env python3
"""calibrate_frontend.py — one-time BENIGN calibration campaign for the affine
RAW front-end (RAW_AMPLITUDE_OFFSET_FIX_PLAN.md §5).

Pools strobed dbg_sample[15:0] values from the DECLARED benign calibration runs
only, estimates (mu_dev, sd_dev) robustly, freezes the pinned synthetic benign
reference moments, and writes vlsi/reports/frontend_calibration.json.

Attack-blindness is enforced structurally: any input file not on CALIB_ALLOWLIST
is refused, and the JSON records the exact file list with md5s. Evaluation runs
are recorded too, purely so the disjointness gate (RF-6) can be asserted.

Run from repo root:  python vlsi/sca/calibrate_frontend.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from vlsi.sca.raw_frontend import (  # noqa: E402
    DRIFT_K_DEFAULT, REF_SEED, SD_FLOOR_DEFAULT, calibrate,
    synthetic_reference_moments,
)

FACTOR3 = ROOT / "vlsi" / "reports" / "factor3_runs"
OUT = ROOT / "vlsi" / "reports" / "frontend_calibration.json"

# Benign-only allowlist. NOTHING outside this list may enter calibration.
# Both lists are restricted to the six TRACKED, documented V5-RS benign captures
# (the corpus behind vlsi/reports/v5rs_realsilicon.json). Any later untracked
# capture of undocumented provenance is deliberately excluded from both sides.
CALIB_ALLOWLIST = ["run01.csv", "run02.csv", "run03.csv"]
# Held out for evaluation (never used here) — recorded for the RF-6 assertion.
EVAL_RUNS = ["run06.csv", "run08.csv", "run11.csv"]


def md5(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest()


def load_strobed(path: Path) -> np.ndarray:
    """Strobed per-encryption RO counts from one real ILA capture (float64)."""
    with open(path, newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("dbg_strobe") == "1"]
    return np.array([int(r["dbg_sample[15:0]"]) for r in rows], dtype=np.float64)


def main() -> None:
    assert not (set(CALIB_ALLOWLIST) & set(EVAL_RUNS)), "RF-6: calib/eval overlap"

    files, per_run, pooled = [], {}, []
    for name in CALIB_ALLOWLIST:
        p = FACTOR3 / name
        if not p.exists():
            raise SystemExit(f"missing declared calibration run: {p}")
        x = load_strobed(p)
        pooled.append(x)
        per_run[name] = {"n": int(x.size), "mean": round(float(x.mean()), 4),
                         "median": float(np.median(x)), "std": round(float(x.std()), 4)}
        files.append({"file": f"factor3_runs/{name}", "md5": md5(p), "n_strobes": int(x.size)})
        print(f"[calib] {name}: n={x.size} mean={x.mean():.4f} std={x.std():.4f}")

    x = np.concatenate(pooled)
    ref_mean, ref_std = synthetic_reference_moments(REF_SEED)
    fe, checks = calibrate(x, ref_mean, ref_std, SD_FLOOR_DEFAULT, DRIFT_K_DEFAULT)

    run_means = [v["mean"] for v in per_run.values()]
    dc_spread = float(max(run_means) - min(run_means))
    drift_thr = fe.drift_k * fe.sd_eff

    print(f"\n[calib] estimator cross-checks: {json.dumps(checks, indent=2)}")
    print(f"[calib] mu_dev={fe.mu_dev:.4f} sd_dev={fe.sd_dev:.4f} "
          f"sd_eff={fe.sd_eff:.4f} gain={fe.gain:.6f}")
    print(f"[calib] ref (pinned seed {REF_SEED}): mean={ref_mean:.4f} std={ref_std:.4f}")
    print(f"[calib] run-to-run DC spread={dc_spread:.4f} LSB vs drift threshold "
          f"{drift_thr:.4f} LSB -> {'OK' if dc_spread < drift_thr else 'TOO CLOSE'}")

    doc = {
        "artifact": "affine RAW normalization front-end calibration",
        "board_serial": "Digilent 210292B578F2A (Nexys A7-50T, xc7a50t-1csg324)",
        "provenance": "REAL SILICON benign-only — on-chip power_proxy_sensor "
                      "SIM_MODE=0 (N_RO=16 RO edge counter), AES running, no "
                      "attack stimulus. NO attack traces enter calibration.",
        "split_note": "held-out-split fallback per plan §5.1: existing benign "
                      "factor3 runs split into disjoint CALIBRATION and "
                      "EVALUATION sets (no fresh campaign — new stimulus needs "
                      "a human BTNU press). Labelled as such for the paper.",
        "calib_runs": files,
        "eval_runs_heldout": [f"factor3_runs/{n}" for n in EVAL_RUNS],
        "per_run_stats": per_run,
        "run_to_run_dc_spread_lsb": round(dc_spread, 4),
        "drift_threshold_lsb": round(drift_thr, 4),
        "n_samples": int(x.size),
        "mu_dev": fe.mu_dev,
        "sd_dev": fe.sd_dev,
        "sd_eff": fe.sd_eff,
        "sd_floor": fe.sd_floor,
        "gain": fe.gain,
        "drift_k": fe.drift_k,
        "ref_mean": ref_mean,
        "ref_std": ref_std,
        "ref_seed": REF_SEED,
        "estimator_crosschecks": checks,
        "method": "median/MAD affine — deterministic, benign-calibrated, attack-blind",
        "target_model": "zerotrust_ai_v5 (FROZEN, md5 ed267812f9e67ba38bb8923175a4759e)",
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    print(f"\n[calib] saved -> {OUT}")


if __name__ == "__main__":
    main()

"""RAW front-end calibration for the hl_cap_top bitstream (R1 fix round, item 3).

    python vlsi/hostlink/host/calibrate_hlcap.py vlsi/reports/r1_hlcap_calib

The front-end is a per-board (and, as measured here, per-PLACEMENT) affine
calibration: hl_cap_top's ring oscillators sit ~98 LSB below v84_ila's
(DC 2761.5 vs 2859.0), so v84's calibration cannot be reused (boards.yaml:
"applying one board's calibration to a different board ... inverts the defect").

Same procedure and the same `calibrate()` as vlsi/sca/calibrate_frontend.py,
on THREE benign captures taken for calibration only. The R1 benign GATE uses
other captures, taken after this calibration is committed; none of them may
enter here, and the JSON records the exact files with md5s.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from vlsi.sca.calibrate_frontend import load_strobed  # noqa: E402
from vlsi.sca.raw_frontend import (  # noqa: E402
    DRIFT_K_DEFAULT, REF_SEED, SD_FLOOR_DEFAULT, calibrate, synthetic_reference_moments)

OUT = ROOT / "vlsi" / "reports" / "frontend_calibration_hlcap.json"


def main(calib_dir: Path) -> None:
    calib_dir = calib_dir.resolve()
    caps = sorted(calib_dir.glob("run*.csv"))
    if len(caps) != 3:
        raise SystemExit(f"expected exactly 3 calibration captures in {calib_dir}, got {len(caps)}")
    session = json.loads((calib_dir / "session.json").read_text())
    files, per_run, pooled = [], {}, []
    for p in caps:
        x = load_strobed(p)
        pooled.append(x)
        per_run[p.name] = {"n": int(x.size), "mean": round(float(x.mean()), 4),
                           "median": float(np.median(x)), "std": round(float(x.std()), 4)}
        files.append({"file": str(p.relative_to(ROOT)).replace("\\", "/"),
                      "md5": hashlib.md5(p.read_bytes()).hexdigest(), "n_strobes": int(x.size)})
    x = np.concatenate(pooled)
    ref_mean, ref_std = synthetic_reference_moments(REF_SEED)
    fe, checks = calibrate(x, ref_mean, ref_std, SD_FLOOR_DEFAULT, DRIFT_K_DEFAULT)
    run_means = [v["mean"] for v in per_run.values()]
    doc = {
        "artifact": "affine RAW normalization front-end calibration",
        "board_serial": "Digilent 210292B578F2A (Nexys A7-50T), bitstream hl_cap_top",
        "bitstream_sha256": session["bitstream_sha256"],
        "provenance": "REAL SILICON benign-only, captured over the UART host link "
                      "(hl_cap_top: v84 aggressor + capture BRAM). NO attack traces.",
        "split_note": "calibration-only captures; the R1 benign gate uses disjoint "
                      "captures taken after this file was committed",
        "calib_runs": files,
        "per_run_stats": per_run,
        "run_to_run_dc_spread_lsb": round(float(max(run_means) - min(run_means)), 4),
        "drift_threshold_lsb": round(fe.drift_k * fe.sd_eff, 4),
        "n_samples": int(x.size),
        "mu_dev": fe.mu_dev, "sd_dev": fe.sd_dev, "sd_eff": fe.sd_eff,
        "sd_floor": fe.sd_floor, "gain": fe.gain, "drift_k": fe.drift_k,
        "ref_mean": ref_mean, "ref_std": ref_std, "ref_seed": REF_SEED,
        "estimator_crosschecks": checks,
        "method": "median/MAD affine — deterministic, benign-calibrated, attack-blind "
                  "(vlsi/sca/raw_frontend.calibrate, same defaults as the v84 calibration)",
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    OUT.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    print(f"mu_dev={fe.mu_dev:.4f} sd_dev={fe.sd_dev:.4f} gain={fe.gain:.6f} -> {OUT}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))

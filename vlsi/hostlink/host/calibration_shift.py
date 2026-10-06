"""DC shift between the two bitstreams' calibration sets on board 210292B578F2A.

    python vlsi/hostlink/host/calibration_shift.py

Reads the n=3 calibration captures of each (serial, bitstream) pair -- exactly
the files named in each calibration JSON's ``calib_runs`` -- and reports per-run
and pooled median / MAD, and the hl_cap_top - v84_ila shift with its spread
(all 3 x 3 pairwise differences of per-run medians). As an independent check on
captures that entered NEITHER calibration, it also reports the same shift
between v84's held-out runs and the 40 fresh R1 benign captures.
Writes vlsi/reports/calibration_shift_hlcap_v84.json.
"""
from __future__ import annotations

import json
import sys
from itertools import product
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from vlsi.sca.calibrate_frontend import load_strobed  # noqa: E402

REPORTS = ROOT / "vlsi" / "reports"
OUT = REPORTS / "calibration_shift_hlcap_v84.json"
MAD_TO_SD = 1.4826


def _resolve(rel: str) -> Path:
    p = Path(rel)
    for cand in (ROOT / p, REPORTS / p):
        if cand.exists():
            return cand
    raise FileNotFoundError(rel)


def _stats(x: np.ndarray) -> dict:
    med = float(np.median(x))
    mad = float(np.median(np.abs(x - med)))
    return {"n": int(x.size), "median": med, "mad": mad,
            "mad_scaled": round(mad * MAD_TO_SD, 4), "mean": round(float(x.mean()), 4)}


def _set(files: list[Path]) -> dict:
    per = {f.name: _stats(load_strobed(f)) for f in files}
    pooled = _stats(np.concatenate([load_strobed(f) for f in files]))
    meds = [v["median"] for v in per.values()]
    return {"files": [str(f.relative_to(ROOT)).replace("\\", "/") for f in files],
            "per_run": per, "pooled": pooled,
            "per_run_median_range": [min(meds), max(meds)]}


def _shift(a: dict, b: dict) -> dict:
    diffs = [mb - ma for ma, mb in product(
        [v["median"] for v in a["per_run"].values()],
        [v["median"] for v in b["per_run"].values()])]
    return {"pooled_median_shift": b["pooled"]["median"] - a["pooled"]["median"],
            "pairwise_per_run_median_shift": {
                "n_pairs": len(diffs), "min": min(diffs), "max": max(diffs),
                "mean": round(float(np.mean(diffs)), 4),
                "sd": round(float(np.std(diffs, ddof=1)), 4) if len(diffs) > 1 else None}}


def main() -> int:
    v84_doc = json.loads((REPORTS / "frontend_calibration.json").read_text(encoding="utf-8"))
    hl_doc = json.loads((REPORTS / "frontend_calibration_hlcap.json").read_text(encoding="utf-8"))
    v84 = _set([_resolve(r["file"]) for r in v84_doc["calib_runs"]])
    hl = _set([_resolve(r["file"]) for r in hl_doc["calib_runs"]])
    held = [_resolve(r["file"] if isinstance(r, dict) else r)
            for r in v84_doc.get("eval_runs_heldout", [])]
    fresh = sorted((REPORTS / "r1_fresh_benign").glob("run*.csv"))
    out = {
        "board_serial": "210292B578F2A",
        "units": "RO edge counts (LSB), strobed samples",
        "v84_ila": {"bitstream_sha256": "f0e5d376bc0b0e2c4f207f7f15540b728ad4d3eef99d55907311ad015556e10e",
                    "calibration_mu_dev": v84_doc["mu_dev"], "calibration_set": v84},
        "hl_cap_top": {"bitstream_sha256": hl_doc["bitstream_sha256"],
                       "calibration_mu_dev": hl_doc["mu_dev"], "calibration_set": hl},
        "shift_hlcap_minus_v84_calibration_sets": _shift(v84, hl),
    }
    if held and fresh:
        hs, fs = _set(held), _set(fresh)
        out["independent_check_not_in_either_calibration"] = {
            "v84_heldout": {"files": hs["files"], "pooled": hs["pooled"],
                            "per_run_median_range": hs["per_run_median_range"]},
            "hlcap_r1_fresh_benign": {"n_captures": len(fresh), "pooled": fs["pooled"],
                                      "per_run_median_range": fs["per_run_median_range"]},
            "shift": _shift(hs, fs)}
    OUT.write_text(json.dumps(out, indent=2), encoding="utf-8")
    s = out["shift_hlcap_minus_v84_calibration_sets"]
    print(f"v84 pooled median {v84['pooled']['median']} MAD {v84['pooled']['mad']}; "
          f"hlcap pooled median {hl['pooled']['median']} MAD {hl['pooled']['mad']}; "
          f"shift {s['pooled_median_shift']} (pairwise {s['pairwise_per_run_median_shift']})")
    if "independent_check_not_in_either_calibration" in out:
        print("independent:", out["independent_check_not_in_either_calibration"]["shift"])
    return 0


if __name__ == "__main__":
    sys.exit(main())

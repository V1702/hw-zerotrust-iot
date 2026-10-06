#!/usr/bin/env python3
"""STEP 1 / Phase A.2 + A.3 verification — real-trace OOD & unseen-attack eval.

Reproducible entry point (fixed seeds). Runs the OOD/unseen-attack evaluation of
``zerotrust_ai_v1`` and asserts the HARNESS is sound:

  * real traces loaded (a real ASCAD/ChipWhisperer batch, or a local ``--traces``),
  * both batteries present with well-formed metrics in [0,1],
  * the batch scoring path is FAITHFUL to the deployed single-trace ``predict``
    (identical argmax — same tiled InferenceEngine path attacked in A.1),
  * report + PNGs written.

IMPORTANT: exits non-zero ONLY on a harness failure. It does NOT fail because v1
turns out cross-domain fragile or blind to zero-days — measuring that IS the point
of Phase A. Those numbers are the deliverable and feed Phase B (harden -> v2). This
script modifies no shipped file (evaluate-only).
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

REPORT = Path("models/robustness/reports/robustness_v1_ood.json")
REQUIRED_TOP = ["real_trace_ood", "unseen_attacks", "versions"]


def _engine_faithful() -> tuple[bool, float]:
    """predict_batch argmax must equal single predict argmax (deployed path)."""
    from models.robustness.art_wrapper import make_eval_set
    from core.ai_defense.inference_engine import InferenceEngine
    X, _ = make_eval_set(per_class=8)                 # small mixed feature set
    X = X[:40].astype(np.float32)
    eng = InferenceEngine("models/trained/zerotrust_ai_v1.h5", use_tflite=False)
    eng.load_model()
    batch = np.array([p.class_id for p in eng.predict_batch(X, batch_size=16)])
    single = np.array([eng.predict(x).class_id for x in X])
    agree = float(np.mean(batch == single))
    return agree >= 0.999, agree


def _wellformed(report) -> tuple[bool, list]:
    bad = []
    def chk(path, v):
        if v is None:
            return
        if not (0.0 - 1e-9 <= float(v) <= 1.0 + 1e-9):
            bad.append(f"{path}={v}")
    rt = report.get("real_trace_ood", {}).get("regimes", {})
    for reg, block in rt.items():
        for coh, m in block.items():
            for k in ("specificity", "false_positive_rate", "exact_class_recall",
                      "any_attack_recall", "missed_as_no_attack_rate",
                      "mean_confidence", "ece_vs_want_class"):
                if k in m:
                    chk(f"{reg}/{coh}/{k}", m[k])
    for name, m in report.get("unseen_attacks", {}).get("per_attack", {}).items():
        for k in ("open_set_recall", "missed_as_no_attack_rate",
                  "confidently_no_attack_rate", "mean_confidence"):
            chk(f"unseen/{name}/{k}", m.get(k))
    return (len(bad) == 0), bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--traces", default=None,
                    help="local real-trace file (.h5/.npy/.npz); default auto-download")
    args = ap.parse_args()

    from models.robustness.evaluate_ood import run
    try:
        report = run(traces=args.traces)              # fixed default seed
    except FileNotFoundError as exc:
        from models.robustness.fetch_real_traces import MANUAL_INSTRUCTIONS
        print(f"FAIL: no real traces available ({exc})")
        print(MANUAL_INSTRUCTIONS)
        return 1

    checks, ok = {}, True

    missing = [k for k in REQUIRED_TOP if k not in report]
    checks["all_batteries_present"] = {"status": "PASS" if not missing else "FAIL",
                                       "missing": missing}
    ok &= not missing

    n_real = report.get("real_trace_ood", {}).get("meta", {}).get("n_real_traces", 0)
    checks["real_traces_loaded"] = {"status": "PASS" if n_real >= 100 else "FAIL",
                                    "n_real_traces": n_real, "expected": ">=100"}
    ok &= n_real >= 100

    faithful, agree = _engine_faithful()
    checks["batch_faithful_to_single"] = {"status": "PASS" if faithful else "FAIL",
                                          "agreement": round(agree, 4), "expected": ">=0.999"}
    ok &= faithful

    wf, bad = _wellformed(report)
    checks["metrics_wellformed"] = {"status": "PASS" if wf else "FAIL",
                                    "out_of_range": bad}
    ok &= wf

    checks["report_written"] = {"status": "PASS" if REPORT.exists() else "FAIL",
                                "path": str(REPORT)}
    ok &= REPORT.exists()

    verdict = {"harness_status": "PASS" if ok else "FAIL", "checks": checks}
    Path("verify_ml_ood_result.json").write_text(
        json.dumps({**verdict, "report_ref": str(REPORT)}, indent=2), encoding="utf-8")

    print("\n" + json.dumps(verdict, indent=2))
    print("\n--- KEY FINDINGS (the deliverable; not pass/fail) ---")
    try:
        dm = report["real_trace_ood"]["regimes"]["domain_matched"]
        raw = report["real_trace_ood"]["regimes"]["raw"]
        print(f"  real-silicon FP rate (RAW benign)      : "
              f"{raw['NO_ATTACK']['false_positive_rate']}  "
              f"(specificity {raw['NO_ATTACK']['specificity']})")
        print(f"  real-silicon FP rate (DOMAIN-MATCHED)  : "
              f"{dm['NO_ATTACK']['false_positive_rate']}  "
              f"(specificity {dm['NO_ATTACK']['specificity']})")
        print(f"  DPA cross-domain recall (RAW)          : "
              f"{raw['DPA']['any_attack_recall']}  (exact DPA {raw['DPA']['exact_class_recall']})")
        print(f"  DPA cross-domain recall (DOMAIN-MATCHED): "
              f"{dm['DPA']['any_attack_recall']}  (exact DPA {dm['DPA']['exact_class_recall']})")
        print(f"  real-silicon ECE (DOMAIN-MATCHED benign): {dm['NO_ATTACK']['ece_vs_want_class']}")
        ua = report["unseen_attacks"]
        print(f"  unseen-attack mean open-set recall     : {ua['mean_open_set_recall']}  "
              f"(worst: {ua['worst_attack']} "
              f"{ua['per_attack'][ua['worst_attack']]['open_set_recall']})")
    except (KeyError, TypeError) as exc:
        print(f"  (finding summary unavailable: {exc})")

    print("\nHARNESS " + ("PASS — evaluation reproducible; findings recorded for Phase B."
                          if ok else "FAIL — see checks above."))
    return 0 if ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

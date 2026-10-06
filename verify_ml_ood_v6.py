#!/usr/bin/env python3
"""Verification entry point for zerotrust_ai_v6 OOD & novel attack evaluation.

Runs the OOD/unseen-attack evaluation of zerotrust_ai_v6 and asserts:
  * real traces loaded (ASCAD dataset),
  * all batteries present with well-formed metrics in [0,1],
  * batch scoring path is faithful to single-trace predict (deployed path),
  * report + result JSON written.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

REPORT = Path("models/robustness/reports/robustness_v6_ood.json")
REQUIRED_TOP = ["real_trace_ood", "unseen_attacks", "versions"]


def _engine_faithful() -> tuple[bool, float]:
    """predict_batch argmax must equal single predict argmax on v6 deployed engine."""
    from models.robustness.art_wrapper import make_eval_set
    from core.ai_defense.inference_engine import InferenceEngine
    X, _ = make_eval_set(per_class=8)
    # v6 expects feature_version=2 (88-dim)
    from models.training_data.generate_dataset import batch_power_features, gen_normal
    rng = np.random.default_rng(42)
    raw = gen_normal(40, 2000, rng)
    X = batch_power_features(raw, feature_version=2)

    eng = InferenceEngine("models/trained/zerotrust_ai_v6.h5", use_tflite=False)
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
            for k in (
                "specificity",
                "false_positive_rate",
                "exact_class_recall",
                "any_attack_recall",
                "missed_as_no_attack_rate",
                "mean_confidence",
                "ece_vs_want_class",
            ):
                if k in m:
                    chk(f"{reg}/{coh}/{k}", m[k])

    for name, m in report.get("unseen_attacks", {}).get("per_attack", {}).items():
        for k in (
            "open_set_recall",
            "unknown_head_rate",
            "missed_as_no_attack_rate",
            "confidently_no_attack_rate",
            "mean_confidence",
        ):
            chk(f"unseen/{name}/{k}", m.get(k))

    return (len(bad) == 0), bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--traces", default=None)
    args = ap.parse_args()

    from models.robustness.evaluate_ood_v6 import run_v6_eval

    try:
        report = run_v6_eval(traces=args.traces)
    except FileNotFoundError as exc:
        print(f"FAIL: no real traces available ({exc})")
        return 1

    checks, ok = {}, True

    missing = [k for k in REQUIRED_TOP if k not in report]
    checks["all_batteries_present"] = {
        "status": "PASS" if not missing else "FAIL",
        "missing": missing,
    }
    ok &= not missing

    n_real = report.get("real_trace_ood", {}).get("meta", {}).get("n_real_traces", 0)
    checks["real_traces_loaded"] = {
        "status": "PASS" if n_real >= 100 else "FAIL",
        "n_real_traces": n_real,
        "expected": ">=100",
    }
    ok &= n_real >= 100

    faithful, agree = _engine_faithful()
    checks["batch_faithful_to_single"] = {
        "status": "PASS" if faithful else "FAIL",
        "agreement": round(agree, 4),
        "expected": ">=0.999",
    }
    ok &= faithful

    wf, bad = _wellformed(report)
    checks["metrics_wellformed"] = {
        "status": "PASS" if wf else "FAIL",
        "out_of_range": bad,
    }
    ok &= wf

    checks["report_written"] = {
        "status": "PASS" if REPORT.exists() else "FAIL",
        "path": str(REPORT),
    }
    ok &= REPORT.exists()

    verdict = {"harness_status": "PASS" if ok else "FAIL", "checks": checks}
    Path("verify_ml_ood_v6_result.json").write_text(
        json.dumps({**verdict, "report_ref": str(REPORT)}, indent=2), encoding="utf-8"
    )

    print("\n" + json.dumps(verdict, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

#!/usr/bin/env python3
"""STEP 1 / Phase A.4 verification — deployment-readiness metric suite.

Reproducible entry point (fixed seeds). Runs the full readiness evaluation of
``zerotrust_ai_v1`` and asserts the HARNESS is sound: all batteries present, metrics
well-formed, at least one REAL ASCAD dataset scored, report + plots written.

Exits non-zero ONLY on a harness failure — NOT because v1 has weak classes / low
noise robustness / real-domain gaps. Those numbers are the deliverable: they become
the Phase-B (v2 hardening) training punch-list. Modifies no shipped file.

NOTE: the LIVE deployment-path checks (gateway -> DB -> inference -> action trigger)
and the 11/11 verify_phase12 regression require Docker (docker compose up). They are
intentionally OUT OF SCOPE here and run separately once the stack is up.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

REPORT = Path("models/robustness/reports/deployment_readiness_v1.json")
REQUIRED = ["closed_set_classification", "decision_mode_sweep", "threshold_sweep",
            "real_world_misalignment", "operating_conditions", "latency_throughput",
            "weakness_map", "versions"]


def _wellformed(report) -> tuple[bool, list]:
    bad = []
    cs = report.get("closed_set_classification", {})
    for k in ("single_trace_accuracy", "macro_f1", "weighted_f1"):
        v = cs.get(k)
        if v is None or not (0 <= v <= 1):
            bad.append(f"closed_set/{k}={v}")
    for cls, m in cs.get("per_class", {}).items():
        for k in ("precision", "recall", "f1"):
            if not (0 <= m[k] <= 1):
                bad.append(f"{cls}/{k}={m[k]}")
    return len(bad) == 0, bad


def _real_scored(report) -> tuple[bool, int]:
    ds = report.get("real_world_misalignment", {}).get("datasets", {})
    n = sum(1 for b in ds.values() if "regimes" in b)
    return n >= 1, n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-class", type=int, default=400)
    args = ap.parse_args()

    from models.robustness.deployment_readiness import run
    report = run(per_class=args.per_class)

    checks, ok = {}, True

    missing = [k for k in REQUIRED if k not in report]
    checks["all_batteries_present"] = {"status": "PASS" if not missing else "FAIL", "missing": missing}
    ok &= not missing

    wf, bad = _wellformed(report)
    checks["metrics_wellformed"] = {"status": "PASS" if wf else "FAIL", "out_of_range": bad}
    ok &= wf

    real_ok, n_real = _real_scored(report)
    checks["real_dataset_scored"] = {"status": "PASS" if real_ok else "FAIL",
                                     "n_real_datasets": n_real, "expected": ">=1"}
    ok &= real_ok

    checks["report_written"] = {"status": "PASS" if REPORT.exists() else "FAIL", "path": str(REPORT)}
    ok &= REPORT.exists()

    verdict = {"harness_status": "PASS" if ok else "FAIL", "checks": checks}
    Path("verify_deployment_readiness_result.json").write_text(
        json.dumps({**verdict, "report_ref": str(REPORT)}, indent=2), encoding="utf-8")

    print("\n" + json.dumps(verdict, indent=2))
    print("\n--- KEY DEPLOYMENT METRICS (deliverable; feeds Phase-B training) ---")
    try:
        cs = report["closed_set_classification"]
        print(f"  single-trace acc / macro-F1 / weighted-F1 : "
              f"{cs['single_trace_accuracy']} / {cs['macro_f1']} / {cs['weighted_f1']}")
        print(f"  attack-vs-benign ROC-AUC / PR-AUC         : "
              f"{cs['binary_attack_detection']['attack_roc_auc']} / "
              f"{cs['binary_attack_detection']['attack_pr_auc']}")
        print(f"  ROC-AUC ovr macro / calibration ECE       : "
              f"{cs['auc'].get('roc_auc_ovr_macro')} / {cs['calibration']['ece']}")
        worst = sorted(cs["per_class"].items(), key=lambda kv: kv[1]["recall"])[:3]
        print("  weakest classes (recall)                  : "
              + ", ".join(f"{c}={m['recall']}" for c, m in worst))
        op = report["threshold_sweep"]["recommended_max_f1"]
        print(f"  recommended op point (max-F1)             : thr={op['threshold']} "
              f"F1={op['f1']} TPR={op['tpr']} FPR={op['fpr']}")
        bag = report["decision_mode_sweep"]["bag_accuracy_by_N"]
        print(f"  bag-mode acc N=1 / N=10 / N=100           : "
              f"{bag.get('1')} / {bag.get('10')} / {bag.get('100')}")
        rw = report["real_world_misalignment"]["datasets"]
        for name, blk in rw.items():
            dm = blk.get("regimes", {}).get("domain_matched")
            if dm:
                print(f"  real {name:24s} (matched): benign_spec={dm['benign_specificity']} "
                      f"dpa_recall={dm['dpa_any_attack_recall']}")
        wl = report["weakness_map"]["phase_b_punch_list"]
        print(f"  Phase-B punch list                        : {len(wl)} items"
              + (f" (top: {wl[0]['area']} {wl[0]['metric']}={wl[0]['value']})" if wl else ""))
    except (KeyError, TypeError, IndexError) as exc:
        print(f"  (summary unavailable: {exc})")

    print("\nHARNESS " + ("PASS — readiness metrics complete & reproducible; feeds Phase-B."
                          if ok else "FAIL — see checks above."))
    return 0 if ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

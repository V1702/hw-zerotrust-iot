#!/usr/bin/env python3
"""STEP 1 / Phase A.1 verification — offline adversarial-robustness evaluation.

Reproducible entry point (fixed seeds, pinned deps). Runs the ART evaluation of
``zerotrust_ai_v1`` and asserts the HARNESS is sound:

  * ART importable and evaluation completes,
  * report artifact written with every required metric key present,
  * the wrapper is a FAITHFUL surrogate of the deployed InferenceEngine
    (agreement == 1.0) and the bag-mode accuracy reproduces the ~0.998 claim.

IMPORTANT: this exits non-zero ONLY on a harness failure. It does NOT fail
because the model turns out to be adversarially fragile — measuring that fragility
is the entire point of Phase A. The fragility numbers are the deliverable and feed
Phase B (adversarial retrain -> v2). This script does not modify any shipped file.
"""
import json
import sys
from pathlib import Path

REPORT = Path("models/robustness/reports/robustness_v1_offline.json")
REQUIRED_TOP = [
    "baseline", "evasion_whitebox", "targeted_hide_as_no_attack",
    "min_perturbation_radius", "blackbox_hopskipjump",
    "calibration_under_attack", "sliding_window_holding", "versions",
]


def main() -> int:
    try:
        import art  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: IBM ART not importable ({exc}); pip install -r requirements-dev.txt")
        return 1

    from models.robustness.evaluate_robustness import run
    report = run()  # fixed default seed -> reproducible

    checks, ok = {}, True

    missing = [k for k in REQUIRED_TOP if k not in report]
    checks["all_batteries_present"] = {"status": "PASS" if not missing else "FAIL",
                                       "missing": missing}
    ok &= not missing

    base = report.get("baseline", {})
    agree = base.get("wrapper_vs_engine_agreement", 0.0)
    checks["wrapper_faithful_to_engine"] = {
        "status": "PASS" if agree >= 0.999 else "FAIL",
        "agreement": agree, "expected": ">=0.999"}
    ok &= agree >= 0.999

    bag = base.get("bag_mode_accuracy_100iid", 0.0)
    checks["bag_mode_reproduces_claim"] = {
        "status": "PASS" if bag >= 0.98 else "FAIL",
        "bag_mode_accuracy": bag, "expected": ">=0.98 (headline 0.998)"}
    ok &= bag >= 0.98

    # sanity: the eps sweep actually swept and produced monotone-ish evasion
    sweep = report.get("evasion_whitebox", {}).get("pgd", {})
    checks["eps_sweep_ran"] = {"status": "PASS" if len(sweep) >= 3 else "FAIL",
                               "n_eps": len(sweep)}
    ok &= len(sweep) >= 3

    checks["report_written"] = {"status": "PASS" if REPORT.exists() else "FAIL",
                                "path": str(REPORT)}
    ok &= REPORT.exists()

    verdict = {"harness_status": "PASS" if ok else "FAIL", "checks": checks}
    Path("verify_ml_robustness_result.json").write_text(
        json.dumps({**verdict, "report_ref": str(REPORT)}, indent=2), encoding="utf-8")

    print("\n" + json.dumps(verdict, indent=2))
    print("\n--- KEY FINDINGS (the deliverable; not pass/fail) ---")
    print(f"  single-trace clean acc     : {base.get('single_trace_accuracy')}")
    print(f"  bag-mode acc (100 iid)     : {bag}")
    print(f"  PGD eps=0.1 evasion success: "
          f"{report['evasion_whitebox']['pgd'].get('0.1', {}).get('evasion_success_rate')}")
    print(f"  PGD eps=0.1 FN->NO_ATTACK  : "
          f"{report['evasion_whitebox']['pgd'].get('0.1', {}).get('fn_under_attack')}")
    tgt = report["targeted_hide_as_no_attack"]
    print(f"  targeted hide-as-NO_ATTACK : {tgt.get('hidden_as_no_attack_rate')} "
          f"(eps={tgt.get('eps')})")
    df = report["min_perturbation_radius"]["deepfool"]
    print(f"  DeepFool median L2 radius  : {df.get('median_L2_radius')} "
          f"(success {df.get('evasion_success_rate')})")
    hsj = report["blackbox_hopskipjump"]
    print(f"  HopSkipJump evasion success: {hsj.get('evasion_success_rate')}")
    sw = report["sliding_window_holding"]
    print(f"  campaign detected under atk: {sw.get('campaign_detected_under_attack')} "
          f"(adv alerts {sw.get('adv_burst_alerts')}/{sw.get('burst')})")

    if ok:
        print("\nHARNESS PASS — evaluation reproducible; findings recorded for Phase B.")
    else:
        print("\nHARNESS FAIL — see checks above.")
    return 0 if ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

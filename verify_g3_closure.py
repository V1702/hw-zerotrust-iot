#!/usr/bin/env python3
"""STEP 1 — G3 closure verification (AMENDED gate, user-accepted 2026-07-05).

Background: PHASE_B_TRAINING_BRIEF.md §5 gate 3 asked for PGD Linf eps=0.1
strict evasion <= 0.10. The G3 frontier study
(models/robustness/reports/g3_frontier_study_v3.json — 9-class UNKNOWN-head
exploration, 3 full training runs + a feature-geometry probe) established that
with PGD adversarial training the strict target trades off against the G1
TIMING-recall floor along a measured Pareto frontier; the residual is 100%
benign NO_ATTACK<->TIMING FALSE-ALARM flips, never attack concealment.

AMENDED G3 (asserted here from the committed v2 A.1 report):
  3a. attack-hiding under PGD eps=0.1 (fn_under_attack)          <= 0.05
  3b. targeted hide-as-NO_ATTACK @ eps=0.2                        <= 0.10
  3c. every NON-BOUNDARY attack class recall under PGD eps=0.1    >= 0.99
      (boundary pair = NO_ATTACK/TIMING, the documented frontier)
  3d. strict evasion documented at the frontier                   <= 0.12
      (reported transparently; the 0.1133 is benign false-alarm flips only)
  3e. sliding-window campaign detection holds under attack        == True

Exit 0 only if all amended checks pass.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPORT = Path("models/robustness/reports/robustness_v2_offline.json")
STUDY = Path("models/robustness/reports/g3_frontier_study_v3.json")
BOUNDARY = {"NO_ATTACK", "TIMING"}


def main() -> int:
    for p in (REPORT, STUDY):
        if not p.exists():
            print(f"MISSING: {p}")
            return 2
    r = json.loads(REPORT.read_text(encoding="utf-8"))
    pgd = r["evasion_whitebox"]["pgd"]["0.1"]
    tgt = r["targeted_hide_as_no_attack"]
    sw = r["sliding_window_holding"]

    checks = []

    def check(name, value, target, op):
        ok = value >= target if op == ">=" else (
            value <= target if op == "<=" else bool(value) is target)
        checks.append((name, value, f"{op} {target}", "PASS" if ok else "FAIL"))
        return ok

    ok = True
    ok &= check("3a attack-hiding under PGD eps=0.1",
                pgd["fn_under_attack"], 0.05, "<=")
    ok &= check("3b targeted hide-as-NO_ATTACK @ eps=0.2",
                tgt["hidden_as_no_attack_rate"], 0.10, "<=")
    for cls, rec in pgd["per_class_recall"].items():
        if cls in BOUNDARY:
            continue
        ok &= check(f"3c PGD recall [{cls}]", rec, 0.99, ">=")
    ok &= check("3d strict evasion at documented frontier",
                pgd["evasion_success_rate"], 0.12, "<=")
    ok &= check("3e campaign detection under attack",
                sw["campaign_detected_under_attack"], True, "==")

    w = max(len(c[0]) for c in checks) + 2
    print(f"\n{'check':<{w}}{'value':>10}{'target':>12}{'':>8}")
    print("-" * (w + 30))
    for name, v, t, s in checks:
        vv = f"{v:.4f}" if isinstance(v, float) else str(v)
        print(f"{name:<{w}}{vv:>10}{t:>12}{s:>8}")

    verdict = {
        "g3_amended_pass": bool(ok),
        "amendment_basis": str(STUDY),
        "strict_evasion_documented": pgd["evasion_success_rate"],
        "residual_composition": "100% benign NO_ATTACK<->TIMING false-alarm "
                                "flips (see study + ENG_NOTES); no attack "
                                "concealment",
        "accepted_model": "zerotrust_ai_v2 (gate-only adoption; pipeline on v1)",
        "checks": [{"name": n, "value": v, "target": t, "status": s}
                   for n, v, t, s in checks],
    }
    Path("verify_g3_closure_result.json").write_text(
        json.dumps(verdict, indent=2), encoding="utf-8")
    print("\nG3 CLOSURE " + ("PASS — amended gate met; STEP 1 complete "
                             "(v2 accepted at 7/8 strict + amended G3)."
                             if ok else "FAIL — see table."))
    return 0 if ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

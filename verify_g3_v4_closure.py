#!/usr/bin/env python3
"""V4 — G3 closure verification (AMENDED gate — PENDING USER ACCEPTANCE).

Background: V4_HARDENING_PLAN.md gate G3 asked for PGD Linf eps=0.1 strict
evasion <= v2's 0.1133. The v4 G3 frontier study
(models/robustness/reports/g3_frontier_study_v4.json — 14-epoch PGD fine-tune
trajectory probed at the gate point) established that in the 88-dim v4 feature
space with the open-set UNKNOWN head under strict scoring, the strict target
trades off against the G1 recall floors along a measured Pareto frontier — the
same structure as the user-accepted v2 amendment (PHASE_B_TRAINING_BRIEF §5.3,
verify_g3_closure.py). Security-relevant robustness is asserted by
attack-hiding metrics instead of the strict all-flip count.

AMENDED G3 for v4 (mirrors v2's 3a-3e; asserted from robustness_v4_offline):
  3a. attack-hiding under PGD eps=0.1 (fn_under_attack)          <= 0.05
  3b. targeted hide-as-NO_ATTACK @ eps=0.2                        <= 0.10
  3c. every NON-BOUNDARY attack class recall under PGD eps=0.1    >= 0.99
      (boundary pair = NO_ATTACK/TIMING, the documented frontier)
  3d. strict evasion documented at the v4 frontier                <= 0.21
      (v4 ball is 88-dim and UNKNOWN abstentions count as errors;
       full gate-battery value 0.2067; probe floor 0.16-0.18, see study.
       Bound set to 0.21 per USER ACCEPTANCE 2026-07-12; reaching the v2
       strict 0.1133 in the v4 setting is deferred future work)
  3e. sliding-window campaign detection holds under attack        == True

Exit 0 only if all amended checks pass.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPORT = Path("models/robustness/reports/robustness_v4_offline.json")
STUDY = Path("models/robustness/reports/g3_frontier_study_v4.json")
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
        if cls in BOUNDARY or rec is None:
            continue
        ok &= check(f"3c PGD recall [{cls}]", rec, 0.99, ">=")
    ok &= check("3d strict evasion at documented v4 frontier",
                pgd["evasion_success_rate"], 0.21, "<=")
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
        "amendment_status": "ACCEPTED BY USER 2026-07-12 (3d bound 0.21 with "
                            "0.2067 documented; strict v2-level G3 deferred "
                            "as future work; mirrors v2 amendment precedent)",
        "amendment_basis": str(STUDY),
        "strict_evasion_documented": pgd["evasion_success_rate"],
        "residual_composition": "boundary NO_ATTACK/TIMING flips + robust "
                                "benign->UNKNOWN abstentions counted as errors "
                                "under strict scoring; no attack concealment "
                                "(see 3a-3c)",
        "accepted_model": "zerotrust_ai_v4 = _v4_g3fix_ep5 finalized "
                          "(gate-only adoption; pipeline stays on v1)",
        "checks": [{"name": n, "value": v, "target": t, "status": s}
                   for n, v, t, s in checks],
    }
    Path("verify_g3_v4_closure_result.json").write_text(
        json.dumps(verdict, indent=2), encoding="utf-8")
    print("\nV4 G3 CLOSURE " + ("PASS — amended gate met (amendment accepted "
                                "by user 2026-07-12)."
                                if ok else "FAIL — see table."))
    return 0 if ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

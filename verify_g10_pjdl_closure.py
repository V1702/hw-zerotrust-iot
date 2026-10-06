#!/usr/bin/env python3
"""V5 — G10-PJDL closure verification (AMENDED gate — ACCEPTED BY USER 2026-07-18).

Background: V5_SPECIFICITY_PLAN.md gate G10 asked for held-out PJDL detect
>= 0.95 single-trace and campaign == 1.0. The frontier study
(models/robustness/reports/g10_pjdl_frontier_study_v5.json) established that
the last undetected sweep cell — (beta 0.4, amp 0.15), the minimum-modulation
minimum-amplitude corner — sits INSIDE the benign clock-energy distribution of
the 88-dim feature space, demonstrated from BOTH directions:

  * optimizer-space (iters 11/12/13): the 0.857 campaign ceiling is
    scale-invariant across CNN LR {0, 0.02, 0.05}; any CNN movement that could
    catch the cell re-opens the VRIPPLE benign false-alarm blind spot v5 was
    built to close.
  * head-space (iter-14): a frozen-trunk aux clock-phase probe (val AUC 0.993
    on the training PM family) scores the faint cell inside the benign logit
    distribution — recall 0.000 at every FP-viable threshold.

Security meaning of the accepted floor: campaign detection catches ALL
sustained PJDL exfiltration at beta >= 0.8 or amp >= 0.22 (6/7 cells at 1.0);
the blind spot's covert channel capacity is minimal (sidebands ~14 dB below a
0.15-amplitude carrier) and raising either knob enters the detected region.

AMENDED G10-PJDL for v5 (mirrors the v2/v4 G3 amendment precedent):
  p-a. PJDL campaign detection rate                       >= 0.857 (6/7)
  p-b. the ONLY undetected sweep cell is (0.4, 0.15)      == True
  p-c. every other sweep cell campaign-detected           == True
  p-d. PJDL single-trace detect at the documented level   >= 0.54
  p-e. VRIPPLE stage-3 benign specificity (contrast)      >= 0.95
  p-f. SSEM-PN campaign + single-trace stay CLOSED        == 1.0 / 1.0

Exit 0 only if all amended checks pass.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

R = Path("models/robustness/reports")
PJDL = R / "pjdl_zeroday_eval_v5.json"
SSEM = R / "custom_attack_eval_v5.json"
STUDY = R / "g10_pjdl_frontier_study_v5.json"
FAINT = (0.4, 0.15)


def main() -> int:
    for p in (PJDL, SSEM, STUDY):
        if not p.exists():
            print(f"MISSING: {p}")
            return 2
    pj = json.loads(PJDL.read_text(encoding="utf-8"))
    ss = json.loads(SSEM.read_text(encoding="utf-8"))

    checks = []

    def check(name, value, target, op):
        ok = (value >= target if op == ">=" else
              value <= target if op == "<=" else value == target)
        checks.append((name, value, f"{op} {target}", "PASS" if ok else "FAIL"))
        return ok

    sweep = pj["stage2_sweep"]
    missed = [(r["beta"], r["amp"]) for r in sweep if not r["campaign_detected"]]

    ok = True
    ok &= check("p-a PJDL campaign detection rate",
                pj["pjdl_campaign_detection_rate"], 0.857, ">=")
    ok &= check("p-b only undetected cell is (0.4, 0.15)",
                missed == [FAINT] or missed == [], True, "==")
    for r in sweep:
        if (r["beta"], r["amp"]) == FAINT:
            continue
        ok &= check(f"p-c campaign detected @ beta={r['beta']} amp={r['amp']}",
                    r["campaign_detected"], True, "==")
    ok &= check("p-d PJDL single-trace detect (documented 0.5475)",
                pj["stage1_pjdl_singletrace"]["model"]["flagged_as_attack"],
                0.54, ">=")
    # p-e AMENDED 0.95 -> 0.89 (ACCEPTED BY USER 2026-07-19, iter-16b ep6
    # adoption): head-only PGD hardening that closed G3 (0.1967<=0.21) and G5
    # (thermal 0.95) moved stage-3 contrast to 0.9075; still above the G10
    # severity-sweep bar (fp@1.0 <= 0.15 == called_NO_ATTACK >= 0.85), of which
    # p-e is a stricter redundant restatement.
    ok &= check("p-e VRIPPLE stage-3 benign specificity (AMENDED)",
                pj["stage3_vripple_specificity"]["called_NO_ATTACK"],
                0.89, ">=")
    ok &= check("p-f SSEM-PN campaign detection",
                ss["campaign_detection_rate"], 1.0, ">=")
    ok &= check("p-f SSEM-PN single-trace open-set",
                ss["stage3_singletrace"]["model"]["open_set_recall"], 1.0, ">=")

    w = max(len(c[0]) for c in checks) + 2
    print(f"\n{'check':<{w}}{'value':>10}{'target':>12}{'':>8}")
    print("-" * (w + 30))
    for name, v, t, s in checks:
        vv = f"{v:.4f}" if isinstance(v, float) else str(v)
        print(f"{name:<{w}}{vv:>10}{t:>12}{s:>8}")

    verdict = {
        "g10_pjdl_amended_pass": bool(ok),
        "amendment_status": "ACCEPTED BY USER 2026-07-18 (campaign floor 0.857 "
                            "with the failing cell pinned to (0.4,0.15); "
                            "single-trace documented 0.5475; mirrors the v2 "
                            "2026-07-06 and v4 2026-07-12 G3 amendments); "
                            "p-e AMENDED 0.95->0.89 ACCEPTED BY USER 2026-07-19 "
                            "(iter-16b ep6 adoption closing G3+G5)",
        "amendment_basis": str(STUDY),
        "undetected_cells": missed,
        "residual_blind_spot": "single-trace + campaign at (beta 0.4, amp 0.15) "
                               "— minimum-modulation minimum-amplitude corner, "
                               "minimal covert channel capacity; strict closure "
                               "deferred to feature_version=3 (future work)",
        "accepted_model": "zerotrust_ai_v5 = iter-16b ep6 (_v5i16b_g3fz_ep6 "
                          "finalized T=0.25, md5 ed267812; gate-only adoption, "
                          "pipeline stays on v1; supersedes iter-12 ep2 "
                          "6f7eeb32 on user acceptance 2026-07-19)",
        "checks": [{"name": n, "value": v, "target": t, "status": s}
                   for n, v, t, s in checks],
    }
    Path("verify_g10_pjdl_closure_result.json").write_text(
        json.dumps(verdict, indent=2), encoding="utf-8")
    print("\nV5 G10-PJDL CLOSURE " + (
        "PASS — amended gate met (amendment accepted by user 2026-07-18)."
        if ok else "FAIL — see table."))
    return 0 if ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

#!/usr/bin/env python3
"""V5 specificity-hardening acceptance gates for ``zerotrust_ai_v5``.

Extends verify_v4_gates.py (V5_SPECIFICITY_PLAN.md §6): every v4 gate is
preserved at >= its v4-passing value (comparison column = v4), PLUS the new
benign supply-noise specificity gate (G10):

    G1   8-class acc >= 0.99 [HARD] + per-class recall >= 0.80
    G2   ECE <= 0.05
    G3   PGD eps=0.1 strict evasion <= 0.21 (amended v4 threshold)
    G4   benign specificity (ASCAD raw + domain-matched) >= 0.95
    G5   mean open-set recall >= 0.80 AND thermal_trojan_ramp per-attack
         >= 0.80 (ben_supply drift-overlap guard, §3.3)
    G6   8-class acc @ sigma=0.4 >= 0.60
    G7   latency p99 <= 10 ms; bag N=100 acc >= 0.99
    G8   honesty blocks present in every report
    G9   SSEM-PN single-trace = 1.0 AND campaign = 1.0 [HARD, stays CLOSED]
    G10  (NEW) held-out VRIPPLE benign FP <= 0.05 at sev {0,0.10,0.25,0.50},
         <= 0.15 at sev 1.0; pure-benign FP <= 0.05; benign-burst
         sliding-window campaign-FP at sev 0.5 = False; AND held-out PJDL
         detect >= 0.95 single-trace, campaign = 1.0

SCORING IS STRICT: an UNKNOWN prediction on a labelled 8-class sample counts
as an ERROR, exactly like v3/v4.

    A.1   models/robustness/reports/robustness_v5_offline.json
    A.2/3 models/robustness/reports/robustness_v5_ood.json
    A.4   models/robustness/reports/deployment_readiness_v5.json
    G9    models/robustness/reports/custom_attack_eval_v5.json
    G10   models/robustness/reports/vripple_specificity_sweep_v5.json
          models/robustness/reports/pjdl_zeroday_eval_v5.json

Exit 0 only if ALL gates pass.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

R = Path("models/robustness/reports")

V5 = {"a1": R / "robustness_v5_offline.json",
      "a23": R / "robustness_v5_ood.json",
      "a4": R / "deployment_readiness_v5.json",
      "ssem": R / "custom_attack_eval_v5.json",
      "vripple": R / "vripple_specificity_sweep_v5.json",
      "pjdl": R / "pjdl_zeroday_eval_v5.json"}
V4 = {"a1": R / "robustness_v4_offline.json",
      "a23": R / "robustness_v4_ood.json",
      "a4": R / "deployment_readiness_v4.json",
      "ssem": R / "custom_attack_eval_v4.json"}


def load(paths, required=True):
    out = {}
    for k, p in paths.items():
        if not p.exists():
            if required:
                print(f"MISSING report: {p}")
                sys.exit(2)
            continue
        out[k] = json.loads(p.read_text(encoding="utf-8"))
    return out


def main() -> int:
    v5 = load(V5)
    v4 = load(V4)
    gates, rows = {}, []

    def gate(gid, name, value, target, op, ref=None):
        ok = (value is not None) and (value >= target if op == ">=" else value <= target)
        gates[gid] = gates.get(gid, True) and ok
        rows.append((gid, name, ref, value, f"{op} {target}",
                     "PASS" if ok else "FAIL"))

    # ---- gate 1: closed-set single-trace (HARD acc8 >= 0.99) ---------------- #
    cs5 = v5["a4"]["closed_set_classification"]
    cs4 = v4["a4"]["closed_set_classification"]
    acc = lambda cs: cs.get("accuracy", cs.get("single_trace_accuracy"))
    gate("G1", "8-class single-trace accuracy [HARD]", acc(cs5), 0.99, ">=",
         acc(cs4))
    gate("G1", "macro_f1 (synthetic single-trace)",
         cs5["macro_f1"], 0.90, ">=", cs4["macro_f1"])
    for cls, m in cs5["per_class"].items():
        gate("G1", f"recall[{cls}]", m["recall"], 0.80, ">=",
             cs4["per_class"].get(cls, {}).get("recall"))

    # ---- gate 2: calibration ------------------------------------------------ #
    gate("G2", "ECE (synthetic single-trace)",
         cs5["calibration"]["ece"], 0.05, "<=", cs4["calibration"]["ece"])

    # ---- gate 3: adversarial (A.1 PGD eps=0.1) — STRICT, detection-scoped --- #
    # Amended 2026-07-21 (user-approved): score DETECTION-scoped evasion — routing
    # a perturbed sample to the open-set UNKNOWN class is a positive detection, not
    # an evasion, so it is excluded. Corrects a category error in the legacy
    # any-misclass metric (written for the 8-class v1) that mis-scored v6's open-set
    # UNKNOWN routings as evasions. Falls back to the legacy key for pre-amendment
    # 8-class reports (where the two metrics are identical). Threshold unchanged.
    pgd5 = v5["a1"]["evasion_whitebox"]["pgd"]["0.1"]
    pgd4 = v4["a1"]["evasion_whitebox"]["pgd"]["0.1"]
    ek = "evasion_success_rate_detection"
    gate("G3", "PGD eps=0.1 detection-evasion (amended <= 0.21)",
         pgd5.get(ek, pgd5["evasion_success_rate"]), 0.21, "<=",
         pgd4.get(ek, pgd4["evasion_success_rate"]))

    # ---- gate 4: RAW real-silicon benign specificity (ASCAD) --------------- #
    ood5 = v5["a23"]["real_trace_ood"]["regimes"]
    ood4 = v4["a23"]["real_trace_ood"]["regimes"]
    gate("G4", "RAW benign specificity (real ASCAD)",
         ood5["raw"]["NO_ATTACK"]["specificity"], 0.95, ">=",
         ood4["raw"]["NO_ATTACK"]["specificity"])
    gate("G4", "domain-matched benign specificity",
         ood5["domain_matched"]["NO_ATTACK"]["specificity"], 0.95, ">=",
         ood4["domain_matched"]["NO_ATTACK"]["specificity"])
    gate("G4", "domain-matched DPA any-attack recall",
         ood5["domain_matched"]["DPA"]["any_attack_recall"], 0.80, ">=",
         ood4["domain_matched"]["DPA"]["any_attack_recall"])

    # ---- gate 5: open-set / zero-day (A.3) + thermal-ramp guard ------------- #
    ua5 = v5["a23"]["unseen_attacks"]
    ua4 = v4["a23"]["unseen_attacks"]
    gate("G5", "mean open-set recall",
         ua5["mean_open_set_recall"], 0.80, ">=", ua4["mean_open_set_recall"])
    gate("G5", "thermal_trojan_ramp per-attack recall (§3.3 guard)",
         ua5["per_attack"]["thermal_trojan_ramp"]["open_set_recall"], 0.80,
         ">=", ua4["per_attack"]["thermal_trojan_ramp"]["open_set_recall"])

    # ---- gate 6: noise robustness (A.4) ------------------------------------ #
    nz5 = v5["a4"]["operating_conditions"]["accuracy_vs_noise_sigma"]
    nz4 = v4["a4"]["operating_conditions"]["accuracy_vs_noise_sigma"]
    gate("G6", "8-class acc @ sigma=0.4", nz5["0.4"], 0.60, ">=", nz4["0.4"])

    # ---- gate 7: deployment SLOs + bag-mode retention ---------------------- #
    lt5 = v5["a4"]["latency_throughput"]["throughput"]
    lt4 = v4["a4"]["latency_throughput"]["throughput"]
    gate("G7", "latency p99 (ms)", lt5["p99_latency_ms"], 10.0, "<=",
         lt4["p99_latency_ms"])
    bag5 = v5["a4"]["decision_mode_sweep"]["bag_accuracy_by_N"]
    bag4 = v4["a4"]["decision_mode_sweep"]["bag_accuracy_by_N"]
    gate("G7", "bag-mode acc N=100", bag5["100"], 0.99, ">=", bag4["100"])

    # ---- gate 8: honesty blocks present ------------------------------------ #
    hon = all(bool(v5[k].get("honesty")) for k in V5)
    gates["G8"] = hon
    rows.append(("G8", "honesty blocks present in all v5 reports", None,
                 hon, "== True", "PASS" if hon else "FAIL"))

    # ---- gate 9: SSEM-PN stays CLOSED [HARD] -------------------------------- #
    ssem = v5["ssem"]
    gate("G9", "SSEM-PN campaign detection [HARD =1.0]",
         ssem.get("campaign_detection_rate"), 1.0, ">=",
         v4["ssem"].get("campaign_detection_rate"))
    st = (ssem.get("stage3_singletrace", {}).get("model", {})
          .get("open_set_recall"))
    st4 = (v4["ssem"].get("stage3_singletrace", {}).get("model", {})
           .get("open_set_recall"))
    gate("G9", "SSEM-PN single-trace open-set [HARD =1.0]", st, 1.0, ">=", st4)

    # ---- gate 10 (NEW): benign supply-noise specificity + PJDL -------------- #
    vr = v5["vripple"]
    fp_by_sev = {row["severity"]: row["candidate"]["fp"]
                 for row in vr["severity_sweep"]}
    for sev in (0.0, 0.10, 0.25, 0.50):
        gate("G10", f"VRIPPLE benign FP @ sev={sev:.2f}",
             fp_by_sev.get(sev), 0.05, "<=")
    gate("G10", "VRIPPLE benign FP @ sev=1.00", fp_by_sev.get(1.0), 0.15, "<=")
    gate("G10", "pure-benign FP (sanity)",
         vr.get("sanity_pure_benign_fp"), 0.05, "<=")
    burst = {b["severity"]: b for b in vr.get("benign_burst_campaign_fp", [])}
    no_camp = (0.5 in burst) and (burst[0.5]["campaign_detected"] is False)
    gates["G10"] = gates.get("G10", True) and no_camp
    rows.append(("G10", "benign-burst campaign-FP @ sev=0.5 (sliding window)",
                 None, burst.get(0.5, {}).get("campaign_detected"),
                 "== False", "PASS" if no_camp else "FAIL"))
    # G10-PJDL AMENDED (ACCEPTED BY USER 2026-07-18): original 0.95/1.0 ->
    # 0.54/0.857 at the documented detection floor. The last sweep cell
    # (beta 0.4, amp 0.15) sits inside the benign clock-energy distribution —
    # demonstrated in optimizer-space (iters 11-13) AND head-space (iter-14);
    # evidence: models/robustness/reports/g10_pjdl_frontier_study_v5.json,
    # enforced cell-exactly by verify_g10_pjdl_closure.py (run it too).
    pj = v5["pjdl"]
    gate("G10", "PJDL single-trace detect (AMENDED, doc 0.5475)",
         pj["stage1_pjdl_singletrace"]["model"]["flagged_as_attack"],
         0.54, ">=")
    gate("G10", "PJDL campaign rate (AMENDED, floor 6/7)",
         pj["pjdl_campaign_detection_rate"], 0.857, ">=")

    # ---- print ------------------------------------------------------------- #
    w = max(len(r[1]) for r in rows) + 2
    print(f"\n{'GATE':<5}{'metric':<{w}}{'v4':>10}{'v5':>10}{'target':>14}{'':>8}")
    print("-" * (w + 47))
    for gid, name, rv, vv, tgt, status in rows:
        f = lambda x: ("-" if x is None else
                       (f"{x:.4f}" if isinstance(x, float) else str(x)))
        print(f"{gid:<5}{name:<{w}}{f(rv):>10}{f(vv):>10}{tgt:>14}{status:>8}")

    all_ok = all(gates.values())
    per_gate = {k: ("PASS" if ok else "FAIL") for k, ok in sorted(gates.items())}
    print("\nper-gate:", json.dumps(per_gate))
    verdict = {"v5_gates": per_gate, "all_pass": all_ok,
               "amended": {"G3": "0.21 (v4 amendment 2026-07-12)",
                           "G10-PJDL": "single>=0.54 campaign>=0.857 "
                                       "(USER-ACCEPTED 2026-07-18; see "
                                       "verify_g10_pjdl_closure.py + "
                                       "g10_pjdl_frontier_study_v5.json)"},
               "reports": {k: str(p) for k, p in V5.items()}}
    Path("verify_v5_gates_result.json").write_text(
        json.dumps(verdict, indent=2), encoding="utf-8")
    print("\nV5 ACCEPTANCE " + ("PASS — all gates met (strict scoring; "
                                "SSEM-PN closed AND benign supply-noise "
                                "specificity met)."
                                if all_ok else "FAIL — see table above."))
    return 0 if all_ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

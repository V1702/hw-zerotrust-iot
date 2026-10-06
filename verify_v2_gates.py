#!/usr/bin/env python3
"""STEP 1 / Phase B verification — §5 acceptance gates for ``zerotrust_ai_v2``.

Reads the v2 harness reports (produced by the SAME A.1-A.4 harnesses, same
EVAL_SEED 20260702, pointed at v2 via --model/--out) and asserts every
PHASE_B_TRAINING_BRIEF.md §5 gate numerically, printing a v1 -> v2 delta table.

    A.1  models/robustness/reports/robustness_v2_offline.json
    A.2/3 models/robustness/reports/robustness_v2_ood.json
    A.4  models/robustness/reports/deployment_readiness_v2.json

Exit 0 only if ALL gates pass. Gate operationalisations:
  * "thermal-ramp & voltage-sag detected" -> open-set recall >= 0.60 each
    (majority of traces flagged) on top of the mean >= 0.80.
  * "confidence on wrong preds materially reduced" -> v2 adversarial
    mean-confidence-on-wrong < v1's (from the A.1 calibration battery).
Gate 8 (honesty) is procedural: every report carries its ``honesty`` block and
labels data sources; this script checks the blocks exist.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

R = Path("models/robustness/reports")

V2 = {"a1": R / "robustness_v2_offline.json",
      "a23": R / "robustness_v2_ood.json",
      "a4": R / "deployment_readiness_v2.json"}
V1 = {"a1": R / "robustness_v1_offline.json",
      "a23": R / "robustness_v1_ood.json",
      "a4": R / "deployment_readiness_v1.json"}


def load(paths):
    out = {}
    for k, p in paths.items():
        if not p.exists():
            print(f"MISSING report: {p}")
            sys.exit(2)
        out[k] = json.loads(p.read_text(encoding="utf-8"))
    return out


def main() -> int:
    v2 = load(V2)
    v1 = load(V1)
    gates, rows = {}, []

    def gate(gid, name, value, target, op, v1_value=None):
        ok = (value is not None) and (value >= target if op == ">=" else value <= target)
        gates[gid] = gates.get(gid, True) and ok
        rows.append((gid, name, v1_value, value, f"{op} {target}",
                     "PASS" if ok else "FAIL"))

    # ---- gate 1: closed-set single-trace (A.4 closed_set battery) ----------- #
    cs2 = v2["a4"]["closed_set_classification"]
    cs1 = v1["a4"]["closed_set_classification"]
    gate("G1", "macro_f1 (synthetic single-trace)",
         cs2["macro_f1"], 0.90, ">=", cs1["macro_f1"])
    for cls, m in cs2["per_class"].items():
        gate("G1", f"recall[{cls}]", m["recall"], 0.80, ">=",
             cs1["per_class"][cls]["recall"])

    # ---- gate 2: calibration ------------------------------------------------ #
    gate("G2", "ECE (synthetic single-trace)",
         cs2["calibration"]["ece"], 0.05, "<=", cs1["calibration"]["ece"])
    cw2 = v2["a1"].get("calibration_under_attack", {}).get(
        "adv_mean_confidence_on_wrong")
    cw1 = v1["a1"].get("calibration_under_attack", {}).get(
        "adv_mean_confidence_on_wrong")
    if cw2 is not None and cw1 is not None:
        gate("G2", "adv mean-confidence-on-wrong (< v1)", cw2, cw1, "<=", cw1)

    # ---- gate 3: adversarial (A.1 PGD eps=0.1) ------------------------------ #
    pgd2 = v2["a1"]["evasion_whitebox"]["pgd"]["0.1"]
    pgd1 = v1["a1"]["evasion_whitebox"]["pgd"]["0.1"]
    gate("G3", "PGD eps=0.1 evasion (feature-space)",
         pgd2["evasion_success_rate"], 0.10, "<=", pgd1["evasion_success_rate"])
    gate("G3", "PGD eps=0.1 hidden-as-NO_ATTACK",
         pgd2["fn_under_attack"], 0.05, "<=", pgd1["fn_under_attack"])

    # ---- gate 4: RAW real-silicon benign specificity (ASCAD) ---------------- #
    ood2 = v2["a23"]["real_trace_ood"]["regimes"]
    ood1 = v1["a23"]["real_trace_ood"]["regimes"]
    gate("G4", "RAW benign specificity (real ASCAD, ood battery)",
         ood2["raw"]["NO_ATTACK"]["specificity"], 0.95, ">=",
         ood1["raw"]["NO_ATTACK"]["specificity"])
    for name, blk in v2["a4"]["real_world_misalignment"]["datasets"].items():
        raw = blk.get("regimes", {}).get("raw")
        if raw:
            raw1 = (v1["a4"]["real_world_misalignment"]["datasets"]
                    .get(name, {}).get("regimes", {}).get("raw", {}))
            gate("G4", f"RAW benign specificity ({name})",
                 raw["benign_specificity"], 0.95, ">=",
                 raw1.get("benign_specificity"))
    # keep the domain-matched story from regressing (v1: spec 1.0, recall 0.89)
    gate("G4", "domain-matched benign specificity (ood battery)",
         ood2["domain_matched"]["NO_ATTACK"]["specificity"], 0.95, ">=",
         ood1["domain_matched"]["NO_ATTACK"]["specificity"])
    gate("G4", "domain-matched DPA any-attack recall (ood battery)",
         ood2["domain_matched"]["DPA"]["any_attack_recall"], 0.80, ">=",
         ood1["domain_matched"]["DPA"]["any_attack_recall"])

    # ---- gate 5: open-set / zero-day (A.3) ----------------------------------- #
    ua2 = v2["a23"]["unseen_attacks"]
    ua1 = v1["a23"]["unseen_attacks"]
    gate("G5", "mean open-set recall",
         ua2["mean_open_set_recall"], 0.80, ">=", ua1["mean_open_set_recall"])
    for atk in ("thermal_trojan_ramp", "voltage_glitch_novel"):
        gate("G5", f"open-set recall [{atk}]",
             ua2["per_attack"][atk]["open_set_recall"], 0.60, ">=",
             ua1["per_attack"][atk]["open_set_recall"])

    # ---- gate 6: noise robustness (A.4) -------------------------------------- #
    nz2 = v2["a4"]["operating_conditions"]["accuracy_vs_noise_sigma"]
    nz1 = v1["a4"]["operating_conditions"]["accuracy_vs_noise_sigma"]
    gate("G6", "8-class acc @ sigma=0.4", nz2["0.4"], 0.60, ">=", nz1["0.4"])

    # ---- gate 7: deployment SLOs + bag-mode retention ------------------------ #
    lt2 = v2["a4"]["latency_throughput"]["throughput"]
    lt1 = v1["a4"]["latency_throughput"]["throughput"]
    gate("G7", "latency p99 (ms)", lt2["p99_latency_ms"], 10.0, "<=",
         lt1["p99_latency_ms"])
    bag2 = v2["a4"]["decision_mode_sweep"]["bag_accuracy_by_N"]
    bag1 = v1["a4"]["decision_mode_sweep"]["bag_accuracy_by_N"]
    gate("G7", "bag-mode acc N=100", bag2["100"], 0.99, ">=", bag1["100"])

    # ---- gate 8: honesty blocks present -------------------------------------- #
    hon = all(bool(v2[k].get("honesty")) for k in v2)
    gates["G8"] = hon
    rows.append(("G8", "honesty blocks present in all v2 reports", None,
                 hon, "== True", "PASS" if hon else "FAIL"))

    # ---- print ---------------------------------------------------------------- #
    w = max(len(r[1]) for r in rows) + 2
    print(f"\n{'GATE':<5}{'metric':<{w}}{'v1':>10}{'v2':>10}{'target':>12}{'':>8}")
    print("-" * (w + 45))
    for gid, name, v1v, v2v, tgt, status in rows:
        f = lambda x: ("-" if x is None else
                       (f"{x:.4f}" if isinstance(x, float) else str(x)))
        print(f"{gid:<5}{name:<{w}}{f(v1v):>10}{f(v2v):>10}{tgt:>12}{status:>8}")

    all_ok = all(gates.values())
    per_gate = {k: ("PASS" if ok else "FAIL") for k, ok in sorted(gates.items())}
    print("\nper-gate:", json.dumps(per_gate))
    verdict = {"v2_gates": per_gate, "all_pass": all_ok,
               "reports": {k: str(p) for k, p in V2.items()}}
    Path("verify_v2_gates_result.json").write_text(
        json.dumps(verdict, indent=2), encoding="utf-8")
    print("\nV2 ACCEPTANCE " + ("PASS — all §5 gates met; v2 ready to gate into "
                                "the pipeline (adoption is a separate step)."
                                if all_ok else "FAIL — see table above."))
    return 0 if all_ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

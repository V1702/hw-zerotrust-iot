#!/usr/bin/env python3
"""STEP 1 / G3-closure verification — §5 acceptance gates for ``zerotrust_ai_v3``.

Identical gate operationalisations to verify_v2_gates.py (same thresholds, same
A.1-A.4 harnesses at EVAL_SEED 20260702, pointed at v3 via --model/--out), with
the comparison column being v2. SCORING IS STRICT: v3's 9th open-set UNKNOWN
class is a buffer — an UNKNOWN prediction on a labelled 8-class sample counts
as an ERROR / EVASION exactly like any other wrong class (no metric re-scoping).
The UNKNOWN head earns its keep only by genuinely widening the benign<->TIMING
margin so PGD eps=0.1 cannot cross ANY boundary from the clean cores.

    A.1   models/robustness/reports/robustness_v3_offline.json
    A.2/3 models/robustness/reports/robustness_v3_ood.json
    A.4   models/robustness/reports/deployment_readiness_v3.json

Exit 0 only if ALL gates pass.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

R = Path("models/robustness/reports")

V3 = {"a1": R / "robustness_v3_offline.json",
      "a23": R / "robustness_v3_ood.json",
      "a4": R / "deployment_readiness_v3.json"}
V2 = {"a1": R / "robustness_v2_offline.json",
      "a23": R / "robustness_v2_ood.json",
      "a4": R / "deployment_readiness_v2.json"}


def load(paths):
    out = {}
    for k, p in paths.items():
        if not p.exists():
            print(f"MISSING report: {p}")
            sys.exit(2)
        out[k] = json.loads(p.read_text(encoding="utf-8"))
    return out


def main() -> int:
    v3 = load(V3)
    v2 = load(V2)
    gates, rows = {}, []

    def gate(gid, name, value, target, op, ref=None):
        ok = (value is not None) and (value >= target if op == ">=" else value <= target)
        gates[gid] = gates.get(gid, True) and ok
        rows.append((gid, name, ref, value, f"{op} {target}",
                     "PASS" if ok else "FAIL"))

    # ---- gate 1: closed-set single-trace (A.4 closed_set battery) ----------- #
    cs3 = v3["a4"]["closed_set_classification"]
    cs2 = v2["a4"]["closed_set_classification"]
    gate("G1", "macro_f1 (synthetic single-trace)",
         cs3["macro_f1"], 0.90, ">=", cs2["macro_f1"])
    for cls, m in cs3["per_class"].items():
        gate("G1", f"recall[{cls}]", m["recall"], 0.80, ">=",
             cs2["per_class"][cls]["recall"])

    # ---- gate 2: calibration ------------------------------------------------ #
    gate("G2", "ECE (synthetic single-trace)",
         cs3["calibration"]["ece"], 0.05, "<=", cs2["calibration"]["ece"])
    cw3 = v3["a1"].get("calibration_under_attack", {}).get(
        "adv_mean_confidence_on_wrong")
    cw2 = v2["a1"].get("calibration_under_attack", {}).get(
        "adv_mean_confidence_on_wrong")
    if cw3 is not None and cw2 is not None:
        gate("G2", "adv mean-confidence-on-wrong (< v2)", cw3, cw2, "<=", cw2)

    # ---- gate 3: adversarial (A.1 PGD eps=0.1) — STRICT ---------------------- #
    pgd3 = v3["a1"]["evasion_whitebox"]["pgd"]["0.1"]
    pgd2 = v2["a1"]["evasion_whitebox"]["pgd"]["0.1"]
    gate("G3", "PGD eps=0.1 evasion (strict, UNKNOWN counts as flip)",
         pgd3["evasion_success_rate"], 0.10, "<=", pgd2["evasion_success_rate"])
    gate("G3", "PGD eps=0.1 hidden-as-NO_ATTACK",
         pgd3["fn_under_attack"], 0.05, "<=", pgd2["fn_under_attack"])

    # ---- gate 4: RAW real-silicon benign specificity (ASCAD) ---------------- #
    ood3 = v3["a23"]["real_trace_ood"]["regimes"]
    ood2 = v2["a23"]["real_trace_ood"]["regimes"]
    gate("G4", "RAW benign specificity (real ASCAD, ood battery)",
         ood3["raw"]["NO_ATTACK"]["specificity"], 0.95, ">=",
         ood2["raw"]["NO_ATTACK"]["specificity"])
    for name, blk in v3["a4"]["real_world_misalignment"]["datasets"].items():
        raw = blk.get("regimes", {}).get("raw")
        if raw:
            raw2 = (v2["a4"]["real_world_misalignment"]["datasets"]
                    .get(name, {}).get("regimes", {}).get("raw", {}))
            gate("G4", f"RAW benign specificity ({name})",
                 raw["benign_specificity"], 0.95, ">=",
                 raw2.get("benign_specificity"))
    gate("G4", "domain-matched benign specificity (ood battery)",
         ood3["domain_matched"]["NO_ATTACK"]["specificity"], 0.95, ">=",
         ood2["domain_matched"]["NO_ATTACK"]["specificity"])
    gate("G4", "domain-matched DPA any-attack recall (ood battery)",
         ood3["domain_matched"]["DPA"]["any_attack_recall"], 0.80, ">=",
         ood2["domain_matched"]["DPA"]["any_attack_recall"])

    # ---- gate 5: open-set / zero-day (A.3) ----------------------------------- #
    ua3 = v3["a23"]["unseen_attacks"]
    ua2 = v2["a23"]["unseen_attacks"]
    gate("G5", "mean open-set recall",
         ua3["mean_open_set_recall"], 0.80, ">=", ua2["mean_open_set_recall"])
    for atk in ("thermal_trojan_ramp", "voltage_glitch_novel"):
        gate("G5", f"open-set recall [{atk}]",
             ua3["per_attack"][atk]["open_set_recall"], 0.60, ">=",
             ua2["per_attack"][atk]["open_set_recall"])

    # ---- gate 6: noise robustness (A.4) -------------------------------------- #
    nz3 = v3["a4"]["operating_conditions"]["accuracy_vs_noise_sigma"]
    nz2 = v2["a4"]["operating_conditions"]["accuracy_vs_noise_sigma"]
    gate("G6", "8-class acc @ sigma=0.4", nz3["0.4"], 0.60, ">=", nz2["0.4"])

    # ---- gate 7: deployment SLOs + bag-mode retention ------------------------ #
    lt3 = v3["a4"]["latency_throughput"]["throughput"]
    lt2 = v2["a4"]["latency_throughput"]["throughput"]
    gate("G7", "latency p99 (ms)", lt3["p99_latency_ms"], 10.0, "<=",
         lt2["p99_latency_ms"])
    bag3 = v3["a4"]["decision_mode_sweep"]["bag_accuracy_by_N"]
    bag2 = v2["a4"]["decision_mode_sweep"]["bag_accuracy_by_N"]
    gate("G7", "bag-mode acc N=100", bag3["100"], 0.99, ">=", bag2["100"])

    # ---- gate 8: honesty blocks present -------------------------------------- #
    hon = all(bool(v3[k].get("honesty")) for k in v3)
    gates["G8"] = hon
    rows.append(("G8", "honesty blocks present in all v3 reports", None,
                 hon, "== True", "PASS" if hon else "FAIL"))

    # ---- diagnostic (not a gate): where do residual PGD flips land? ---------- #
    diag = {"pgd01_per_class_recall_v3": pgd3.get("per_class_recall"),
            "note": "strict scoring; per-class recall under PGD shows whether "
                    "residual flips are benign false alarms (NO_ATTACK row) or "
                    "detection losses (attack rows)"}

    # ---- print ---------------------------------------------------------------- #
    w = max(len(r[1]) for r in rows) + 2
    print(f"\n{'GATE':<5}{'metric':<{w}}{'v2':>10}{'v3':>10}{'target':>12}{'':>8}")
    print("-" * (w + 45))
    for gid, name, rv, vv, tgt, status in rows:
        f = lambda x: ("-" if x is None else
                       (f"{x:.4f}" if isinstance(x, float) else str(x)))
        print(f"{gid:<5}{name:<{w}}{f(rv):>10}{f(vv):>10}{tgt:>12}{status:>8}")

    all_ok = all(gates.values())
    per_gate = {k: ("PASS" if ok else "FAIL") for k, ok in sorted(gates.items())}
    print("\nper-gate:", json.dumps(per_gate))
    verdict = {"v3_gates": per_gate, "all_pass": all_ok, "diagnostic": diag,
               "reports": {k: str(p) for k, p in V3.items()}}
    Path("verify_v3_gates_result.json").write_text(
        json.dumps(verdict, indent=2), encoding="utf-8")
    print("\nV3 ACCEPTANCE " + ("PASS — all §5 gates met (strict scoring; "
                                "UNKNOWN counted as error)."
                                if all_ok else "FAIL — see table above."))
    return 0 if all_ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

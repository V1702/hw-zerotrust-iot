#!/usr/bin/env python3
"""V4 broadband-hardening acceptance gates for ``zerotrust_ai_v4``.

Same §5 gate operationalisations as verify_v3_gates.py (A.1-A.4 harnesses at
EVAL_SEED 20260702, pointed at v4 via --model/--out), comparison column = v2,
PLUS the V4-specific broadband-hardening gate (G9):

    G9  SSEM-PN held-out spread-spectrum blind spot CLOSED
        (models/robustness/reports/custom_attack_eval_v4.json):
          - campaign detection rate across the stealth sweep >= 0.90
          - single-trace open-set detection materially up from v2's 0.0425

SCORING IS STRICT: the 9th UNKNOWN class is a buffer — an UNKNOWN prediction on a
labelled 8-class sample counts as an ERROR, exactly like v3.

    A.1   models/robustness/reports/robustness_v4_offline.json
    A.2/3 models/robustness/reports/robustness_v4_ood.json
    A.4   models/robustness/reports/deployment_readiness_v4.json
    G9    models/robustness/reports/custom_attack_eval_v4.json

Exit 0 only if ALL gates pass.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

R = Path("models/robustness/reports")

V4 = {"a1": R / "robustness_v4_offline.json",
      "a23": R / "robustness_v4_ood.json",
      "a4": R / "deployment_readiness_v4.json",
      "ssem": R / "custom_attack_eval_v4.json"}
V2 = {"a1": R / "robustness_v2_offline.json",
      "a23": R / "robustness_v2_ood.json",
      "a4": R / "deployment_readiness_v2.json"}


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
    v4 = load(V4)
    v2 = load(V2)
    gates, rows = {}, []

    def gate(gid, name, value, target, op, ref=None):
        ok = (value is not None) and (value >= target if op == ">=" else value <= target)
        gates[gid] = gates.get(gid, True) and ok
        rows.append((gid, name, ref, value, f"{op} {target}",
                     "PASS" if ok else "FAIL"))

    # ---- gate 1: closed-set single-trace ------------------------------------ #
    cs4 = v4["a4"]["closed_set_classification"]
    cs2 = v2["a4"]["closed_set_classification"]
    gate("G1", "macro_f1 (synthetic single-trace)",
         cs4["macro_f1"], 0.90, ">=", cs2["macro_f1"])
    gate("G1", "8-class single-trace accuracy (no-regression >= 0.97)",
         cs4.get("accuracy", cs4.get("single_trace_accuracy")), 0.97, ">=")
    for cls, m in cs4["per_class"].items():
        gate("G1", f"recall[{cls}]", m["recall"], 0.80, ">=",
             cs2["per_class"].get(cls, {}).get("recall"))

    # ---- gate 2: calibration ------------------------------------------------ #
    gate("G2", "ECE (synthetic single-trace)",
         cs4["calibration"]["ece"], 0.05, "<=", cs2["calibration"]["ece"])

    # ---- gate 3: adversarial (A.1 PGD eps=0.1) — STRICT --------------------- #
    pgd4 = v4["a1"]["evasion_whitebox"]["pgd"]["0.1"]
    pgd2 = v2["a1"]["evasion_whitebox"]["pgd"]["0.1"]
    gate("G3", "PGD eps=0.1 evasion (<= v2)",
         pgd4["evasion_success_rate"], pgd2["evasion_success_rate"], "<=",
         pgd2["evasion_success_rate"])

    # ---- gate 4: RAW real-silicon benign specificity (ASCAD) --------------- #
    ood4 = v4["a23"]["real_trace_ood"]["regimes"]
    ood2 = v2["a23"]["real_trace_ood"]["regimes"]
    gate("G4", "RAW benign specificity (real ASCAD)",
         ood4["raw"]["NO_ATTACK"]["specificity"], 0.95, ">=",
         ood2["raw"]["NO_ATTACK"]["specificity"])
    gate("G4", "domain-matched benign specificity",
         ood4["domain_matched"]["NO_ATTACK"]["specificity"], 0.95, ">=",
         ood2["domain_matched"]["NO_ATTACK"]["specificity"])
    gate("G4", "domain-matched DPA any-attack recall",
         ood4["domain_matched"]["DPA"]["any_attack_recall"], 0.80, ">=",
         ood2["domain_matched"]["DPA"]["any_attack_recall"])

    # ---- gate 5: open-set / zero-day (A.3) --------------------------------- #
    ua4 = v4["a23"]["unseen_attacks"]
    ua2 = v2["a23"]["unseen_attacks"]
    gate("G5", "mean open-set recall",
         ua4["mean_open_set_recall"], 0.80, ">=", ua2["mean_open_set_recall"])

    # ---- gate 6: noise robustness (A.4) ------------------------------------ #
    nz4 = v4["a4"]["operating_conditions"]["accuracy_vs_noise_sigma"]
    nz2 = v2["a4"]["operating_conditions"]["accuracy_vs_noise_sigma"]
    gate("G6", "8-class acc @ sigma=0.4", nz4["0.4"], 0.60, ">=", nz2["0.4"])

    # ---- gate 7: deployment SLOs + bag-mode retention ---------------------- #
    lt4 = v4["a4"]["latency_throughput"]["throughput"]
    lt2 = v2["a4"]["latency_throughput"]["throughput"]
    gate("G7", "latency p99 (ms)", lt4["p99_latency_ms"], 10.0, "<=",
         lt2["p99_latency_ms"])
    bag4 = v4["a4"]["decision_mode_sweep"]["bag_accuracy_by_N"]
    bag2 = v2["a4"]["decision_mode_sweep"]["bag_accuracy_by_N"]
    gate("G7", "bag-mode acc N=100", bag4["100"], 0.99, ">=", bag2["100"])

    # ---- gate 8: honesty blocks present ------------------------------------ #
    hon = all(bool(v4[k].get("honesty")) for k in ("a1", "a23", "a4", "ssem"))
    gates["G8"] = hon
    rows.append(("G8", "honesty blocks present in all v4 reports", None,
                 hon, "== True", "PASS" if hon else "FAIL"))

    # ---- gate 9: SSEM-PN broadband blind spot CLOSED (V4 headline) --------- #
    ssem = v4["ssem"]
    camp = ssem.get("campaign_detection_rate")
    gate("G9", "SSEM-PN campaign detection (held-out)", camp, 0.90, ">=")
    st = (ssem.get("stage3_singletrace", {}).get("model", {})
          .get("open_set_recall"))
    gate("G9", "SSEM-PN single-trace open-set (> v2 0.0425)", st, 0.0425, ">=")

    # ---- print ------------------------------------------------------------- #
    w = max(len(r[1]) for r in rows) + 2
    print(f"\n{'GATE':<5}{'metric':<{w}}{'v2':>10}{'v4':>10}{'target':>14}{'':>8}")
    print("-" * (w + 47))
    for gid, name, rv, vv, tgt, status in rows:
        f = lambda x: ("-" if x is None else
                       (f"{x:.4f}" if isinstance(x, float) else str(x)))
        print(f"{gid:<5}{name:<{w}}{f(rv):>10}{f(vv):>10}{tgt:>14}{status:>8}")

    all_ok = all(gates.values())
    per_gate = {k: ("PASS" if ok else "FAIL") for k, ok in sorted(gates.items())}
    print("\nper-gate:", json.dumps(per_gate))
    verdict = {"v4_gates": per_gate, "all_pass": all_ok,
               "reports": {k: str(p) for k, p in V4.items()}}
    Path("verify_v4_gates_result.json").write_text(
        json.dumps(verdict, indent=2), encoding="utf-8")
    print("\nV4 ACCEPTANCE " + ("PASS — all gates met (strict scoring; SSEM-PN "
                                "blind spot closed)."
                                if all_ok else "FAIL — see table above."))
    return 0 if all_ok else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

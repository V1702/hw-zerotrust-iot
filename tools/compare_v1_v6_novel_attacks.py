#!/usr/bin/env python3
"""Compare novel/unseen attack test results between zerotrust_ai_v1 and zerotrust_ai_v6.

Reads:
  - models/robustness/reports/robustness_v1_ood.json
  - models/robustness/reports/robustness_v6_ood.json

Produces side-by-side metric tables, highlights blindspot resolution,
measures UNKNOWN 9th-head routing performance for v6, and identifies remaining blindspots.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

V1_REPORT_PATH = Path("models/robustness/reports/robustness_v1_ood.json")
V6_REPORT_PATH = Path("models/robustness/reports/robustness_v6_ood.json")


def format_percent(val: float | None) -> str:
    if val is None:
        return "N/A"
    return f"{val * 100:.1f}%"


def generate_comparison_report() -> dict:
    if not V1_REPORT_PATH.exists():
        raise FileNotFoundError(f"Missing v1 report: {V1_REPORT_PATH}")
    if not V6_REPORT_PATH.exists():
        raise FileNotFoundError(f"Missing v6 report: {V6_REPORT_PATH}")

    v1_data = json.loads(V1_REPORT_PATH.read_text(encoding="utf-8"))
    v6_data = json.loads(V6_REPORT_PATH.read_text(encoding="utf-8"))

    v1_unseen = v1_data.get("unseen_attacks", {}).get("per_attack", {})
    v6_unseen = v6_data.get("unseen_attacks", {}).get("per_attack", {})

    all_attack_names = list(v6_unseen.keys())

    comparison_rows = []
    blindspots_v1 = []
    blindspots_v6 = []

    for attack_name in all_attack_names:
        m1 = v1_unseen.get(attack_name, {})
        m6 = v6_unseen.get(attack_name, {})

        rec1 = m1.get("open_set_recall")
        rec6 = m6.get("open_set_recall")

        unk6 = m6.get("unknown_head_rate", 0.0)

        miss1 = m1.get("missed_as_no_attack_rate")
        miss6 = m6.get("missed_as_no_attack_rate")

        dom1 = m1.get("dominant_prediction", "N/A")
        dom6 = m6.get("dominant_prediction", "N/A")

        conf_blind1 = m1.get("confidently_no_attack_rate")
        conf_blind6 = m6.get("confidently_no_attack_rate")

        row = {
            "attack": attack_name,
            "v1_open_set_recall": rec1,
            "v6_open_set_recall": rec6,
            "v6_unknown_head_rate": unk6,
            "v1_missed_rate": miss1,
            "v6_missed_rate": miss6,
            "v1_dominant_pred": dom1,
            "v6_dominant_pred": dom6,
            "v1_confidently_blind": conf_blind1,
            "v6_confidently_blind": conf_blind6,
            "v1_collapse_counts": m1.get("collapse_to_class_counts", {}),
            "v6_collapse_counts": m6.get("collapse_to_class_counts", {}),
        }
        comparison_rows.append(row)

        if miss1 is not None and miss1 > 0.05:
            blindspots_v1.append((attack_name, miss1))

        if miss6 is not None and miss6 > 0.05:
            blindspots_v6.append((attack_name, miss6))

    v1_mean_rec = v1_data.get("unseen_attacks", {}).get("mean_open_set_recall")
    v6_mean_rec = v6_data.get("unseen_attacks", {}).get("mean_open_set_recall")
    v6_mean_unk = v6_data.get("unseen_attacks", {}).get("mean_unknown_head_rate")

    summary = {
        "v1_mean_open_set_recall": v1_mean_rec,
        "v6_mean_open_set_recall": v6_mean_rec,
        "v6_mean_unknown_head_rate": v6_mean_unk,
        "v1_blindspots": blindspots_v1,
        "v6_blindspots": blindspots_v6,
        "rows": comparison_rows,
    }
    return summary


def main():
    try:
        summary = generate_comparison_report()
    except Exception as exc:
        print(f"Error generating comparison: {exc}")
        sys.exit(1)

    print("==========================================================================================")
    print("           NOVEL ATTACK COMPARISON REPORT: zerotrust_ai_v1 VS zerotrust_ai_v6")
    print("==========================================================================================\n")

    print(f"Summary Open-Set Recall (v1) : {format_percent(summary['v1_mean_open_set_recall'])}")
    print(f"Summary Open-Set Recall (v6) : {format_percent(summary['v6_mean_open_set_recall'])}")
    print(f"Summary UNKNOWN 9th Head Rate: {format_percent(summary['v6_mean_unknown_head_rate'])}\n")

    hdr = f"{'Attack Name':<28} | {'v1 OpenSet':<10} | {'v6 OpenSet':<10} | {'v6 UNKNOWN':<10} | {'v1 Missed':<10} | {'v6 Missed':<10} | {'v6 Dominant Class':<15}"
    print("-" * len(hdr))
    print(hdr)
    print("-" * len(hdr))

    for row in summary["rows"]:
        att = row["attack"]
        rec1 = format_percent(row["v1_open_set_recall"])
        rec6 = format_percent(row["v6_open_set_recall"])
        unk6 = format_percent(row["v6_unknown_head_rate"])
        m1 = format_percent(row["v1_missed_rate"])
        m6 = format_percent(row["v6_missed_rate"])
        dom6 = row["v6_dominant_pred"]
        print(f"{att:<28} | {rec1:<10} | {rec6:<10} | {unk6:<10} | {m1:<10} | {m6:<10} | {dom6:<15}")

    print("-" * len(hdr))
    print("\n--- BLINDSPOT IDENTIFICATION ---")
    print(f"v1 Blindspots (Missed > 5%): {summary['v1_blindspots']}")
    print(f"v6 Blindspots (Missed > 5%): {summary['v6_blindspots']}")

    out_file = Path("models/robustness/reports/v1_vs_v6_novel_attack_comparison.json")
    out_file.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nWritten detailed comparison JSON to {out_file}")


if __name__ == "__main__":
    main()

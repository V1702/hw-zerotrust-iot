#!/usr/bin/env python3
"""power_merge.py — combine the two per-core power JSONs (from power.tcl runs)
into reports/power_compare.json for Phase V8.1 verification."""
import json
from pathlib import Path

RPT = Path(__file__).resolve().parents[1] / "reports"


def main():
    u = json.loads((RPT / "power_unmasked.json").read_text())
    m = json.loads((RPT / "power_masked.json").read_text())
    mw_u, mw_m = u["dynamic_mw"], m["dynamic_mw"]
    overhead = round((mw_m - mw_u) / mw_u * 100.0, 1) if mw_u else None
    out = {
        "phase": "V8.1",
        "tool": "vivado report_power (per-core OOC synth, switching-activity-informed)",
        "part": u["part"],
        "clock_ns": u["clock_ns"],
        "activity_source": "aes_rt_model (bit-exact vs NIST KAT); "
                           f"toggle_rate={u['toggle_rate_pct']}% static_prob={u['static_probability']}",
        "unmasked_dynamic_mw": mw_u,
        "masked_dynamic_mw": mw_m,
        "unmasked_total_mw": u["total_mw"],
        "masked_total_mw": m["total_mw"],
        "masking_dynamic_overhead_pct": overhead,
        "note": "identical activity on both cores; masked delta = countermeasure "
                "logic cost (extra mask registers + table-recompute S-box). The "
                "leakage benefit is in tvla_proxy.json.",
    }
    (RPT / "power_compare.json").write_text(json.dumps(out, indent=2))
    print(json.dumps({k: out[k] for k in
          ("unmasked_dynamic_mw", "masked_dynamic_mw",
           "masking_dynamic_overhead_pct")}, indent=2))
    print(f"-> {RPT / 'power_compare.json'}")


if __name__ == "__main__":
    main()

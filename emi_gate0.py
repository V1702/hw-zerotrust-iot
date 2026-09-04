#!/usr/bin/env python3
"""emi_gate0.py -- Gate 0 of EMI_HARDENING_PLAN.md. READ-ONLY, no training.

Four things, in the plan's order:

  G0.1  reproduce the period table (amp 0.35, width 3, n=300)
  G0.2  the REAL-SILICON control -- and it is NOT the plan's "0/183", which is
        the triage BAND's inertness (§4.8), a different measurement. The right
        control is the committed P2 benign campaign: real Nexys A7-50T captures
        served through the DEPLOYED path, window FP 0.480 %.
  G0.3  amplitude x width envelope at the worst periods, so the fix is aimed at
        a region rather than a cell
  G0.4  THE POSITIVE CONTROL. Benign FP falling is worthless if attack recall
        falls with it, so every benign cell has an attack twin.

Every synthetic number here is SYNTHETIC and labelled; the only real-silicon
numbers are G0.2's.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))

from models.training_data.generate_dataset import gen_normal, gen_dpa, gen_em
from gemini_claim_recheck import H, add_spi_emi
from red_team_v6_audit2 import pin, cp

OUT = REPO / "emi_gate0_results.json"
PERIODS = [5, 7, 9, 12, 16, 24, 32, 48, 64, 128, 512]
WORST = [7, 12, 32]


def g01_period(h, rng, N=300, n=2000):
    """Reproduce the committed table, and extend it to period 5, 16, 24, 48."""
    print("\n== G0.1 period sweep (benign, amp 0.35, width 3) ==")
    out = {}
    for per in PERIODS:
        ben = add_spi_emi(gen_normal(N, n, rng), rng, amp=0.35, period=per)
        r = h.run(f"benign EMI period={per}", ben, benign=True)
        out[str(per)] = {"consensus": r["consensus_10_3_rate"],
                         "per_trace": r["per_trace_attack_rate"],
                         "consensus_ci95": r["consensus_10_3_ci95"],
                         "class_counts": r["class_counts"]}
    return out


def g03_envelope(h, rng, N=200, n=2000):
    """Amplitude x width at the worst periods. Benign AND attack, paired."""
    print("\n== G0.3/G0.4 amplitude x width envelope, benign + POSITIVE CONTROL ==")
    out = {}
    for per in WORST:
        for amp in [0.10, 0.20, 0.35, 0.60]:
            for width in [1, 3, 6]:
                ben = add_spi_emi(gen_normal(N, n, rng), rng, amp=amp,
                                  period=per, width=width)
                atk = add_spi_emi(gen_dpa(N, n, rng), rng, amp=amp,
                                  period=per, width=width)
                rb = h.run(f"BENIGN p={per} a={amp} w={width}", ben, benign=True)
                ra = h.run(f"ATTACK p={per} a={amp} w={width} [pos ctl]", atk)
                out[f"p{per}_a{amp}_w{width}"] = {
                    "benign_consensus_FP": rb["consensus_10_3_rate"],
                    "attack_consensus_recall": ra["consensus_10_3_rate"],
                    "benign_per_trace_FP": rb["per_trace_attack_rate"],
                    "attack_per_trace_recall": ra["per_trace_attack_rate"],
                }
    return out


def g04_clean_controls(h, rng, N=300, n=2000):
    """The no-EMI baselines every cell above is read against."""
    print("\n== G0.4 clean baselines (no EMI) ==")
    return {
        "clean_benign": h.run("clean benign [FP floor]", gen_normal(N, n, rng), benign=True),
        "clean_dpa": h.run("clean DPA [recall ceiling]", gen_dpa(N, n, rng)),
        "clean_em": h.run("clean EM  [recall ceiling]", gen_em(N, n, rng)),
    }


def g02_real_silicon():
    """The REAL control: committed Nexys captures through the deployed path."""
    print("\n== G0.2 REAL-SILICON benign control ==")
    from models.robustness.p2_fp_campaign import census, rescore, P2_RUNS
    from models.robustness.live_traffic_run import RUNS

    res = {}
    for tag, d in (("live_traffic_runs", RUNS), ("p2_fp_runs", P2_RUNS)):
        c = census(d)
        paths = [d / name for name in c["admissible"]]
        if not paths:
            res[tag] = {"n_admissible": 0, "note": "no admissible captures"}
            continue
        caps, _fe = rescore(paths)
        wins = sum(x["n_windows"] for x in caps)
        atk = sum(x["attacks"] for x in caps)
        pages = sum(1 for x in caps if x["attacks"])
        res[tag] = {"n_captures": len(caps), "n_windows": wins,
                    "attack_windows": atk,
                    "window_FP_rate": round(atk / wins, 6) if wins else None,
                    "window_FP_ci95": cp(atk, wins) if wins else None,
                    "captures_with_any_attack_window": pages}
        print(f"  {tag}: {len(caps)} captures, {wins} windows, "
              f"{atk} attack windows -> FP {res[tag]['window_FP_rate']}")
    return res


def main():
    R = {"pin": pin(), "labels": {
        "G0.1": "SYNTHETIC", "G0.2": "REAL SILICON",
        "G0.3": "SYNTHETIC", "G0.4": "SYNTHETIC"}}
    print("PIN OK")
    h = H()
    rng = np.random.default_rng(20260905)

    R["g04_clean_controls"] = g04_clean_controls(h, rng)
    R["g01_period_sweep"] = g01_period(h, rng)
    R["g03_envelope"] = g03_envelope(h, rng)
    try:
        R["g02_real_silicon"] = g02_real_silicon()
    except Exception as exc:  # noqa: BLE001
        R["g02_real_silicon"] = {"ERROR": f"{type(exc).__name__}: {exc}"}
        print(f"  !! real-silicon control FAILED: {type(exc).__name__}: {exc}")

    OUT.write_text(json.dumps(R, indent=2))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()

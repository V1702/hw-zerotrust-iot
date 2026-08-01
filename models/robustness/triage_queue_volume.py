"""FUTURE_WORK §4 — queue VOLUME as a function of cadence (the input we do not have).

§4.3 requires the operating band be picked from a measured rate. Step 0 measured
the *rate* — the fraction of traffic that lands in the queue. It cannot produce a
**volume** (items/board/day) without one more number: how many windows a board
produces per day. That number is **not known and is not invented here.** The
user's plan is to pin it by Cadence simulation and a run on the Nexys A7-50T;
until then this script reports volume as a function of cadence so the band can be
judged the moment a real cadence exists.

WHAT THE REPO ACTUALLY CONTAINS (and what it does not)
------------------------------------------------------
* **No time-stamped capture cadence.** The six real captures record ~2048
  per-encryption RO samples each (`vlsi/reports/frontend_calibration.json`) and
  `vlsi/sca/v5rs_bridge.py` slices them at `WIN_LEN=128 / WIN_STRIDE=64`, i.e.
  15 windows per 1024-sample phase — 91 windows over 6 captures. That is a
  **count, not a rate**: nothing records how long the captures took, and a
  window is one *workload* unit (per-encryption samples), so its wall-clock
  duration is a property of how fast the device encrypts.
* **One software cadence does exist, as a default:**
  `MonitoringPipeline.start(device_id, interval_s=0.05)` — 20 inferences/s per
  device if a fielded deployment ran that loop unchanged. That is a code
  default, **not** a measured or chosen deployment rate, and it is listed below
  as one row among many rather than adopted as the answer.

Volume = windows_per_day x quarantine_rate, at the deployed 10:3 consensus.
Rates are READ from the T2 evidence file rather than retyped.

READ-ONLY: no model, no training, no artifact. SYNTHETIC rates throughout.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EVIDENCE = REPO / "vlsi" / "reports" / "triage_band_verify.json"

#: Cadence rows to report. Each is (label, seconds between inferences).
#: None of these is a claim about the fielded system.
CADENCES = [
    ("1 window / minute", 60.0),
    ("1 window / 10 s", 10.0),
    ("1 window / second", 1.0),
    ("MonitoringPipeline default interval_s=0.05 (20/s)", 0.05),
]

#: Cohorts worth costing: the ordinary case and the worst benign case.
REPORT_COHORTS = ["benign_plain", "benign_mixture", "benign_vripple_s1.0"]


def load_rates(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(
            f"missing {path}; run models/robustness/triage_band_verify.py first")
    return json.loads(path.read_text())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--windows-per-day", type=float, default=None,
                    help="if you HAVE a measured cadence, pass it and get one "
                         "answer instead of a table")
    ap.add_argument("--duty-cycle", type=float, default=1.0,
                    help="fraction of the day the monitor is actually running "
                         "(default 1.0 = continuous)")
    ap.add_argument("--semantics", choices=["tumbling", "sliding"],
                    default="tumbling",
                    help="tumbling = one decision per 10 traces (Step 0's "
                         "published figure); sliding = the deployed engine's "
                         "per-inference deque")
    args = ap.parse_args()

    ev = load_rates(EVIDENCE)
    key = f"window_{args.semantics}_10_3"
    rates = {c: ev["cohorts"][c][key] for c in REPORT_COHORTS
             if c in ev["cohorts"]}

    print(f"band {ev['band']} · consensus {ev['window_alert']} · "
          f"{args.semantics} · duty cycle {args.duty_cycle:g}")
    print(f"rates from {EVIDENCE.name} ({ev['data_provenance']})\n")
    print("  quarantine rate per window:")
    for cohort, rate in rates.items():
        print(f"    {cohort:>22}  {rate:.5f}")
    print()

    if args.windows_per_day is not None:
        rows = [("measured", args.windows_per_day)]
    else:
        rows = [(label, 86400.0 / interval * args.duty_cycle)
                for label, interval in CADENCES]
        print("NO MEASURED CADENCE — showing volume as a function of it.")
        print("Pin it by Cadence simulation / the Nexys A7-50T run, then "
              "re-run with --windows-per-day.\n")

    width = max(len(label) for label, _ in rows) + 2
    header = f"{'cadence':>{width}}{'windows/day':>14}"
    for cohort in rates:
        header += f"{cohort.replace('benign_', ''):>16}"
    print(header)
    print("-" * len(header))
    for label, wpd in rows:
        line = f"{label:>{width}}{wpd:>14,.0f}"
        for rate in rates.values():
            line += f"{wpd * rate:>16,.1f}"
        print(line)

    print("\nitems/board/day. A human adjudication queue is the constraint: "
          "tens/day is workable, thousands/day is not.")
    print("The band is NOT re-tuned to make a cadence look acceptable (I5) — "
          "if the volume is unacceptable at the real cadence, the finding is "
          "that adjudication must be sampled or batched, and that is the "
          "user's call.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

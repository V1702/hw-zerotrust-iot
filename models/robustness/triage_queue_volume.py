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
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EVIDENCE = REPO / "vlsi" / "reports" / "triage_band_verify.json"
#: L1 of QUEUE_VOLUME_PLAN.md — the derived HARNESS cadence (not a fielded one).
CADENCE_EVIDENCE = REPO / "vlsi" / "reports" / "campaign_cadence.json"
#: §4.8's REAL-silicon band result. Its numbers live in an evidence sentence;
#: they are PARSED from it rather than retyped here.
REAL_EVIDENCE = (REPO / "models" / "robustness" / "reports"
                 / "triage_band_adjudicate.json")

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


def load_real_rate() -> dict | None:
    """§4.8's REAL-silicon queue rate, PARSED out of the committed evidence.

    The observation is 0 quarantined out of 183 real benign windows, with a 95%
    upper bound. Zero is not a rate you can cost a queue against, so the UPPER
    BOUND is what gets carried through — and it is labelled as a bound, never as
    a measured positive rate.

    CENSUS FOOTNOTE (close-out item (4b), 2026-08-07): the n = 183 is over the
    canonical six, three of which (``run01``, ``run08``, ``run11``) carry the ILA
    trigger-position artefact — 2048 rows, 2047 strobes, ``dbg_phase`` 1024/1023
    (``ATTACKED_CAPTURE_RESULT.md`` §4.2). Every consumer filters
    ``dbg_strobe == "1"``, so the null never entered a feature vector and this n
    is **not materially affected**. It was not recomputed.
    """
    if not REAL_EVIDENCE.exists():
        return None
    blob = REAL_EVIDENCE.read_text(encoding="utf-8")
    m = re.search(r"L2: (\d+)/(\d+) real windows quarantined at band "
                  r"([\d.:]+), CI95 \[([\d.]+), ([\d.]+)\]", blob)
    if not m:
        return None
    fired, n, band, lo, hi = m.groups()
    return {
        "source": str(REAL_EVIDENCE.relative_to(REPO)).replace("\\", "/"),
        "quoted": m.group(0),
        "fired": int(fired),
        "n_windows": int(n),
        "band": band,
        "observed_rate": int(fired) / int(n),
        "ci95_upper": float(hi),
    }


def load_cadence() -> dict | None:
    if not CADENCE_EVIDENCE.exists():
        return None
    return json.loads(CADENCE_EVIDENCE.read_text(encoding="utf-8"))


def invert(rate: float, budget: float) -> dict:
    """Max windows/day at which a cohort's queue stays inside `budget`.

    A zero rate inverts to an unbounded cadence — which is a true statement
    about the measurement, not a licence to poll infinitely fast, so it is
    reported as `None` with an explicit note rather than as a huge number.
    """
    if rate <= 0.0:
        return {"max_windows_per_day": None,
                "max_windows_per_s": None,
                "seconds_between_windows": None,
                "note": "rate is 0 in this cohort — no cadence bound follows "
                        "from it; use a cohort with a positive rate, or the "
                        "REAL row's 95% upper bound"}
    wpd = budget / rate
    wps = wpd / 86400.0
    return {"max_windows_per_day": wpd,
            "max_windows_per_s": wps,
            "seconds_between_windows": 1.0 / wps if wps else None,
            "note": ""}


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
    ap.add_argument("--max-cadence-for", default=None,
                    help="INVERT the volume: comma-separated adjudication "
                         "budgets in items/board/day (e.g. '20,100'). Reports "
                         "the highest windows/day at which each cohort's queue "
                         "stays inside the budget. This is the number a "
                         "deployment can act on.")
    ap.add_argument("--use-derived-cadence", action="store_true",
                    help="take windows/day from vlsi/reports/campaign_cadence.json "
                         "(the L1 HARNESS cadence — NOT a fielded cadence)")
    ap.add_argument("--json-out", default=None,
                    help="write the full answer (both directions, every row "
                         "labelled SYNTHETIC or REAL) to this path")
    args = ap.parse_args()

    ev = load_rates(EVIDENCE)
    key = f"window_{args.semantics}_10_3"
    rates = {c: ev["cohorts"][c][key] for c in REPORT_COHORTS
             if c in ev["cohorts"]}

    cad = load_cadence()
    if args.use_derived_cadence:
        if cad is None:
            raise SystemExit("missing vlsi/reports/campaign_cadence.json; "
                             "run vlsi/sca/campaign_cadence.py first")
        args.windows_per_day = (
            cad["steady_state"]["windows_per_day_at_stride64"]
            * args.duty_cycle)
        print("CADENCE = L1 DERIVED HARNESS CADENCE "
              "(REAL silicon, UART-throttled test wrapper).")
        print("This is NOT the fielded cadence — see QUEUE_VOLUME_PLAN.md §3.\n")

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

    # ---- the REAL-silicon row -------------------------------------------
    real = load_real_rate()
    if real is not None:
        print(f"\nREAL silicon (§4.8): {real['fired']}/{real['n_windows']} "
              f"windows quarantined at band {real['band']} — observed rate "
              f"{real['observed_rate']:.5f}, 95% UPPER BOUND "
              f"{real['ci95_upper']:.4f}.")
        print("  The upper bound is a BOUND, not a measured positive rate. "
              "Costed below because a rate of 0 cannot bound a cadence.")
        for label, wpd in rows:
            print(f"  {label:>34}  <= {wpd * real['ci95_upper']:>12,.1f} "
                  f"items/board/day (REAL, upper bound)")

    # ---- the inversion ---------------------------------------------------
    inversion = {}
    if args.max_cadence_for:
        budgets = [float(b) for b in args.max_cadence_for.split(",") if b.strip()]
        print(f"\nINVERSION — max cadence at which the queue stays adjudicable "
              f"({args.semantics} semantics)")
        srcs = [(f"{c} (SYNTHETIC)", r) for c, r in rates.items()]
        if real is not None:
            srcs.append(("real_silicon_ci95_upper (REAL, bound)",
                         real["ci95_upper"]))
        for budget in budgets:
            print(f"\n  budget = {budget:g} items/board/day")
            print(f"    {'cohort':>42}{'rate':>10}{'max windows/day':>18}"
                  f"{'max windows/s':>16}{'s between windows':>20}")
            for name, rate in srcs:
                inv = invert(rate, budget)
                inversion.setdefault(str(budget), {})[name] = {
                    "rate": rate, **inv}
                if inv["max_windows_per_day"] is None:
                    print(f"    {name:>42}{rate:>10.5f}{'unbounded':>18}"
                          f"{'unbounded':>16}{'—':>20}")
                else:
                    print(f"    {name:>42}{rate:>10.5f}"
                          f"{inv['max_windows_per_day']:>18,.0f}"
                          f"{inv['max_windows_per_s']:>16,.3f}"
                          f"{inv['seconds_between_windows']:>20,.3f}")
        print("\n  A cohort's rate of 0 gives no cadence bound — that is a fact "
              "about the measurement, not permission to poll arbitrarily fast.")

    # ---- machine-readable answer -----------------------------------------
    # G4 requires BOTH semantics in the file, so both are recomputed here
    # regardless of which one was printed above.
    if args.json_out:
        budgets = ([float(b) for b in args.max_cadence_for.split(",")
                    if b.strip()] if args.max_cadence_for else [])
        out = {
            "question": "items reaching the human adjudication queue per board "
                        "per day, and its inversion",
            "band": ev["band"],
            "consensus": ev["window_alert"],
            "duty_cycle": args.duty_cycle,
            "printed_semantics": args.semantics,
            "rate_provenance": {
                "synthetic_rates": "vlsi/reports/triage_band_verify.json "
                                   f"({ev['data_provenance']})",
                "real_rate": real["source"] if real else None,
            },
            "cadence_provenance": (
                "vlsi/reports/campaign_cadence.json — L1 DERIVED HARNESS "
                "CADENCE (REAL silicon, UART-throttled test wrapper); NOT a "
                "fielded cadence, see QUEUE_VOLUME_PLAN.md §3"
                if args.use_derived_cadence else
                "cadence supplied on the command line / illustrative table"),
            "cadence_rows": [{"label": lbl, "windows_per_day": wpd}
                             for lbl, wpd in rows],
            "by_semantics": {
                sem: build_payload(ev, sem, rows, real, budgets)
                for sem in ("tumbling", "sliding")
            },
            "read_only": "no model, no training, no artefact written",
        }
        Path(args.json_out).write_text(json.dumps(out, indent=2),
                                       encoding="utf-8")
        print(f"\nwrote {args.json_out}")
    return 0


def build_payload(ev: dict, semantics: str, rows, real, budgets) -> dict:
    """Volume + inversion for one windowing semantics, every row labelled."""
    key = f"window_{semantics}_10_3"
    rates = {c: ev["cohorts"][c][key] for c in REPORT_COHORTS
             if c in ev["cohorts"]}
    volume = [
        {"cohort": c, "label": "SYNTHETIC", "rate": r,
         "items_per_day": {lbl: wpd * r for lbl, wpd in rows}}
        for c, r in rates.items()
    ]
    srcs = [(f"{c} (SYNTHETIC)", r) for c, r in rates.items()]
    if real is not None:
        volume.append({
            "cohort": "real_silicon_ci95_upper",
            "label": "REAL",
            "rate": real["ci95_upper"],
            "rate_kind": f"95% UPPER BOUND on a {real['fired']}/"
                         f"{real['n_windows']} observation — NOT a measured "
                         f"positive rate",
            "observed_rate": real["observed_rate"],
            "evidence": real["quoted"],
            "semantics_note": "the real observation is per served window and is "
                              "not split by tumbling/sliding; the same bound is "
                              "carried into both",
            "items_per_day": {lbl: wpd * real["ci95_upper"] for lbl, wpd in rows},
        })
        srcs.append(("real_silicon_ci95_upper (REAL, bound)", real["ci95_upper"]))
    inversion = {
        str(b): {name: {"rate": r, **invert(r, b)} for name, r in srcs}
        for b in budgets
    }
    return {"rates": rates, "volume": volume,
            "inversion_items_per_day": inversion}


if __name__ == "__main__":
    sys.exit(main())

"""Close-out item (4b), task R1 — the admissibility census for the repair arms.

WHY THIS IS A SEPARATE FILE FROM ``validate_timed_runs.py``
-----------------------------------------------------------
``vlsi/sca/validate_timed_runs.py --check`` recomputes
``vlsi/reports/timed_runs_validation.json`` from whatever sits in
``vlsi/reports/timed_runs/``, and a committed test runs it in a subprocess. It
must keep seeing exactly the five item-(3) arms it was written against. The
repair arms therefore live in ``vlsi/reports/repair_runs/`` and are censused
here, into their own evidence file. Nothing tracked drifts.

THE BAR IS NOT RESTATED, IT IS IMPORTED
---------------------------------------
``admissibility()`` comes from ``models/robustness/attacked_capture_s3_phase_split``
— the same function that produced the ATTACKED_CAPTURE_RESULT.md §4.2 census of
the canonical six. A capture is admissible at **2048 stored rows splitting
dbg_phase exactly 1024/1024**, and at nothing else. The 1025/1023 (2047 strobes
+ one trigger-position null) artefact is inadmissible; see
QUEUE_VOLUME_RESULT.md §4c. The bar is never relaxed, and a third copy of it
would be a third chance to get it wrong.

EVERY ARM IS REPORTED
---------------------
Including corrupted, wedged and inadmissible ones. The arm log
(``repair_runs/timing.csv``, written by ``v84_ila_repair.tcl``) is folded in, so
arms that never produced a CSV still appear in the census. Nothing is dropped.

Run from repo root::

    python vlsi/sca/census_repair_runs.py
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from models.robustness.attacked_capture_s3_phase_split import (  # noqa: E402
    admissibility,
)

REPAIR = REPO / "vlsi" / "reports" / "repair_runs"
OUT = REPO / "vlsi" / "reports" / "repair_runs_census.json"

#: R1's goal: three fresh admissible campaigns, so that a fully-admissible six
#: exists alongside the canonical six (which stays exactly as it is).
TARGET_ADMISSIBLE = 3
#: Measured yield is 31 % (16 arms -> 5). The operator presses a button for every
#: one of these, so the budget is hard.
ARM_BUDGET = 12


def read_arm_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=str(REPAIR))
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    d = Path(args.dir)
    arm_log = read_arm_log(d / "timing.csv")
    csvs = sorted(p for p in d.glob("run*.csv")) if d.is_dir() else []

    census = []
    for p in csvs:
        try:
            c = admissibility(p)
        except Exception as exc:  # a corrupted CSV is a RESULT, not a crash
            c = {"capture": p.name, "rows_total": -1, "strobes": -1,
                 "phase0": -1, "phase1": -1, "admissible": False,
                 "parse_error": str(exc)}
        c["path"] = str(p.relative_to(REPO)).replace("\\", "/")
        census.append(c)

    admissible = [c for c in census if c["admissible"]]
    # Arms that produced no CSV at all (CORRUPTED / WEDGED) still get a row.
    csv_names = {c["capture"] for c in census}
    unproductive = [r for r in arm_log
                    if f"run{r['run']}.csv" not in csv_names]

    # Arms are not all equally expensive. WEDGED and PRE-TRIGGERED arms are
    # detected AT ARMING and skipped before the operator is asked for anything,
    # so they cost a reprogram and no human time; only CAPTURED and CORRUPTED
    # arms consumed a BTNU press. Both numbers are reported because the budget is
    # written in arms but the real scarce resource is the operator.
    by_outcome: dict[str, int] = {}
    for r in arm_log:
        by_outcome[r["outcome"]] = by_outcome.get(r["outcome"], 0) + 1
    presses = by_outcome.get("CAPTURED", 0) + by_outcome.get("CORRUPTED", 0)

    out = {
        "study": "close-out item (4b) task R1 — admissibility census of the "
                 "repair capture arms",
        "outcomes": by_outcome,
        "presses_requested": presses,
        "arms_skipped_without_a_press": len(arm_log) - presses,
        "yield_per_press": (round(len(admissible) / presses, 4) if presses else None),
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "data_label": "REAL SILICON (Nexys A7-50T, one board, serial "
                      "210292B578F2A). No synthetic rows in this file.",
        "bar": "2048 stored rows, dbg_phase splitting exactly 1024/1024. "
               "Imported from attacked_capture_s3_phase_split.admissibility(); "
               "not restated and not relaxed.",
        "arm_budget": ARM_BUDGET,
        "target_admissible": TARGET_ADMISSIBLE,
        "arms_attempted": len(arm_log),
        "arms_producing_a_csv": len(census),
        "arms_without_a_csv": [
            {"run": r["run"], "outcome": r["outcome"], "note": r.get("note", "")}
            for r in unproductive],
        "arm_log": arm_log,
        "census": census,
        "n_admissible": len(admissible),
        "admissible_captures": [c["capture"] for c in admissible],
        "yield": (round(len(admissible) / len(arm_log), 4) if arm_log else None),
        "goal_met": len(admissible) >= TARGET_ADMISSIBLE,
        "relationship_to_the_canonical_six": (
            "These captures do NOT replace the canonical six and are NOT pooled "
            "into it. factor3_runs/ and timed_runs/ are untouched, including the "
            "three defective captures — they are the evidence that the defect was "
            "real. Any number computed on this set must say which set it is on."),
    }
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")

    print("=== repair-run census (item 4b / R1) ===")
    print(f"arms attempted: {out['arms_attempted']}  "
          f"(budget {ARM_BUDGET})   CSVs: {out['arms_producing_a_csv']}")
    for c in census:
        flag = "ADMISSIBLE" if c["admissible"] else "INADMISSIBLE"
        print(f"  {c['capture']:<12} rows {c['rows_total']:>5}  "
              f"strobes {c['strobes']:>5}  phase {c['phase0']}/{c['phase1']}  {flag}")
    for r in out["arms_without_a_csv"]:
        print(f"  arm {r['run']:<9} {r['outcome']} — {r['note'][:70]}")
    print(f"outcomes: {out['outcomes']}")
    print(f"presses requested: {out['presses_requested']}   "
          f"skipped without a press: {out['arms_skipped_without_a_press']}")
    print(f"admissible: {out['n_admissible']} / target {TARGET_ADMISSIBLE}  "
          f"-> goal_met={out['goal_met']}  "
          f"(yield/arm {out['yield']}, yield/press {out['yield_per_press']})")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

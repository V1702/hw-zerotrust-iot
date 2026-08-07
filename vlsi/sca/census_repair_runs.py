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

CLOSE-OUT ITEM (4c) — THE FAMILY CHECK (gate C4)
------------------------------------------------
Item (4c) added a salvage ladder to ``v84_ila_repair.tcl``: when the JTAG
readback raises ``Labtools 27-3176`` the buffer is still full, so the upload is
retried (and the link reconnected, and slowed) instead of the device being
reprogrammed, which would destroy the data. Captures rescued that way are
logged ``RECOVERED``.

A salvaged readback earns **no leniency**: it faces exactly the same
``admissibility()`` above. But passing that bar is necessary and not
sufficient — a *subtly* truncated or mis-assembled upload could in principle
still land on 2048/1024/1024. ``family_check()`` therefore proves a capture is
**identical in kind** to a normally-read one on structure the bar does not look
at: a complete gap-free buffer index, the contiguous 1024/1024 phase blocks,
the 512/512/512/512 group blocks, full 256-value ``dbg_ctxor`` coverage, and
``dbg_sample`` statistics in family with the reference. It **never overrides
admissibility in either direction** — it is reported alongside it.

Run from repo root::

    python vlsi/sca/census_repair_runs.py
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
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
#: Item (4b) spent 12 arms for 1 admissible; item (4c) authorised 20 more arms
#: and 12 more presses (CAPTURE_REPAIR_PLAN.md §3). The operator physically
#: presses a button for every arm that gets past triage, so the PRESS budget is
#: the real one and both are reported.
ARM_BUDGET_4B = 12
ARM_BUDGET_4C = 20
ARM_BUDGET = ARM_BUDGET_4B + ARM_BUDGET_4C
PRESS_BUDGET_4C = 12
#: Outcomes that consumed a BTNU press. RECOVERED is item (4c)'s: the press
#: happened, the campaign ran, and only the readback needed rescuing.
PRESS_OUTCOMES = ("CAPTURED", "CORRUPTED", "RECOVERED")
#: The reference capture for the family check: item (4b)'s one normally-read
#: admissible campaign.
FAMILY_REFERENCE = "run09.csv"

#: Structure a full v84 campaign must have, over and above the bar.
EXPECTED_PHASE_RUNS = [[0, 1024], [1, 1024]]
EXPECTED_GROUP_RUNS = [[0, 512], [1, 512], [0, 512], [1, 512]]
EXPECTED_CTXOR_UNIQUE = 256


def _runs(seq: list[int]) -> list[list[int]]:
    """Run-length encode, so 'contiguous blocks' is checked, not just counts."""
    out: list[list[int]] = []
    for v in seq:
        if out and out[-1][0] == v:
            out[-1][1] += 1
        else:
            out.append([v, 1])
    return out


def capture_shape(path: Path) -> dict:
    """Structural fingerprint of one capture. Descriptive; judges nothing."""
    with open(path, newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("dbg_strobe") in ("0", "1")]
    st = [r for r in rows if r["dbg_strobe"] == "1"]
    if not st:
        return {"empty": True}
    buf = [int(r["Sample in Buffer"]) for r in rows]
    ds = [int(r["dbg_sample[15:0]"]) for r in st]
    cx = [int(r["dbg_ctxor[7:0]"]) for r in st]
    return {
        "empty": False,
        "buffer_index_gapfree": buf == list(range(len(buf))),
        "buffer_index_duplicates": len(buf) - len(set(buf)),
        "phase_runs": _runs([int(r["dbg_phase"]) for r in st]),
        "group_runs": _runs([int(r["dbg_group"]) for r in st]),
        "ctxor_unique": len(set(cx)),
        "ctxor_mean": round(statistics.mean(cx), 4),
        "ctxor_sd": round(statistics.pstdev(cx), 4),
        "dbg_sample_mean": round(statistics.mean(ds), 4),
        "dbg_sample_sd": round(statistics.pstdev(ds), 4),
        "dbg_sample_min": min(ds),
        "dbg_sample_max": max(ds),
    }


def family_check(shape: dict, ref: dict) -> dict:
    """Gate C4 — is this capture identical IN KIND to a normally-read one?

    Only meaningful for a capture that already passed ``admissibility()``; it
    tests structure the bar does not look at, so that a subtly truncated
    salvage is CAUGHT rather than trusted. It never relaxes and never tightens
    the bar — the verdict is reported next to it, not merged into it.
    """
    if shape.get("empty") or not ref or ref.get("empty"):
        return {"checked": False, "reason": "no shape or no reference"}
    # dbg_sample is a slow-moving physical count; ±4 reference SDs on the mean
    # and a factor of 2 on the spread is wide enough not to fire on ordinary
    # board-to-board drift, and far too tight to pass a truncated upload.
    tol = 4.0 * max(ref["dbg_sample_sd"], 1e-9)
    checks = {
        "buffer_index_gapfree": shape["buffer_index_gapfree"] is True,
        "no_duplicate_buffer_indices": shape["buffer_index_duplicates"] == 0,
        "phase_blocks_contiguous_1024_1024":
            shape["phase_runs"] == EXPECTED_PHASE_RUNS,
        "group_blocks_512x4": shape["group_runs"] == EXPECTED_GROUP_RUNS,
        "ctxor_covers_all_256": shape["ctxor_unique"] == EXPECTED_CTXOR_UNIQUE,
        "dbg_sample_mean_in_family":
            abs(shape["dbg_sample_mean"] - ref["dbg_sample_mean"]) <= tol,
        "dbg_sample_sd_in_family":
            0.5 * ref["dbg_sample_sd"] <= shape["dbg_sample_sd"]
            <= 2.0 * ref["dbg_sample_sd"],
    }
    return {"checked": True, "checks": checks,
            "in_family": all(checks.values()),
            "failed": [k for k, v in checks.items() if not v]}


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

    # How each arm's CSV was read — "direct" or salvaged, from the arm log.
    # An arm logged RECOVERED had its readback rescued by the item (4c) ladder.
    readback_of = {}
    for r in arm_log:
        readback_of[f"run{r['run']}.csv"] = (
            "salvaged" if r["outcome"] == "RECOVERED" else "direct")

    shapes = {}
    census = []
    for p in csvs:
        try:
            c = admissibility(p)
        except Exception as exc:  # a corrupted CSV is a RESULT, not a crash
            c = {"capture": p.name, "rows_total": -1, "strobes": -1,
                 "phase0": -1, "phase1": -1, "admissible": False,
                 "parse_error": str(exc)}
        c["path"] = str(p.relative_to(REPO)).replace("\\", "/")
        c["readback"] = readback_of.get(p.name, "unknown")
        try:
            shapes[p.name] = capture_shape(p)
        except Exception as exc:
            shapes[p.name] = {"empty": True, "error": str(exc)}
        census.append(c)

    # Gate C4. The reference is item (4b)'s one NORMALLY-READ admissible
    # capture; a salvaged capture must look like that one, not merely pass the
    # bar. Applied to every capture, so the reference itself is shown passing.
    ref = shapes.get(FAMILY_REFERENCE, {})
    for c in census:
        c["shape"] = shapes.get(c["capture"], {})
        c["family"] = family_check(c["shape"], ref)

    admissible = [c for c in census if c["admissible"]]
    recovered = [c for c in census if c["readback"] == "salvaged"]
    # A capture that passes the bar but is NOT in family is the thing gate C4
    # exists to catch. It is surfaced loudly rather than quietly counted.
    suspect = [c["capture"] for c in admissible
               if c["family"].get("checked") and not c["family"]["in_family"]]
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
    presses = sum(by_outcome.get(o, 0) for o in PRESS_OUTCOMES)

    # Every recovery attempt, successes and failures alike — gate C2.
    rec_log = read_arm_log(d / "recovery.csv")
    rec_by_stage: dict[str, dict[str, int]] = {}
    for r in rec_log:
        s = rec_by_stage.setdefault(r["stage"], {"OK": 0, "FAIL": 0})
        s[r["result"]] = s.get(r["result"], 0) + 1
    # Arms that raised 27-3176 at all: the ones item (4b) would have thrown away.
    arms_that_faulted = sorted({r["run"] for r in rec_log
                                if r["stage"] == "S0-direct"})
    arms_salvaged = sorted({r["run"] for r in arm_log
                            if r["outcome"] == "RECOVERED"})

    out = {
        "study": "close-out items (4b) R1 + (4c) — admissibility census of the "
                 "repair capture arms, with the item (4c) salvage ladder and "
                 "family check",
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
        "arm_budget_4b": ARM_BUDGET_4B,
        "arm_budget_4c": ARM_BUDGET_4C,
        "press_budget_4c": PRESS_BUDGET_4C,
        "target_admissible": TARGET_ADMISSIBLE,
        "salvage": {
            "what": "close-out item (4c) §2.1 — when Labtools 27-3176 fires the "
                    "press has already happened and the ILA buffer is already "
                    "full; only the JTAG readback failed. The upload is retried, "
                    "then the link is reconnected, then slowed to 500 kHz, and "
                    "the device is reprogrammed only after all of that fails, "
                    "because programming destroys the data.",
            "attempts_by_stage": rec_by_stage,
            "arms_that_raised_a_readback_fault": arms_that_faulted,
            "arms_salvaged": arms_salvaged,
            "salvage_rate": (round(len(arms_salvaged) / len(arms_that_faulted), 4)
                             if arms_that_faulted else None),
            "recovery_log": rec_log,
            "no_leniency": "A salvaged capture faces the SAME unrelaxed "
                           "admissibility() as every other capture here, plus "
                           "the family check (gate C4).",
        },
        "family_check": {
            "gate": "C4 — a recovered capture must be identical IN KIND to a "
                    "normally-read one, not merely pass the bar.",
            "reference": FAMILY_REFERENCE,
            "reference_shape": ref,
            "admissible_but_not_in_family": suspect,
            "all_admissible_in_family": not suspect,
        },
        "n_recovered": len(recovered),
        "recovered_captures": [c["capture"] for c in recovered],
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

    print("=== repair-run census (items 4b/R1 + 4c) ===")
    print(f"arms attempted: {out['arms_attempted']}  "
          f"(budget {ARM_BUDGET})   CSVs: {out['arms_producing_a_csv']}")
    for c in census:
        flag = "ADMISSIBLE" if c["admissible"] else "INADMISSIBLE"
        fam = c["family"]
        fam_s = ("" if not fam.get("checked")
                 else "  in-family" if fam["in_family"]
                 else f"  NOT-IN-FAMILY {fam['failed']}")
        print(f"  {c['capture']:<12} rows {c['rows_total']:>5}  "
              f"strobes {c['strobes']:>5}  phase {c['phase0']}/{c['phase1']}  "
              f"{flag:<12} readback={c['readback']}{fam_s}")
    for r in out["arms_without_a_csv"]:
        print(f"  arm {r['run']:<9} {r['outcome']} — {r['note'][:70]}")
    print(f"outcomes: {out['outcomes']}")
    if rec_log:
        print(f"salvage: {len(arms_salvaged)}/{len(arms_that_faulted)} faulted "
              f"arms recovered  stages={rec_by_stage}")
    if suspect:
        print(f"  *** ADMISSIBLE BUT NOT IN FAMILY: {suspect} — gate C4 FAILS ***")
    print(f"presses requested: {out['presses_requested']}   "
          f"skipped without a press: {out['arms_skipped_without_a_press']}")
    print(f"admissible: {out['n_admissible']} / target {TARGET_ADMISSIBLE}  "
          f"-> goal_met={out['goal_met']}  "
          f"(yield/arm {out['yield']}, yield/press {out['yield_per_press']})")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

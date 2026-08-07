"""Close-out item (4c) — the second capture-repair attempt.

WHAT ITEM (4c) CHANGED, AND WHAT THESE TESTS PIN
------------------------------------------------
Item (4b) lost 3 of its 5 press-costing arms to ``Labtools 27-3176``. When that
error fires the operator has ALREADY pressed and the ILA buffer is ALREADY
full — only the JTAG readback failed — but the old recovery path ran
``program_hw_devices``, which reconfigures the fabric and destroys the very
data it was trying to read.

``v84_ila_repair.tcl`` now retries the upload, then reconnects the JTAG link,
then slows it to 500 kHz, and reprograms only after all of that has failed.
The tests below pin the two things that could quietly rot:

1. **The device is not reprogrammed inside the salvage path.** If a later edit
   puts a ``program_hw_devices`` back into the recovery ladder, the whole item
   silently reverts to throwing away presses. That is asserted on the script
   source, because there is no other way to test it without a board.
2. **The family check has teeth.** A salvaged readback earns no leniency, and
   ``admissibility()`` alone cannot see a *subtly* mis-assembled upload — one
   that still lands on 2048 rows and 1024/1024. The synthetic capture in
   ``test_family_check_catches_a_capture_that_passes_the_bar`` passes the bar
   and must still be rejected as not-in-family. Without that test, gate C4 is
   an assertion rather than a check.

The evidence-backed tests skip when the campaign has not run on this host.
"""
from __future__ import annotations

import csv
import json
import os

import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CENSUS = os.path.join(REPO_ROOT, "vlsi", "reports", "repair_runs_census.json")
REPAIR_DIR = os.path.join(REPO_ROOT, "vlsi", "reports", "repair_runs")
TCL = os.path.join(REPO_ROOT, "vlsi", "syn", "vivado", "v84_ila_repair.tcl")


@pytest.fixture(scope="module")
def census():
    if not os.path.exists(CENSUS):
        pytest.skip("no repair census — the repair campaign did not run here")
    with open(CENSUS, encoding="utf-8") as fh:
        return json.load(fh)


# --------------------- 1. the salvage path, on the source ------------------ #

def _tcl_code_lines() -> list[str]:
    """The script with comment-only lines stripped, so that prose describing
    ``program_hw_devices`` is not mistaken for a call to it."""
    with open(TCL, encoding="utf-8") as fh:
        return [ln for ln in fh if not ln.lstrip().startswith("#")]


def test_the_device_is_programmed_in_exactly_one_place():
    """The arming path, and nowhere else. A second call site is almost
    certainly inside the recovery ladder, which would destroy the buffer the
    ladder exists to rescue."""
    hits = [ln.strip() for ln in _tcl_code_lines() if "program_hw_devices" in ln]
    assert len(hits) == 1, f"expected 1 program_hw_devices call site, got {hits}"


def test_the_salvage_ladder_is_present_and_ordered():
    """Retry, then relink, then slow the link — and only then give up. The
    order is the whole point: each stage is cheaper and less destructive than
    the next."""
    src = "".join(_tcl_code_lines())
    for stage in ("S1-retry", "S2-relink", "S3-slowjtag", "S4-giveup"):
        assert stage in src, f"salvage stage {stage} is gone"
    assert (src.index("S1-retry") < src.index("S2-relink")
            < src.index("S3-slowjtag") < src.index("S4-giveup"))


def test_the_upload_helper_never_clears_the_buffer():
    """``try_upload`` is called repeatedly on a full buffer. If it ever grows a
    reset or a re-arm, every retry would upload an empty capture."""
    src = "".join(_tcl_code_lines())
    body = src[src.index("proc try_upload"):]
    body = body[:body.index("\nproc ")]
    for forbidden in ("reset_hw_ila", "run_hw_ila", "program_hw_devices"):
        assert forbidden not in body, f"try_upload must not call {forbidden}"


def test_the_repair_script_still_writes_only_to_repair_runs():
    """Gate C1. Pointing OUTDIR back at timed_runs/ makes a committed test's
    evidence drift, and regenerating it to fix that would look exactly like
    covering a regression."""
    src = "".join(_tcl_code_lines())
    assert 'set OUTDIR "reports/repair_runs"' in src
    assert "reports/timed_runs" not in src
    assert "reports/factor3_runs" not in src


def test_the_integer_argument_guard_is_still_there():
    """Vivado's -log/-journal land in argv when placed after -tclargs, which
    silently broke CORE_REFRESH_RATE_MS. The guard refuses the run instead."""
    src = "".join(_tcl_code_lines())
    assert "string is integer -strict" in src


# ------------------- 2. the family check, with teeth ----------------------- #

def _write_capture(path, rows):
    cols = ["Sample in Buffer", "Sample in Window", "TRIGGER",
            "dbg_sample[15:0]", "dbg_phase", "dbg_group", "dbg_ctxor[7:0]",
            "dbg_strobe"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        w.writerow(["Radix - UNSIGNED"] * len(cols))
        for r in rows:
            w.writerow([r[c] for c in cols])


def _synthetic_good_capture():
    """A structurally perfect campaign: 2048 strobes, 1024/1024 phase blocks,
    512x4 group blocks, all 256 ctxor values."""
    rows = []
    for i in range(2048):
        rows.append({
            "Sample in Buffer": i, "Sample in Window": i, "TRIGGER": 1,
            "dbg_sample[15:0]": 2860 + (i % 3),
            "dbg_phase": 0 if i < 1024 else 1,
            "dbg_group": 0 if (i % 1024) < 512 else 1,
            "dbg_ctxor[7:0]": i % 256,
            "dbg_strobe": 1,
        })
    return rows


def test_family_check_accepts_a_structurally_perfect_capture(tmp_path):
    from vlsi.sca.census_repair_runs import capture_shape, family_check
    p = tmp_path / "good.csv"
    _write_capture(p, _synthetic_good_capture())
    shape = capture_shape(p)
    verdict = family_check(shape, shape)
    assert verdict["in_family"], verdict["failed"]


def test_family_check_catches_a_capture_that_passes_the_bar(tmp_path):
    """THE test for gate C4.

    This capture has 2048 strobes splitting exactly 1024/1024, so
    ``admissibility()`` calls it ADMISSIBLE. But its buffer index has a gap and
    a duplicate — the signature of an upload that dropped a chunk and repeated
    another, which is exactly the way a salvaged readback could be subtly wrong
    while still counting correctly. The family check must reject it.
    """
    from models.robustness.attacked_capture_s3_phase_split import admissibility
    from vlsi.sca.census_repair_runs import capture_shape, family_check

    ref_rows = _synthetic_good_capture()
    ref = tmp_path / "ref.csv"
    _write_capture(ref, ref_rows)

    bad_rows = [dict(r) for r in ref_rows]
    bad_rows[100]["Sample in Buffer"] = 99      # duplicate
    bad_rows[101]["Sample in Buffer"] = 103     # gap
    bad = tmp_path / "bad.csv"
    _write_capture(bad, bad_rows)

    # The bar itself is satisfied — that is the premise of the test.
    assert admissibility(bad)["admissible"] is True
    verdict = family_check(capture_shape(bad), capture_shape(ref))
    assert verdict["in_family"] is False
    assert "buffer_index_gapfree" in verdict["failed"]
    assert "no_duplicate_buffer_indices" in verdict["failed"]


def test_family_check_catches_a_scrambled_phase_order(tmp_path):
    """Same counts, wrong structure: the phase blocks are interleaved rather
    than contiguous. A real campaign runs 1024 unprotected then 1024 masked."""
    from models.robustness.attacked_capture_s3_phase_split import admissibility
    from vlsi.sca.census_repair_runs import capture_shape, family_check

    ref_rows = _synthetic_good_capture()
    ref = tmp_path / "ref.csv"
    _write_capture(ref, ref_rows)

    bad_rows = [dict(r) for r in ref_rows]
    for i, r in enumerate(bad_rows):
        r["dbg_phase"] = i % 2          # still 1024/1024, but interleaved
    bad = tmp_path / "scrambled.csv"
    _write_capture(bad, bad_rows)

    assert admissibility(bad)["admissible"] is True
    verdict = family_check(capture_shape(bad), capture_shape(ref))
    assert verdict["in_family"] is False
    assert "phase_blocks_contiguous_1024_1024" in verdict["failed"]


def test_family_check_never_overrides_the_bar(tmp_path):
    """It is reported ALONGSIDE admissibility, never merged into it. An
    in-family capture that misses the bar is still inadmissible."""
    from models.robustness.attacked_capture_s3_phase_split import admissibility
    p = tmp_path / "short.csv"
    _write_capture(p, _synthetic_good_capture()[:-1])
    assert admissibility(p)["admissible"] is False


# --------------------- 3. the campaign evidence ---------------------------- #

def test_every_admissible_capture_is_in_family(census):
    """Gate C4 on the real captures, salvaged and directly-read alike."""
    assert census["family_check"]["all_admissible_in_family"] is True
    assert census["family_check"]["admissible_but_not_in_family"] == []


def test_the_bar_was_not_relaxed_for_salvaged_captures(census):
    """A recovered capture faces the same arithmetic as any other."""
    for e in census["census"]:
        expected = (e["strobes"] == 2048 and e["phase0"] == 1024
                    and e["phase1"] == 1024)
        assert e["admissible"] is expected, e["capture"]
    salvaged = [e for e in census["census"] if e["readback"] == "salvaged"]
    for e in salvaged:
        assert e["strobes"] == 2048 and e["phase0"] == 1024 == e["phase1"]


def test_every_arm_is_accounted_for(census):
    """Gate C2. An arm produced a CSV, or there is a row saying why it did
    not. Nothing is dropped, including the arms that cost nothing."""
    n_csv = census["arms_producing_a_csv"]
    n_none = len(census["arms_without_a_csv"])
    assert census["arms_attempted"] == n_csv + n_none


def test_every_recovery_attempt_is_logged(census):
    """Gate C2 again, for the ladder. Every arm that raised a readback fault
    has at least one logged attempt, and every RECOVERED arm has a successful
    one."""
    sal = census["salvage"]
    log = sal["recovery_log"]
    for run in sal["arms_that_raised_a_readback_fault"]:
        rows = [r for r in log if r["run"] == run]
        assert rows, f"arm {run} faulted but logged no attempts"
    for run in sal["arms_salvaged"]:
        oks = [r for r in log if r["run"] == run and r["result"] == "OK"]
        assert oks, f"arm {run} is RECOVERED but has no successful attempt"


def test_press_accounting_includes_recovered_arms(census):
    """A RECOVERED arm cost a press — the press is what the salvage saved, so
    counting it as free would flatter the yield."""
    o = census["outcomes"]
    expected = sum(o.get(k, 0) for k in ("CAPTURED", "CORRUPTED", "RECOVERED"))
    assert census["presses_requested"] == expected


def test_the_repair_set_is_additional_and_says_so(census):
    assert "do NOT replace the canonical six" in \
        census["relationship_to_the_canonical_six"]
    assert "REAL SILICON" in census["data_label"]
    assert "2048" in census["bar"] and "1024/1024" in census["bar"]


def test_the_defective_canonical_captures_were_not_touched():
    """They are the evidence that the defect was real. Item (4c) captures a
    NEW set; it does not repair, move or delete these."""
    from models.robustness.attacked_capture_s3_phase_split import admissibility
    from pathlib import Path
    f3 = Path(REPO_ROOT) / "vlsi" / "reports" / "factor3_runs"
    if not f3.is_dir():
        pytest.skip("factor3_runs not present on this host")
    for name in ("run01.csv", "run08.csv", "run11.csv"):
        p = f3 / name
        if not p.exists():
            pytest.skip(f"{name} not present")
        c = admissibility(p)
        assert c["admissible"] is False
        assert (c["phase0"], c["phase1"]) == (1024, 1023), name

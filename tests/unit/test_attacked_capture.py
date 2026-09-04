"""Close-out item (4) — the attacked-board capture, and the two things it
actually established.

The item closed at task S0 with a NEGATIVE finding: no honest attack stimulus
is reachable on this host without new gear (`ATTACKED_CAPTURE_RESULT.md`). What
survives as testable evidence is therefore not an attacked corpus but:

1. **The admissibility census.** Three of the six canonical captures carry the
   ILA trigger-position artefact (2048 rows, 2047 strobes, phase 1024/1023) that
   item (3) identified and used to reject three of its own arms. That was
   discovered here and must not silently regress or silently disappear: the
   census in the evidence JSON has to keep matching what the committed CSVs say.

2. **The start-of-campaign confound.** Every non-``NO_ATTACK`` window the
   deployed path produced on real silicon is the FIRST window of an
   unprotected-phase capture. That is the reason the result document refuses to
   call the phase contrast leakage detection, so it is the claim most worth
   pinning: if a future change makes non-first windows fire, the reading changes
   and this test should be the thing that says so.

No model is loaded here — these tests read the committed evidence and the
committed CSVs, so they are fast and have no TensorFlow dependency.
"""
import csv
import json
import os

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EVIDENCE = os.path.join(REPO_ROOT, "vlsi", "reports",
                        "attacked_capture_s3_phase_split.json")
S1 = os.path.join(REPO_ROOT, "vlsi", "reports", "attacked_capture_s1_control.json")


@pytest.fixture(scope="module")
def ev():
    if not os.path.exists(EVIDENCE):
        pytest.skip("S3 evidence not generated")
    with open(EVIDENCE, encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="module")
def s1():
    if not os.path.exists(S1):
        pytest.skip("S1 evidence not generated")
    with open(S1, encoding="utf-8") as fh:
        return json.load(fh)


def _census(path):
    """Re-derive (rows, strobes, phase0, phase1) straight from the CSV."""
    with open(path, newline="", encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("dbg_strobe") in ("0", "1")]
    strobes = [r for r in rows if r["dbg_strobe"] == "1"]
    ph = [int(r["dbg_phase"]) for r in strobes]
    return len(rows), len(strobes), ph.count(0), ph.count(1)


# ---------------------------- 1. the census -------------------------------- #

def test_admissibility_census_matches_the_committed_captures(ev):
    """The evidence file's census must be what the CSVs on disk actually say."""
    dirs = {"canonical_six": ("vlsi", "reports", "factor3_runs"),
            "item3_admissible": ("vlsi", "reports", "timed_runs")}
    checked = 0
    for setname, entries in ev["admissibility"].items():
        for e in entries:
            path = os.path.join(REPO_ROOT, *dirs[setname], e["capture"])
            rows, strobes, n0, n1 = _census(path)
            assert (rows, strobes, n0, n1) == (
                e["rows_total"], e["strobes"], e["phase0"], e["phase1"]), (
                f"{setname}/{e['capture']} drifted from the evidence file")
            checked += 1
    assert checked >= 11


def test_the_admissibility_bar_is_not_relaxed(ev):
    """Admissible == 2048 strobes splitting 1024/1024. Nothing else."""
    for entries in ev["admissibility"].values():
        for e in entries:
            expected = (e["strobes"] == 2048 and e["phase0"] == 1024
                        and e["phase1"] == 1024)
            assert e["admissible"] is expected, (
                f"{e['capture']}: admissibility does not follow the bar")


def test_three_of_the_canonical_six_carry_the_trigger_position_artefact(ev):
    """The finding itself. 2048 rows but 2047 strobes and a 1024/1023 split.

    If this ever becomes zero, either the captures were re-taken (which needs a
    result-document update, not a test edit) or the census stopped counting.
    """
    six = ev["admissibility"]["canonical_six"]
    bad = [e for e in six if not e["admissible"]]
    assert len(bad) == 3, f"expected 3 inadmissible of six, got {len(bad)}"
    for e in bad:
        assert e["rows_total"] == 2048 and e["strobes"] == 2047
        assert {e["phase0"], e["phase1"]} == {1024, 1023}


def test_item3_five_arms_are_all_admissible(ev):
    """QUEUE_VOLUME_RESULT §4 called these five admissible; they still are."""
    arms = ev["admissibility"]["item3_admissible"]
    assert len(arms) == 5
    assert all(e["admissible"] for e in arms)


# --------------------- 2. the start-of-campaign confound ------------------- #

def test_every_notable_window_is_a_capture_boundary(ev):
    """The confound that stops the phase contrast being read as leakage."""
    c = ev["start_of_campaign_confound"]
    assert c["notable_windows_total"] > 0, "no positive to explain — check the run"
    assert c["of_which_first_window_of_a_capture"] == c["notable_windows_total"]


def test_the_masked_phase_produced_no_notable_window(ev):
    for regime, sets in ev["comparison"].items():
        if regime != "frontend":
            continue
        for setname, c in sets.items():
            assert c["notable_masked"] == 0, setname


def test_the_phases_are_not_separable_in_the_deployable_regime(ev):
    """The reported finding is a null. Guard it against a silent flip."""
    for setname, c in ev["comparison"]["frontend"].items():
        assert c["separable_at_0.01"] is False, setname
        assert c["mannwhitney_p"] > 0.01, setname


def test_the_result_is_not_labelled_an_attacked_capture(ev):
    """The framing is load-bearing (plan §2). It stays in the evidence file."""
    assert "NOT_AN_ATTACKED_CAPTURE" in ev
    assert "countermeasure" in ev["NOT_AN_ATTACKED_CAPTURE"].lower()
    assert "REAL SILICON" in ev["data_label"]


def test_the_band_was_process_scoped_when_this_campaign_RAN(ev):
    """RE-SCOPED in P4.8 under an explicit user ruling. Read the reason.

    This test used to assert ``not os.environ.get("ZT_TRIAGE_BAND")`` — that
    the band is unset **on this host, now**. P4.8 promoted the band, so that
    assertion had to move or go.

    IT WAS NEVER EVIDENCE FOR THE CLAIM IT GUARDED. The claim is historical:
    *this campaign ran process-scoped, in August*. An `os.environ` read inside
    today's pytest process says nothing about August; it was a TRIPWIRE against
    future arming, not a witness. So re-scoping it removes no evidence — which
    is why this was allowed to proceed rather than stopping (P48_PLAN.md §3).

    What actually certifies the historical claim is the chain of committed hive
    enumerations in P4, P4.5, P4.6 and P4.7, the last of which records the band
    verified still unset. That is a contemporaneous first-party observation,
    and it is strictly better than the ``band_scope`` string below, which the
    producer script wrote about itself.

    THE TRIPWIRE IS CONVERTED, NOT DELETED. The "unset" wire is tripped by the
    promotion by design; the wire still worth having is that the band is never
    silently RE-TUNED away from the deployed 0.0:0.20 — which is the invariant
    every real-silicon figure in this campaign depends on.
    """
    assert "PROCESS-SCOPED" in ev["band_scope"]
    band = os.environ.get("ZT_TRIAGE_BAND")
    assert band in (None, "", "0.0:0.20"), (
        f"ZT_TRIAGE_BAND={band!r}: the band was promoted at the DEPLOYED "
        f"0.0:0.20 and every figure in this campaign is scored at it. A "
        f"re-tune invalidates them silently — re-run the campaign instead.")


# ----------------------------- 3. gate A2 ---------------------------------- #

def test_s1_positive_control_fired_at_the_deployed_band(s1):
    """A real-silicon zero is only meaningful because this fired first."""
    assert s1["gate_A2"]["PASS"] is True
    fire = s1["passes"][0]
    assert fire["band"] == "0.0:0.20", "the control must use the DEPLOYED band"
    assert fire["quarantine_decisions"] > 0
    assert fire["queue_rows_written"] == fire["quarantine_decisions"]
    assert fire["first_row_feature_len"] == 88


def test_s1_null_cohort_did_not_fire_wholesale(s1):
    """A control that fires on everything proves nothing (§4.8's failure mode)."""
    null = s1["passes"][1]
    assert null["quarantine_decisions"] < 0.01 * null["n_served"]


def test_s1_cohorts_are_labelled_synthetic(s1):
    assert "SYNTHETIC" in s1["data_label"]
    assert all(p["label"] == "SYNTHETIC" for p in s1["passes"])

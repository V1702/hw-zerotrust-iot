"""Close-out item (4b) — the loose ends item (4) left behind.

Item (4) closed NEGATIVE at task S0 and stays closed. What 4b adds, and what
these tests pin:

1. **The confound is no longer a hypothesis.** `ATTACKED_CAPTURE_RESULT.md` §4.3
   originally called the start-of-campaign transient the *leading explanation*
   for the three non-``NO_ATTACK`` windows on real silicon. Task R3 tested it:
   dropping window 0 of every capture-phase takes the notable count to zero with
   nothing new appearing, position 0 is distinguishable in the unprotected phase
   and not in the masked one, and the effect is a step rather than a decay. If a
   future change makes any of that stop holding, the reading of the real-silicon
   phase contrast changes, and these tests are what should say so.

2. **The census footnote must not be quietly dropped.** Three of the canonical
   six carry the ILA trigger-position artefact. The mitigation is a footnote
   wherever *n* is quoted plus an unchanged ``CANONICAL_SIX``; both are pinned
   here, because the tempting "fix" — editing the list, or relaxing the
   ``dbg_strobe`` filter — would silently change every published figure.

3. **The repair captures never become the canonical set.** If
   ``vlsi/reports/repair_runs/`` exists it is an ADDITIONAL fully-admissible
   cohort, scored under the same unrelaxed bar.

No model is loaded — these read committed evidence and committed source.
"""
import csv
import json
import os

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
R3 = os.path.join(REPO_ROOT, "vlsi", "reports",
                  "attacked_capture_s3_confound_curve.json")
S3 = os.path.join(REPO_ROOT, "vlsi", "reports",
                  "attacked_capture_s3_phase_split.json")
CENSUS = os.path.join(REPO_ROOT, "vlsi", "reports", "repair_runs_census.json")


@pytest.fixture(scope="module")
def r3():
    if not os.path.exists(R3):
        pytest.skip("R3 confound evidence not generated")
    with open(R3, encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="module")
def s3():
    if not os.path.exists(S3):
        pytest.skip("S3 evidence not generated")
    with open(S3, encoding="utf-8") as fh:
        return json.load(fh)


# ------------------- 1. the confound, now measured ------------------------- #

def test_dropping_window0_removes_every_notable_window(r3):
    """R3 test 1. The whole confound argument rests on this being exhaustive:
    the notable windows must vanish AND nothing new may appear in their place."""
    t = r3["test1_drop_window0"]
    assert t["notable_with_window0"] > 0, "no positive to explain — check the run"
    assert t["notable_without_window0"] == 0
    assert t["survives"] is True


def test_position0_is_anomalous_in_the_unprotected_phase_only(r3):
    """R3 test 2, the discriminating one. The RTL runs S_WARMUP before BOTH
    phases (v84_fpga_top.sv:305-309), so if the masked phase's first window ever
    becomes anomalous too, the mechanism story in §4.3 is wrong."""
    t = r3["test2_masked_first_window"]
    assert t["unprotected_position0_anomalous"] is True
    assert t["masked_position0_anomalous"] is False
    for cohort, v in t["masked"].items():
        assert v["distinguishable_at_0.05"] is False, cohort


def test_the_masked_phase_has_no_material_margin_dip_at_all(r3):
    """Stronger than the p-value and the reason the confound reads cleanly."""
    shape = r3["transient_timescale"]["shape_per_cohort"]
    for cohort, s in shape.items():
        if cohort.endswith("::masked"):
            assert s["positions_materially_depressed"] == [], cohort


def test_the_effect_is_a_step_not_a_decay(r3):
    """A decay would depress positions 1, 2, ... after 0. It does not: position 1
    is already back at the pinned baseline, which is what brackets the
    transient's time constant below one window."""
    t = r3["transient_timescale"]
    assert t["position0_depressed_in_every_unprotected_cohort"] is True
    assert t["no_material_dip_anywhere_in_masked"] is True
    assert "step at position 0" in t["decay_shape"]


def test_the_descriptive_threshold_did_not_decide_the_result(r3):
    """The 0.99 'material dip' line is descriptive, so it must not be load-
    bearing. Every threshold in [0.9, 0.999] has to give the same reading for
    position 0 and for the masked phase."""
    sens = r3["transient_timescale"]["threshold_sensitivity"]
    for thr in ("0.9", "0.95", "0.99"):
        for cohort, positions in sens[thr].items():
            if cohort.endswith("::unprotected"):
                assert 0 in positions, f"{cohort} at {thr}"
            else:
                assert positions == [], f"{cohort} at {thr}"


def test_the_confound_verdict_is_confirmed_and_does_not_overclaim(r3):
    assert r3["confound_confirmed"] is True
    # The mechanism is explicitly NOT claimed to be S_WARMUP, and the physical
    # cause is explicitly not claimed at all. Both refusals are load-bearing.
    assert "not S_WARMUP" in r3["verdict"] or "is not S_WARMUP" in r3["verdict"]
    assert "NOT INSTRUMENTED" in r3["test2_masked_first_window"]["implication"]
    assert "REAL SILICON" in r3["data_label"]


def test_the_band_stayed_process_scoped_in_r3(r3):
    """RE-SCOPED in P4.8 under an explicit user ruling — see the twin of this
    test in ``test_attacked_capture.py`` for the full reasoning.

    In short: the old ``not os.environ.get("ZT_TRIAGE_BAND")`` read today's
    process and so was never a witness to a claim about August. The band is now
    promoted; the surviving wire is that it is never re-tuned off 0.0:0.20.
    """
    assert "PROCESS-SCOPED" in r3["band_scope"]
    assert r3["band"] == "0.0:0.20", "the deployed band, not a re-tuned one"
    band = os.environ.get("ZT_TRIAGE_BAND")
    assert band in (None, "", "0.0:0.20"), (
        f"ZT_TRIAGE_BAND={band!r}: R3's confound curve is scored at the "
        f"deployed 0.0:0.20; a re-tune invalidates it silently.")


def test_the_s3_evidence_records_the_r3_closure(s3):
    """Gate R3: §4.3 and the evidence block have to agree with the test."""
    c = s3["start_of_campaign_confound"]
    assert "r3_closure" in c, "the S3 evidence was not updated to match R3"
    assert c["r3_closure"]["test1_drop_window0"]["survives"] is True
    assert "CONFIRMED" in c["r3_closure"]["status"]


# ------------------- 2. the census footnote and the six -------------------- #

def _canonical_six_from(module_path, name="CANONICAL_SIX"):
    """Read the literal out of the source without importing TensorFlow."""
    with open(module_path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith(f"{name} = "):
                return eval(line.split("=", 1)[1].strip())  # noqa: S307
    raise AssertionError(f"{name} not found in {module_path}")


def test_canonical_six_still_resolves_to_the_same_six_files():
    """Gate B4. The footnote is the mitigation; editing the list is NOT. Every
    published real-silicon figure reproduces from exactly these six."""
    expected = ["run01", "run02", "run03", "run06", "run08", "run11"]
    for rel in (("models", "robustness", "triage_band_real_rate.py"),
                ("models", "robustness", "attacked_capture_s3_phase_split.py")):
        path = os.path.join(REPO_ROOT, *rel)
        assert _canonical_six_from(path) == expected, path
    for stem in expected:
        assert os.path.exists(os.path.join(
            REPO_ROOT, "vlsi", "reports", "factor3_runs", f"{stem}.csv"))


def test_the_three_defective_captures_are_still_on_disk_and_still_defective():
    """They are the evidence that the defect was real. Never repaired in place,
    never moved, never deleted."""
    for stem in ("run01", "run08", "run11"):
        path = os.path.join(REPO_ROOT, "vlsi", "reports", "factor3_runs",
                            f"{stem}.csv")
        with open(path, newline="", encoding="utf-8") as fh:
            rows = [r for r in csv.DictReader(fh)
                    if r.get("dbg_strobe") in ("0", "1")]
        strobes = [r for r in rows if r["dbg_strobe"] == "1"]
        ph = [int(r["dbg_phase"]) for r in strobes]
        assert len(rows) == 2048 and len(strobes) == 2047, stem
        assert {ph.count(0), ph.count(1)} == {1024, 1023}, stem


def test_every_consumer_still_filters_on_dbg_strobe():
    """The reason the artefact is immaterial. If this filter is ever loosened,
    the null sample enters a feature vector and the footnote stops being true."""
    for rel in (("vlsi", "sca", "v5rs_bridge.py"),
                ("models", "robustness", "attacked_capture_s3_phase_split.py")):
        src = open(os.path.join(REPO_ROOT, *rel), encoding="utf-8").read()
        assert 'dbg_strobe") == "1"' in src, rel


def test_the_footnote_reached_the_places_that_quote_n():
    """R2's sweep. A footnote that gets dropped in an edit is worse than none."""
    sites = {
        ("TRIAGE_BAND_LIVE_RESULT.md",): "1024/1023",
        ("docs", "security_audit_report.md"): "1024/1023",
        ("vlsi", "sca", "V8_4_fpga_capture_procedure.md"): "1024/1023",
        ("models", "robustness", "triage_queue_volume.py"): "1024/1023",
        ("vlsi", "sca", "v5rs_bridge.py"): "1024/1023",
        ("QUEUE_VOLUME_RESULT.md",): "canonical",
    }
    for rel, needle in sites.items():
        src = open(os.path.join(REPO_ROOT, *rel), encoding="utf-8").read()
        assert needle in src, f"census footnote missing from {'/'.join(rel)}"


# ------------------- 3. the repair captures, if any ------------------------ #

def test_repair_captures_are_an_additional_set_under_the_same_bar():
    """If R1 produced captures they are ADDITIONAL, never a replacement, and the
    bar they are judged by is the unrelaxed 2048 rows / 1024-1024 one."""
    if not os.path.exists(CENSUS):
        pytest.skip("no repair census — R1 did not run on this host")
    with open(CENSUS, encoding="utf-8") as fh:
        c = json.load(fh)
    assert "2048" in c["bar"] and "1024/1024" in c["bar"]
    assert "do NOT replace the canonical six" in c["relationship_to_the_canonical_six"]
    assert "REAL SILICON" in c["data_label"]
    for e in c["census"]:
        expected = (e["strobes"] == 2048 and e["phase0"] == 1024
                    and e["phase1"] == 1024)
        assert e["admissible"] is expected, e["capture"]
    # Every arm is accounted for: a CSV, or a row saying why there is none.
    assert c["arms_attempted"] >= (c["arms_producing_a_csv"]
                                   + len(c["arms_without_a_csv"])) or \
        c["arms_attempted"] == 0

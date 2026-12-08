"""P4.5 — the four fixes the pre-flight authorised (Q1-Q4), pinned.

Each of these exists because the pre-flight found the live-traffic harness
saying something that was not true of the run it had just made. None of them
changes what the detector does; all four change what the EVIDENCE FILE can be
trusted to mean, which is the axis every defect this project has found lives on.

  Q1  the alert chain can be armed for the duration of a run, at an endpoint
      the run itself owns -- so "reached a human" is a counted number and not
      a log line. Default OFF, and OFF byte-identical.
  Q2  the FP rate divides by ADJUDICATED windows. Blinded windows were inferred
      but never judged; counting them understates the rate by construction, and
      the harness's own caption already CLAIMED the adjudicated denominator.
  Q3  all EIGHTEEN deployment-flag states are recorded, set or unset.
  Q4  the P2 capture residue is gitignored, not merely untracked.
"""
from __future__ import annotations

import inspect
import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- #
# Q3 — the flag inventory
# --------------------------------------------------------------------------- #
def test_the_flag_inventory_covers_every_flag_that_changes_behaviour():
    """The arithmetic is pinned because it is easy to get wrong.

    P4_RESULT.md §2's table has FIFTEEN rows, but it excludes the three flags
    that were already live before P4. The self-describing artefact needs the
    union, and quoting "15" here would silently drop three live flags.

    **18 -> 19 at P4.6, 19 -> 22 at the v6 red-team remediation, 22 -> 23 at the R1 close-out
    (ZT_BITSTREAM_SHA256, the registry pair key), 23 -> 24 at C-20 (ZT_CERT_BOUND_TOKENS,
    certificate-bound tokens, held unset). All are
    updates, not relaxations.** F7's fix added ``ZT_READY_STRICT``; the
    remediation added ``ZT_WINDOW_ALERT_LONG``, ``ZT_WARMUP_ALERT`` and
    ``ZT_DESPECKLE``. Leaving a real new flag out of the inventory would
    re-open F1 by one entry per omission. The count moves when the system does
    — the assertion is still exact, and the flags below are still checked by
    name.

    The pre-P4 quartet is no longer called "the live flags": fourteen are live
    on this host now. It is checked as what it actually is — flags that must
    never fall OUT of the inventory.
    """
    from core.config.settings import ALL_DEPLOYMENT_FLAGS

    must_be_present = ("ZT_MODEL_VERSION", "ZT_WINDOW_ALERT", "ZT_TRIAGE_UI",
                       "ZT_WARMUP_EXCLUDE")
    assert len(ALL_DEPLOYMENT_FLAGS) == 24
    assert len(set(ALL_DEPLOYMENT_FLAGS)) == 24, "a name is duplicated"
    assert "ZT_CERT_BOUND_TOKENS" in ALL_DEPLOYMENT_FLAGS
    for f in must_be_present:
        assert f in ALL_DEPLOYMENT_FLAGS
    assert "ZT_READY_STRICT" in ALL_DEPLOYMENT_FLAGS, (
        "F7's strict-readiness switch must be inventoried like every other "
        "flag, or the self-describing artefact is one flag short again")
    for f in ("ZT_WINDOW_ALERT_LONG", "ZT_WARMUP_ALERT", "ZT_DESPECKLE"):
        assert f in ALL_DEPLOYMENT_FLAGS, (
            f"{f} changes what the deployed system does and two of these three "
            f"are LIVE; an uninventoried live flag is F1 all over again")


def test_the_narrow_DEPLOYMENT_FLAGS_tuple_was_not_widened():
    """The inventory is a NEW constant, deliberately.

    ``DEPLOYMENT_FLAGS`` means something narrower -- flags owned by the registry
    and the extractor, which settings must never resolve -- and is pinned by its
    own test. Widening it would have changed that meaning to get a list.
    """
    from core.config.settings import ALL_DEPLOYMENT_FLAGS, DEPLOYMENT_FLAGS

    assert DEPLOYMENT_FLAGS == ("ZT_MODEL_VERSION", "ZT_RAW_FRONTEND",
                                "ZT_WINDOW_ALERT")
    assert DEPLOYMENT_FLAGS is not ALL_DEPLOYMENT_FLAGS


def test_the_live_run_records_every_flag_state_set_or_unset():
    """A run artefact that cannot say what else was set is not self-describing.

    Values are NOT asserted -- they are whatever the host has. What is pinned is
    that every name appears, so an unset flag is recorded as a fact about the
    run rather than being absent from it.
    """
    from models.robustness import live_traffic_run
    from core.config.settings import ALL_DEPLOYMENT_FLAGS

    src = inspect.getsource(live_traffic_run.main)
    assert "ALL_DEPLOYMENT_FLAGS" in src, (
        "the live run must build deployed_flags from the inventory, not from a "
        "hand-written subset that drifts from the ledger")
    # The P2b pin stays satisfied on its own terms, unweakened.
    assert '"ZT_WARMUP_EXCLUDE": os.environ.get("ZT_WARMUP_EXCLUDE")' in src
    # 24 since C-20 added ZT_CERT_BOUND_TOKENS; 23 since the R1 close-out added ZT_BITSTREAM_SHA256; 22 after the v6 red-team remediation added three (19 at P4.6). The count is asserted here only
    # to catch the inventory being emptied or bypassed; the guarantee that
    # matters is the line above -- the artefact is built FROM the inventory, so
    # it grows with it automatically and cannot fall behind again.
    assert len(ALL_DEPLOYMENT_FLAGS) == 24


# --------------------------------------------------------------------------- #
# Q2 — the denominator
# --------------------------------------------------------------------------- #
def test_the_fp_rate_divides_by_adjudicated_not_served():
    from models.robustness import live_traffic_run

    src = inspect.getsource(live_traffic_run.main)
    assert "windows_adjudicated" in src and "adjudicated = n - blinded" in src, (
        "the FP denominator must be served MINUS blinded: a withheld window was "
        "never judged and cannot be a false positive")
    assert "clopper_pearson(attacks, adjudicated)" in src, (
        "the confidence interval must use the same denominator as the rate")


def test_unset_is_byte_identical_because_blinded_is_zero():
    """The default path must not move. With the flag unset there are no blinded
    windows, so adjudicated == served and the rate is arithmetically unchanged.
    """
    n, blinded = 2914, 0
    adjudicated = n - blinded
    assert adjudicated == n
    assert round(2 / adjudicated, 6) == round(2 / n, 6)


def test_armed_the_denominator_reproduces_the_committed_p2b_rate():
    """The number the fix is FOR: P2b committed 2 FP over 2726 adjudicated.

    Before the fix the harness reported 2/2914 = 0.000686 under a caption
    claiming the adjudicated denominator -- comparable to no committed figure.
    """
    n, blinded, fp = 2914, 188, 2
    adjudicated = n - blinded
    assert adjudicated == 2726, "P2b's committed adjudicated count"
    assert round(fp / adjudicated, 6) == 0.000734
    assert round(fp / n, 6) == 0.000686, "the old, understated figure"


def test_the_caption_no_longer_contradicts_the_number():
    """The original caption asserted 'the rate is over ADJUDICATED windows only'
    while the code divided by every served window. A caption that describes a
    different computation than the one performed is worse than no caption.
    """
    from models.robustness import live_traffic_run

    src = inspect.getsource(live_traffic_run.main)
    assert "`benign_fp_rate` is over ADJUDICATED windows only" in src
    assert "benign_fp_rate_all_served" in src, (
        "the pre-P4.5 denominator is kept for continuity and must be named as "
        "understating the rate when the flag is armed")
    assert "UNDERSTATES" in src


# --------------------------------------------------------------------------- #
# Q1 — the alert chain
# --------------------------------------------------------------------------- #
def test_the_webhook_opt_in_is_default_off_and_off_is_byte_identical():
    from models.robustness import live_traffic_run

    src = inspect.getsource(live_traffic_run.main)
    assert 'ap.add_argument("--alert-webhook", action="store_true"' in src, (
        "the webhook must be OPT-IN: store_true means absent == off")
    assert "if args.alert_webhook:" in src, (
        "nothing may be armed and no receiver started unless asked")


def test_arming_asserts_both_variables_through_the_production_resolver():
    """An armed URL that no channel routes to delivers nothing while looking
    armed. The channel list is read back through gateway.startup, not assumed
    from the value just written."""
    from models.robustness.live_traffic_run import arm_alert_webhook

    src = inspect.getsource(arm_alert_webhook)
    assert 'os.environ["ZT_ALERT_WEBHOOK_URL"]' in src
    assert 'os.environ["ZT_ALERT_CHANNELS"] = "webhook"' in src
    assert "default_alert_channels()" in src
    assert 'channels == ["webhook"]' in src


def test_arming_asserts_the_LIVE_alerter_carries_the_url():
    """get_alerter() is memoised; an alerter built before the env was armed has
    no destination and still logs a line reading exactly like success (P3
    break A). The cache must be dropped and the live object asserted."""
    from models.robustness.live_traffic_run import arm_alert_webhook

    src = inspect.getsource(arm_alert_webhook)
    assert "cache_clear()" in src
    assert "_webhook_url" in src
    assert "armed_url == rx.url" in src


def test_arming_happens_before_the_server_and_the_pipeline():
    """Order is the whole game: both construct alerter state from the env."""
    from models.robustness import live_traffic_run

    src = inspect.getsource(live_traffic_run.main)
    i_arm = src.index("if args.alert_webhook:")
    # Match the CALL SITES, not any mention of the names -- the arming block
    # carries a comment naming both functions, and a looser matcher finds that
    # comment instead and reports a false ordering violation.
    assert i_arm < src.index("server = serve_on_a_thread()"), \
        "arming must precede the server"
    assert i_arm < src.index("pipe, engine, extractor = build_pipeline()"), \
        "arming must precede the pipeline"


def test_the_chain_is_counted_at_both_ends_and_zero_is_explained():
    from models.robustness import live_traffic_run

    src = inspect.getsource(live_traffic_run.main)
    assert "counted_at_both_ends_agree" in src, (
        "a counter that only agrees with itself is the defect this rules out")
    assert "ZERO, BY DECISION" in src, (
        "with the webhook held, 0 delivered must be labelled a decision — not "
        "read as a delivery failure, and not left to be inferred")


def test_build_pipeline_wires_the_alert_path_as_production_does():
    """THE DEFECT THIS CAUGHT, and the reason it is a test and not a comment.

    ``gateway/startup.py`` builds the pipeline with FOUR arguments; the harness
    passed two. ``MonitoringPipeline`` then fell back to ``["websocket"]`` and
    built its OWN alerter -- which picks the webhook URL up from the environment
    and therefore LOOKS armed, while ``send_alert(alert, ["websocket"])`` never
    reaches the webhook branch.

    The armed run reported **dispatched 1, delivered 0, delivery_failed 0**: an
    alert that went nowhere with nothing recording a failure. Two arming
    assertions had already passed, because both checked the gateway's shared
    alerter -- not the object the pipeline actually used.

    A harness-local object is not the live one.
    """
    from models.robustness import live_traffic_run

    src = inspect.getsource(live_traffic_run.build_pipeline)
    assert "alerter=get_alerter_or_none()" in src, (
        "the pipeline must take the SHARED alerter, as gateway/startup.py does")
    assert "alert_channels=default_alert_channels()" in src, (
        "the pipeline must take the PRODUCTION channel list; its own default is "
        "['websocket'], which silently drops every webhook dispatch")


def test_the_receiver_is_stopped_so_it_cannot_outlive_the_run():
    from models.robustness import live_traffic_run

    assert "rx.stop()" in inspect.getsource(live_traffic_run.main)


# --------------------------------------------------------------------------- #
# Q4 — the capture residue
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("pattern", ["vlsi/reports/p2_fp_runs/",
                                     "vlsi/p2_block*.out"])
def test_the_p2_capture_residue_is_ignored_not_merely_untracked(pattern):
    """Untracked-and-unignored is one `git add -A` away from committing 193
    real-silicon CSVs. The ep2 artefacts got this right; these did not."""
    assert pattern in (REPO / ".gitignore").read_text(encoding="utf-8")

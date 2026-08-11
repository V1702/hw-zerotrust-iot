"""P4.6 / F3 — the harness READS the deployed state instead of asserting it.

THE DEFECT
==========
``alert_chain_run.py`` asserted that ``ZT_WARMUP_EXCLUDE`` was UNSET, in a block
whose own comment said it was there "to reproduce the DEPLOYED configuration".
P4 then promoted ``ZT_WARMUP_EXCLUDE=2``. From that moment the assertion encoded
the **opposite** of the deployed state: the script raised on the very host it
was written to certify. Scrubbing the variable as a workaround made the run's
own artefact record ``"promoted": false`` — which was false.

WHAT IS PINNED HERE
===================
Two things, and the second is the one that matters:

  * the script no longer aborts on a promoted flag — it reads and records it;
  * **a run always knows which arm it measured**, and says so in the artefact.
    That was the guard's real intent, and deleting the guard would have thrown
    it away as surely as leaving the assertion in place did.

The promoted/in-effect split is pinned too, because collapsing them into one
reading would be the same class of error one layer down: a process-scoped arm
is legitimately ``in_effect`` without being ``promoted``, and every "nothing is
promoted" claim in this project rests on exactly that distinction.
"""
from __future__ import annotations

import ast
import inspect
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CHAIN = REPO / "models" / "robustness" / "alert_chain_run.py"


# --------------------------------------------------------------------------- #
# The abort itself
# --------------------------------------------------------------------------- #
def test_the_harness_no_longer_asserts_the_deployed_flags_are_unset():
    """The literal defect: an assert over the I9 flags, which P4 inverted.

    Checked structurally rather than by substring, so a re-worded but equally
    fatal assertion cannot slip back in.
    """
    from models.robustness import alert_chain_run

    tree = ast.parse(CHAIN.read_text(encoding="utf-8"))
    main = next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "main")
    for node in ast.walk(main):
        if isinstance(node, ast.Assert):
            src = ast.unparse(node)
            for flag in alert_chain_run.I9_FLAGS:
                assert flag not in src, (
                    f"main() still asserts on {flag}; a promotion of it would "
                    f"abort the script on the host it certifies — F3")


def test_the_four_I9_flags_are_read_and_recorded_not_presumed():
    """Each of the four carries promoted + in_effect, labelled."""
    from core.config.hive import flag_state
    from models.robustness.alert_chain_run import I9_FLAGS

    assert I9_FLAGS == ("ZT_TRIAGE_BAND", "ZT_TRIAGE_PERSIST",
                        "ZT_WARMUP_EXCLUDE", "ZT_ALERT_POLICY")
    for flag in I9_FLAGS:
        st = flag_state(flag, env={})
        assert set(st) >= {"flag", "promoted", "in_effect", "agrees",
                           "source_of_in_effect"}


# --------------------------------------------------------------------------- #
# The arm — the part that keeps the guard's intent
# --------------------------------------------------------------------------- #
def test_an_explicit_argument_is_labelled_EXPLICIT_and_overrides_the_host():
    from models.robustness.alert_chain_run import resolve_arm

    arm, n = resolve_arm(2, env={"ZT_WARMUP_EXCLUDE": ""})
    assert (arm, n) == ("EXPLICIT", 2)
    # It overrides a DIFFERENT deployed value rather than silently agreeing.
    arm, n = resolve_arm(2, env={"ZT_WARMUP_EXCLUDE": "5"})
    assert (arm, n) == ("EXPLICIT", 2)


def test_no_argument_on_a_promoted_host_is_labelled_DEPLOYED():
    """The arm that did not exist before P4.6.

    With the flag promoted, running with no argument now MEASURES the deployed
    system. Before, it aborted on it.
    """
    from models.robustness.alert_chain_run import resolve_arm

    assert resolve_arm(None, env={"ZT_WARMUP_EXCLUDE": "2"}) == ("DEPLOYED", 2)


def test_no_argument_on_an_unpromoted_host_is_labelled_UNSET():
    from models.robustness.alert_chain_run import resolve_arm

    assert resolve_arm(None, env={}) == ("UNSET", None)
    # setx VAR "" blanks rather than deletes; empty is unset, as everywhere.
    assert resolve_arm(None, env={"ZT_WARMUP_EXCLUDE": ""}) == ("UNSET", None)


def test_each_arm_gets_its_OWN_caption_naming_the_state_it_ran_under():
    """P4.5's F2 was a caption asserting the opposite of the number beside it.

    So the captions are pinned to disagree with each other: one sentence that
    had to be true of every arm is how that defect happened.
    """
    from models.robustness.alert_chain_run import how_to_read_arm

    unset = how_to_read_arm("UNSET", None)
    deployed = how_to_read_arm("DEPLOYED", 2)
    explicit = how_to_read_arm("EXPLICIT", 2)

    assert unset != deployed != explicit
    assert "unpromoted" in unset.lower()
    assert "deployed" in deployed.lower() and "promoted" in deployed.lower()
    assert "process-scoped" in explicit.lower()
    # The DEPLOYED caption must NOT claim the fix is unpromoted -- that was the
    # precise falsehood the scrubbed workaround wrote into the artefact.
    assert "being unpromoted" not in deployed


def test_the_run_asserts_its_label_against_the_PIPELINES_resolved_value():
    """resolve_arm() is a reading only if something checks it against the
    object that actually ran. A label nothing cross-checks is a claim."""
    from models.robustness import alert_chain_run

    src = inspect.getsource(alert_chain_run.main)
    assert "pipe._warmup_exclude == effective_warmup" in src, (
        "nothing ties the labelled arm to the pipeline's resolved value; the "
        "artefact could name an arm the run did not measure")

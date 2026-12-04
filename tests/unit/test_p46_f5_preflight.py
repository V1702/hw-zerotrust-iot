"""P4.6 / F5 — a fresh checkout cannot run the live path, and now something says so.

THE DEFECT
==========
``certs/`` is entirely gitignored (no PKI material at all), the 94 REAL
captures are untracked, the queue sqlite is gitignored, and four deployment
values live only in the registry hive. Each absence failed **obscurely, three
layers down** — a missing anchor as a TLS error, a missing DB as a dashboard
500, an unpromoted flag as false positives P2b had already fixed.

THE FIX IS A DOCUMENTED BOOTSTRAP, NOT A BIGGER REPO
====================================================
No private key, no certificate and no capture is committed. The repo gets the
**list**, not the things. ``deployment/live_path_manifest.yaml`` is that list
and ``tools/preflight.py`` is the check, and they are the same list on purpose:
a documented dependency nothing verifies is how F5 happened.

THE FAILURE PATH IS EXERCISED, NOT ASSUMED
==========================================
§4.8's ``enqueue()`` reported 0 quarantines and read as a clean result because
it had **no producer**. A preflight that has never returned a failure is the
same defect wearing a new coat. So the tests below run it against a
deliberately-incomplete tree — built in ``tmp_path``, **never by moving the
real certificates or the irreplaceable captures**.
"""
from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MANIFEST = REPO / "deployment" / "live_path_manifest.yaml"


@pytest.fixture
def fresh_checkout(tmp_path):
    """A tree holding only what git actually tracks.

    This is what somebody cloning the repo gets: the model, the board registry
    and the calibration, and nothing else.
    """
    for rel in ("config/boards.yaml",
                "vlsi/reports/frontend_calibration.json",
                "models/trained/zerotrust_ai_v6.tflite"):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")
    (tmp_path / "certs").mkdir()
    (tmp_path / "certs" / ".gitkeep").write_bytes(b"")
    return tmp_path


# --------------------------------------------------------------------------- #
# The manifest
# --------------------------------------------------------------------------- #
def test_the_manifest_commits_the_LIST_and_never_the_THINGS():
    """The one rule that cannot be broken: no secret material in the repo."""
    from tools.preflight import load_manifest

    man = load_manifest()
    text = MANIFEST.read_text(encoding="utf-8")
    assert "BEGIN PRIVATE KEY" not in text
    assert "BEGIN RSA PRIVATE KEY" not in text
    assert "BEGIN CERTIFICATE" not in text
    # The secret-bearing entries are named as paths, which is the point.
    secrets = [e["id"] for e in man["artefacts"] if e.get("secret")]
    assert {"gateway_key", "ca_key"} <= set(secrets)


def test_every_entry_says_what_it_is_where_it_comes_from_and_its_CLASS():
    from tools.preflight import load_manifest

    man = load_manifest()
    for entry in man["artefacts"]:
        for field in ("id", "path", "what", "comes_from", "regenerate",
                      "class", "required_for"):
            assert entry.get(field), f"{entry.get('id')} is missing {field}"
        assert entry["class"] in ("REGENERABLE", "IRREPLACEABLE")


def test_the_94_captures_are_IRREPLACEABLE_and_the_manifest_says_so():
    """They cost board time and a 31% ILA yield. A new campaign produces
    DIFFERENT captures, and every committed FP figure is scored on THESE."""
    from tools.preflight import load_manifest

    man = load_manifest()
    caps = next(e for e in man["artefacts"] if e["id"] == "p2_real_captures")
    assert caps["class"] == "IRREPLACEABLE"
    assert "NOTHING REGENERATES THESE" in caps["regenerate"]


def test_the_board_is_listed_as_irreplaceable_hardware():
    from tools.preflight import load_manifest

    board = load_manifest()["hardware"][0]
    assert board["serial"] == "210292B578F2A"
    assert board["class"] == "IRREPLACEABLE"


# --------------------------------------------------------------------------- #
# THE FAILURE PATH — the part that stops this being §4.8's enqueue()
# --------------------------------------------------------------------------- #
def test_a_fresh_checkout_FAILS_and_names_every_missing_artefact(
        fresh_checkout):
    from tools.preflight import preflight

    report = preflight(root=fresh_checkout, check_env=False)

    assert report["ok"] is False, (
        "a tree with no PKI, no DB and no captures passed the preflight — the "
        "check cannot fail, which is exactly the defect it exists to prevent")
    missing = {c["id"] for c in report["missing"]}
    assert {"pki_trust_anchor", "gateway_leaf", "gateway_key",
            "quarantine_queue_db", "p2_real_captures"} <= missing


def test_the_failure_names_the_REGENERATION_COMMAND_for_each(fresh_checkout):
    """Naming what is missing is half of it; the other half is what to do."""
    from tools.preflight import preflight, render

    text = render(preflight(root=fresh_checkout, check_env=False))
    assert "PREFLIGHT FAILED" in text
    assert "bash deployment/scripts/gen_pki.sh" in text
    assert "python -m gateway.db.migrate" in text


def test_missing_IRREPLACEABLE_artefacts_are_called_out_separately(
        fresh_checkout):
    """Losing a regenerable artefact costs a command. Losing the captures
    costs a board campaign. The report must not present them as equal."""
    from tools.preflight import preflight, render

    report = preflight(root=fresh_checkout, check_env=False)
    assert report["missing_irreplaceable"] == ["p2_real_captures"]
    assert "IRREPLACEABLE" in render(report)


def test_an_EMPTY_capture_directory_counts_as_missing(fresh_checkout):
    """exists() is not presence.

    An empty p2_fp_runs/ would pass a bare existence check and then produce a
    census of 0 admissible captures — which reads as a corpus problem rather
    than a missing corpus. Existence-is-not-loadability, the boards.yaml
    lesson, applied one directory over.
    """
    from tools.preflight import preflight

    (fresh_checkout / "vlsi" / "reports" / "p2_fp_runs").mkdir(parents=True)
    report = preflight(root=fresh_checkout, check_env=False)

    caps = next(c for c in report["artefacts"] if c["id"] == "p2_real_captures")
    assert caps["present"] is False
    assert "0 CSVs" in caps["detail"]


@pytest.mark.host_only("needs the deployed host's PKI, queue DB and the IRREPLACEABLE P2 captures, none of which are in git")
def test_the_exit_code_is_nonzero_on_failure_and_zero_on_success(
        fresh_checkout, capsys):
    """A preflight nothing can act on is a log line."""
    from tools.preflight import main

    assert main(["--root", str(fresh_checkout), "--no-env"]) == 1
    assert main(["--root", str(REPO), "--no-env"]) == 0


# --------------------------------------------------------------------------- #
# The environment half
# --------------------------------------------------------------------------- #
def test_the_env_check_asks_the_HIVE_not_the_process(monkeypatch):
    """A value that governs only this process is not a value the host has.

    ``setx`` does not reach a running shell; the inverse — a process-scoped arm
    that a new logon would lose — is the trap that already fired once, and the
    report has to be able to say which it is looking at.
    """
    import inspect

    from tools import preflight as pf

    src = inspect.getsource(pf._check_env)
    assert "flag_state" in src
    assert 'promoted = st["promoted"]' in src
    assert 'st["in_effect"]' in src, (
        "the process reading must be carried alongside, or the setx trap "
        "presents as an inexplicable mismatch")


def test_a_process_only_arm_is_reported_as_NOT_promoted(monkeypatch):
    from tools.preflight import _check_env

    monkeypatch.setenv("ZT_READY_STRICT", "1")
    result = _check_env({"id": "ZT_READY_STRICT", "expected": "1",
                         "class": "REGENERABLE", "what": "strict readiness",
                         "regenerate": "setx ZT_READY_STRICT 1"})

    assert result["in_effect"] == "1"
    assert result["promoted"] is None
    assert result["present"] is False
    assert "new logon would lose it" in result["detail"]


def test_the_four_live_flags_are_in_the_manifest_with_their_deployed_values():
    from tools.preflight import load_manifest

    env = {e["id"]: str(e["expected"]) for e in load_manifest()["environment"]}
    assert env == {"ZT_MODEL_VERSION": "v6", "ZT_WINDOW_ALERT": "10:3",
                   "ZT_TRIAGE_UI": "1", "ZT_WARMUP_EXCLUDE": "2"}

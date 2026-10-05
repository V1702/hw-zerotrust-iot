"""Workstream D6 — the fleet calibration registry.

``ZT_RAW_FRONTEND`` is a PER-BOARD absolute path. With more than one board
there was no resolver, and getting it wrong is not a soft failure: applying
one board's affine calibration to another inverts the defect it corrects
(measured on this host: benign FP 0.02 -> 1.00, all 50 traces UNKNOWN).

So the rule under test is: resolve exactly, or refuse. Never guess.
"""
import json
import os
import subprocess
import sys

import pytest

from core.sidechannel.feature_extractor import (
    BOARDS_REGISTRY, BOARD_SERIAL_ENV, UnknownBoardError, load_board_registry,
    raw_frontend_status, resolve_raw_frontend_path)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(autouse=True)
def _both_flags_unset(monkeypatch):
    """Neither flag is set on this host, and tests must not leave one set."""
    monkeypatch.delenv("ZT_RAW_FRONTEND", raising=False)
    monkeypatch.delenv(BOARD_SERIAL_ENV, raising=False)


@pytest.fixture
def registry(tmp_path):
    def _make(text):
        path = tmp_path / "boards.yaml"
        path.write_text(text, encoding="utf-8")
        return str(path)
    return _make


# --------------------------------------------------------------------------- #
# Gate D6: nothing set => unchanged
# --------------------------------------------------------------------------- #
def test_nothing_set_resolves_to_none():
    assert resolve_raw_frontend_path() == (None, "none")


def test_nothing_set_emits_no_d6_keys():
    """Gate D6: describe() must be byte-identical to the pre-D baseline."""
    status = raw_frontend_status()
    assert status == {"raw_frontend": None, "raw_frontend_active": False,
                      "raw_frontend_error": None}


def test_describe_is_byte_identical_with_both_flags_unset():
    """The strong form, in a clean interpreter."""
    env = dict(os.environ)
    env.pop("ZT_RAW_FRONTEND", None)
    env.pop(BOARD_SERIAL_ENV, None)
    proc = subprocess.run(
        [sys.executable, "-c",
         "import json;from core.model_registry import describe;"
         "print(json.dumps(describe(),sort_keys=True))"],
        cwd=REPO_ROOT, capture_output=True, text=True, env=env, timeout=300)
    assert proc.returncode == 0, proc.stderr[-2000:]
    cfg = json.loads(proc.stdout.strip().splitlines()[-1])
    assert cfg["raw_frontend"] is None
    assert cfg["raw_frontend_active"] is False
    assert "raw_frontend_serial" not in cfg
    assert "raw_frontend_source" not in cfg


# --------------------------------------------------------------------------- #
# The shipped registry
# --------------------------------------------------------------------------- #
def test_the_shipped_registry_parses():
    boards = load_board_registry()
    assert boards, "config/boards.yaml must ship at least the known board"


def test_every_shipped_board_names_a_calibration_that_exists():
    for serial, entry in load_board_registry().items():
        calibration = entry["calibration"]
        full = os.path.join(REPO_ROOT, calibration.replace("/", os.sep))
        assert os.path.exists(full), f"{serial}: missing {calibration}"


def test_every_shipped_board_calibration_actually_loads():
    """Existence is not loadability.

    D6 shipped an entry naming vlsi/reports/v5rs_raw_frontend_zerotrust_ai_v6.json
    -- a file that exists, but is the RF-1..RF-8 GATE REPORT, which carries the
    constants nested under "front_end" rather than at the top level. It passed
    the existence test above and raised KeyError: 'mu_dev' at every real use, so
    the registry never once loaded (found 2026-08-06). Any JSON in the repo
    satisfies existence; only this asserts the artefact is a calibration.
    """
    from vlsi.sca.raw_frontend import AffineFrontEnd
    for serial, entry in load_board_registry().items():
        full = os.path.join(REPO_ROOT, entry["calibration"].replace("/", os.sep))
        fe = AffineFrontEnd.from_calibration_file(full)          # must not raise
        assert fe.mu_dev > 0, serial
        assert fe.sd_dev > 0, serial
        assert fe.sd_eff > 0, serial


def test_every_shipped_serial_reports_a_clean_front_end_status(monkeypatch):
    """The surface an operator actually reads.

    raw_frontend_status() is what core.model_registry.describe() and
    `python -m gateway --check` render. The mis-pointed entry surfaced here as
    raw_frontend_error "KeyError: 'mu_dev'" with active false, and took
    gateway --check to rc 1 / ready false.
    """
    for serial in load_board_registry():
        monkeypatch.setenv(BOARD_SERIAL_ENV, serial)
        status = raw_frontend_status()
        assert status["raw_frontend_error"] is None, f"{serial}: {status}"
        assert status["raw_frontend_active"] is True, f"{serial}: {status}"
        assert status["raw_frontend_source"] == "registry", serial
        assert status["raw_frontend_serial"] == serial


def test_the_registry_ships_exactly_the_expected_keys():
    """YAML silently keeps the LAST of two identical keys.

    The board is registered twice on purpose -- hardware serial plus the
    logical alias D6 shipped -- so a fumbled duplicate would look like a
    successful load. Pin the count and every spelling. R1 (fix round) added
    the third key: the same board on the hl_cap_top bitstream, which has its
    own calibration and must NOT share v84's.
    """
    registry = load_board_registry()
    assert set(registry) == {"210292B578F2A", "nexys-a7-50t-dev",
                             "210292B578F2A-hlcap"}, sorted(registry)
    assert len(registry) == 3
    assert (registry["210292B578F2A-hlcap"]["calibration"]
            != registry["210292B578F2A"]["calibration"]), "hlcap needs its own calibration"
    assert (registry["210292B578F2A"]["calibration"]
            == registry["nexys-a7-50t-dev"]["calibration"]), "alias must not drift"


def test_every_shipped_board_records_its_evidence():
    """A registry entry with no stated evidence is a guess with a filename."""
    for serial, entry in load_board_registry().items():
        assert entry.get("evidence"), serial


# --------------------------------------------------------------------------- #
# Resolution order
# --------------------------------------------------------------------------- #
def test_a_known_serial_resolves_from_the_registry(monkeypatch, registry):
    path = registry(
        "boards:\n"
        "  BOARD-123:\n"
        "    calibration: vlsi/reports/v5rs_raw_frontend_zerotrust_ai_v6.json\n")
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-123")
    resolved, source = resolve_raw_frontend_path(registry_path=path)
    assert source == "registry"
    assert resolved.endswith("v5rs_raw_frontend_zerotrust_ai_v6.json")
    assert os.path.isabs(resolved)


def test_the_real_shipped_serial_resolves(monkeypatch):
    serial = next(iter(load_board_registry()))
    monkeypatch.setenv(BOARD_SERIAL_ENV, serial)
    resolved, source = resolve_raw_frontend_path()
    assert source == "registry"
    assert os.path.exists(resolved)


def test_an_explicit_path_beats_a_set_serial(monkeypatch, registry):
    path = registry("boards:\n  BOARD-123:\n    calibration: a/b.json\n")
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-123")
    monkeypatch.setenv("ZT_RAW_FRONTEND", "C:/explicit/override.json")
    resolved, source = resolve_raw_frontend_path(registry_path=path)
    assert source == "explicit"
    assert resolved == "C:/explicit/override.json"


def test_an_explicit_path_does_not_need_the_registry_at_all(monkeypatch):
    monkeypatch.setenv("ZT_RAW_FRONTEND", "C:/explicit/override.json")
    assert resolve_raw_frontend_path() == ("C:/explicit/override.json", "explicit")


# --------------------------------------------------------------------------- #
# The gate: an unknown serial NEVER falls back
# --------------------------------------------------------------------------- #
def test_an_unknown_serial_raises_and_never_falls_back(monkeypatch, registry):
    path = registry("boards:\n  BOARD-123:\n    calibration: a/b.json\n")
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-999")
    with pytest.raises(UnknownBoardError) as excinfo:
        resolve_raw_frontend_path(registry_path=path)
    message = str(excinfo.value)
    assert "BOARD-999" in message
    assert "BOARD-123" in message, "the error should list what IS known"


def test_an_unknown_serial_is_a_readiness_failure(monkeypatch):
    """Not a silent fallback -- the same rule an unloadable path already had."""
    monkeypatch.setenv(BOARD_SERIAL_ENV, "NOT-A-REAL-BOARD")
    status = raw_frontend_status()
    assert status["raw_frontend_active"] is False
    assert status["raw_frontend"] is None
    assert "UnknownBoardError" in status["raw_frontend_error"]
    assert status["raw_frontend_serial"] == "NOT-A-REAL-BOARD"


def test_an_unknown_serial_never_borrows_another_boards_calibration(monkeypatch):
    monkeypatch.setenv(BOARD_SERIAL_ENV, "NOT-A-REAL-BOARD")
    known = next(iter(load_board_registry().values()))["calibration"]
    status = raw_frontend_status()
    assert status["raw_frontend"] is None
    assert known not in json.dumps(status)


def test_a_serial_listed_without_a_calibration_path_raises(monkeypatch, registry):
    path = registry("boards:\n  BOARD-123:\n    part: xc7a50t\n")
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-123")
    with pytest.raises(UnknownBoardError):
        resolve_raw_frontend_path(registry_path=path)


def test_a_missing_registry_file_still_refuses_rather_than_falling_back(
        monkeypatch, tmp_path):
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-123")
    with pytest.raises(UnknownBoardError):
        resolve_raw_frontend_path(registry_path=str(tmp_path / "absent.yaml"))


def test_a_malformed_registry_still_refuses(monkeypatch, registry):
    path = registry("boards: [this, is, not, a, mapping]\n")
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-123")
    with pytest.raises(UnknownBoardError):
        resolve_raw_frontend_path(registry_path=path)


# --------------------------------------------------------------------------- #
# Status reporting
# --------------------------------------------------------------------------- #
def test_status_reports_the_source_for_an_explicit_path(monkeypatch, tmp_path):
    bogus = tmp_path / "calib.json"
    bogus.write_text("{ not valid calibration }", encoding="utf-8")
    monkeypatch.setenv("ZT_RAW_FRONTEND", str(bogus))
    status = raw_frontend_status()
    assert status["raw_frontend_source"] == "explicit"
    assert status["raw_frontend_serial"] is None
    assert status["raw_frontend_error"]      # broken file stays a failure


def test_status_reports_the_source_for_a_registry_hit(monkeypatch):
    serial = next(iter(load_board_registry()))
    monkeypatch.setenv(BOARD_SERIAL_ENV, serial)
    status = raw_frontend_status()
    assert status["raw_frontend_source"] == "registry"
    assert status["raw_frontend_serial"] == serial


def test_this_host_has_neither_flag_set_outside_monkeypatch():
    """Invariant: both stay UNSET here. On synthetic traces the front-end
    inverts the defect it fixes."""
    assert not os.environ.get("ZT_RAW_FRONTEND", "").strip()
    assert not os.environ.get(BOARD_SERIAL_ENV, "").strip()

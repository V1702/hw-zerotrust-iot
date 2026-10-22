"""Workstream D6 — the fleet calibration registry, keyed by (serial, bitstream).

``ZT_RAW_FRONTEND`` is a PER-BOARD absolute path. With more than one board
there was no resolver, and getting it wrong is not a soft failure: applying
one board's affine calibration to another inverts the defect it corrects
(measured on this host: benign FP 0.02 -> 1.00, all 50 traces UNKNOWN).

R1 close-out: the SAME board on a different bitstream is a different sensor
(hl_cap_top reads 98 LSB below v84_ila on 210292B578F2A), so the key is the
pair (hardware serial, bitstream SHA-256).

So the rule under test is: resolve exactly, or refuse. Never guess.
"""
import json
import os
import subprocess
import sys

import pytest

from core.sidechannel.feature_extractor import (
    BITSTREAM_ENV, BOARDS_REGISTRY, BOARD_SERIAL_ENV, UnknownBoardError,
    UnregisteredCalibrationError, capture_identity, frontend_for,
    frontend_for_capture, load_board_registry, lookup_calibration,
    raw_frontend_status, registered_pairs, resolve_raw_frontend_path)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERIAL = "210292B578F2A"
V84 = "f0e5d376bc0b0e2c4f207f7f15540b728ad4d3eef99d55907311ad015556e10e"
HLCAP = "13b281a331f6f2adc28af875292e2d04a985dffaafe64bf02020209590bad349"
V84_CAL = "vlsi/reports/frontend_calibration.json"
HLCAP_CAL = "vlsi/reports/frontend_calibration_hlcap.json"
HLCAP_CAPTURE = os.path.join(REPO_ROOT, "vlsi", "reports", "r1_fresh_benign", "run01.csv")
V84_CAPTURE = os.path.join(REPO_ROOT, "vlsi", "reports", "factor3_runs", "run01.csv")


def _yaml(serial="BOARD-123", digest="ab" * 32, cal="a/b.json"):
    return (f"boards:\n  {serial}:\n    calibrations:\n"
            f"      {digest}:\n        calibration: {cal}\n")


@pytest.fixture(autouse=True)
def _flags_unset(monkeypatch):
    """None of the flags is set on this host, and tests must not leave one set."""
    monkeypatch.delenv("ZT_RAW_FRONTEND", raising=False)
    monkeypatch.delenv(BOARD_SERIAL_ENV, raising=False)
    monkeypatch.delenv(BITSTREAM_ENV, raising=False)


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
    for k in ("ZT_RAW_FRONTEND", BOARD_SERIAL_ENV, BITSTREAM_ENV):
        env.pop(k, None)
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
    assert "raw_frontend_bitstream" not in cfg


# --------------------------------------------------------------------------- #
# The shipped registry
# --------------------------------------------------------------------------- #
def test_the_shipped_registry_parses():
    assert load_board_registry(), "config/boards.yaml must ship the known board"


def test_the_registry_ships_exactly_the_expected_pairs():
    """YAML silently keeps the LAST of two identical keys, so pin every pair."""
    pairs = {(p["serial"], p["bitstream_sha256"]): p["calibration"]
             for p in registered_pairs()}
    assert pairs == {(SERIAL, V84): V84_CAL, (SERIAL, HLCAP): HLCAP_CAL}
    assert set(load_board_registry()) == {SERIAL, "nexys-a7-50t-dev"}


R3_TORN = ["9cf4e1c4e0c92f95c208983cc68f17519b117ac100eeb589422c77e856b6193a",
           "9cf039b66560fe7c12eaafc6ca88a50d76ce6e0786185b48a92eeeafb3ba2bb3"]


def test_invalid_r3_detector_calibrations_are_refused(tmp_path):
    """Both R3 detector calibrations came from torn running RO-counter reads (every B0 =
    4621 + k*16384). Neither is shipped, the loader refuses them, and re-registering one (here
    in a planted registry, both sections) is still refused: fail closed."""
    assert not set(load_board_registry()[SERIAL].get("r3_detector") or {}) & set(R3_TORN)
    planted = tmp_path / "boards.yaml"
    cal = os.path.join(REPO_ROOT, "vlsi", "reports", "r3_calibration_9cf4e1c4e0c92f95.json")
    planted.write_text("boards:\n  %s:\n    r3_detector:\n%s" % (SERIAL, "".join(
        f"      {d}:\n        calibration: {cal}\n" for d in R3_TORN)), encoding="utf-8")
    for digest in R3_TORN:
        with pytest.raises(UnregisteredCalibrationError, match="REVOKED"):
            lookup_calibration(SERIAL, digest, section="r3_detector")
        with pytest.raises(UnregisteredCalibrationError, match="REVOKED"):
            lookup_calibration(SERIAL, digest, registry_path=str(planted), section="r3_detector")
        assert all(p["bitstream_sha256"] != digest for p in registered_pairs())
    # control: the same planted registry resolves an unrevoked digest, so the refusal is the denylist
    ok = "ab" * 32
    planted.write_text("boards:\n  %s:\n    r3_detector:\n      %s:\n        calibration: %s\n"
                       % (SERIAL, ok, cal), encoding="utf-8")
    assert lookup_calibration(SERIAL, ok, registry_path=str(planted), section="r3_detector") == cal


def test_no_serial_is_an_invented_suffix():
    """The serial-only key forced '210292B578F2A-hlcap'. Never again."""
    assert not any("-hlcap" in s for s in load_board_registry())


def test_every_registered_pair_names_its_bitstream_with_the_matching_digest():
    import hashlib
    for p in registered_pairs():
        full = os.path.join(REPO_ROOT, p["bitstream"].replace("/", os.sep))
        if not os.path.exists(full):
            pytest.skip(f"{p['bitstream']} not on this host")
        with open(full, "rb") as fh:
            assert hashlib.sha256(fh.read()).hexdigest() == p["bitstream_sha256"]


def test_every_registered_calibration_actually_loads():
    """Existence is not loadability (D6 shipped a gate report as a calibration
    and it raised KeyError: 'mu_dev' at every real use, 2026-08-06)."""
    for p in registered_pairs():
        fe = frontend_for(p["serial"], p["bitstream_sha256"])     # must not raise
        assert fe.mu_dev > 0 and fe.sd_dev > 0 and fe.sd_eff > 0, p


def test_every_registered_pair_records_its_evidence():
    """A registry entry with no stated evidence is a guess with a filename."""
    for p in registered_pairs():
        assert p.get("evidence"), p
    for serial, entry in load_board_registry().items():
        if entry.get("alias_of"):
            assert entry.get("evidence"), serial


def test_the_alias_resolves_to_the_same_calibrations():
    for digest in (V84, HLCAP):
        assert (lookup_calibration("nexys-a7-50t-dev", digest)
                == lookup_calibration(SERIAL, digest))


def test_every_registered_pair_reports_a_clean_front_end_status(monkeypatch):
    for p in registered_pairs():
        monkeypatch.setenv(BOARD_SERIAL_ENV, p["serial"])
        monkeypatch.setenv(BITSTREAM_ENV, p["bitstream_sha256"])
        status = raw_frontend_status()
        assert status["raw_frontend_error"] is None, status
        assert status["raw_frontend_active"] is True, status
        assert status["raw_frontend_source"] == "registry"
        assert status["raw_frontend_serial"] == p["serial"]
        assert status["raw_frontend_bitstream"] == p["bitstream_sha256"]


# --------------------------------------------------------------------------- #
# Resolution order
# --------------------------------------------------------------------------- #
def test_a_known_pair_resolves_from_the_registry(monkeypatch, registry):
    path = registry(_yaml(cal="vlsi/reports/frontend_calibration.json"))
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-123")
    monkeypatch.setenv(BITSTREAM_ENV, "ab" * 32)
    resolved, source = resolve_raw_frontend_path(registry_path=path)
    assert source == "registry"
    assert resolved.endswith("frontend_calibration.json") and os.path.isabs(resolved)


def test_the_two_bitstreams_of_one_board_resolve_to_different_calibrations():
    assert lookup_calibration(SERIAL, V84) != lookup_calibration(SERIAL, HLCAP)
    assert frontend_for(SERIAL, V84).mu_dev == 2859.0
    assert frontend_for(SERIAL, HLCAP).mu_dev == 2761.0


def test_an_explicit_path_with_no_pair_is_REFUSED(monkeypatch):
    monkeypatch.setenv("ZT_RAW_FRONTEND", os.path.join(REPO_ROOT, HLCAP_CAL))
    with pytest.raises(UnregisteredCalibrationError, match="without"):
        resolve_raw_frontend_path()
    assert raw_frontend_status()["raw_frontend_active"] is False


def test_an_explicit_path_with_a_serial_only_is_REFUSED(monkeypatch):
    monkeypatch.setenv("ZT_RAW_FRONTEND", os.path.join(REPO_ROOT, HLCAP_CAL))
    monkeypatch.setenv(BOARD_SERIAL_ENV, SERIAL)
    with pytest.raises(UnregisteredCalibrationError, match=BITSTREAM_ENV):
        resolve_raw_frontend_path()
    assert raw_frontend_status()["raw_frontend_active"] is False


def test_an_explicit_path_with_a_digest_only_is_REFUSED(monkeypatch):
    monkeypatch.setenv("ZT_RAW_FRONTEND", os.path.join(REPO_ROOT, HLCAP_CAL))
    monkeypatch.setenv(BITSTREAM_ENV, HLCAP)
    with pytest.raises(UnregisteredCalibrationError, match=BOARD_SERIAL_ENV):
        resolve_raw_frontend_path()
    assert raw_frontend_status()["raw_frontend_active"] is False


def test_an_explicit_wrong_file_for_a_valid_pair_is_REFUSED(monkeypatch):
    monkeypatch.setenv(BOARD_SERIAL_ENV, SERIAL)
    monkeypatch.setenv(BITSTREAM_ENV, HLCAP)
    monkeypatch.setenv("ZT_RAW_FRONTEND", os.path.join(REPO_ROOT, V84_CAL))
    with pytest.raises(UnregisteredCalibrationError, match="not the registered"):
        resolve_raw_frontend_path()
    assert raw_frontend_status()["raw_frontend_active"] is False


def test_frontend_for_refuses_an_explicit_path_without_a_digest():
    with pytest.raises(UnregisteredCalibrationError):
        frontend_for(SERIAL, None, os.path.join(REPO_ROOT, HLCAP_CAL))


def test_an_explicit_path_must_match_the_pair_when_one_is_given(monkeypatch):
    monkeypatch.setenv(BOARD_SERIAL_ENV, SERIAL)
    monkeypatch.setenv(BITSTREAM_ENV, HLCAP)
    monkeypatch.setenv("ZT_RAW_FRONTEND", os.path.join(REPO_ROOT, V84_CAL))
    with pytest.raises(UnregisteredCalibrationError):
        resolve_raw_frontend_path()
    monkeypatch.setenv("ZT_RAW_FRONTEND", os.path.join(REPO_ROOT, HLCAP_CAL))
    assert resolve_raw_frontend_path()[1] == "explicit"


# --------------------------------------------------------------------------- #
# The gate: an unregistered pair NEVER falls back
# --------------------------------------------------------------------------- #
def test_a_serial_without_a_bitstream_digest_is_refused(monkeypatch):
    monkeypatch.setenv(BOARD_SERIAL_ENV, SERIAL)
    with pytest.raises(UnregisteredCalibrationError, match="no bitstream SHA-256"):
        resolve_raw_frontend_path()
    status = raw_frontend_status()
    assert status["raw_frontend_active"] is False
    assert "UnregisteredCalibrationError" in status["raw_frontend_error"]


def test_a_known_serial_on_an_unknown_bitstream_is_refused(monkeypatch):
    monkeypatch.setenv(BOARD_SERIAL_ENV, SERIAL)
    monkeypatch.setenv(BITSTREAM_ENV, "cd" * 32)
    with pytest.raises(UnregisteredCalibrationError) as ei:
        resolve_raw_frontend_path()
    assert V84 in str(ei.value) and HLCAP in str(ei.value), "list what IS known"
    assert raw_frontend_status()["raw_frontend"] is None


def test_an_unknown_serial_raises_and_never_falls_back(monkeypatch, registry):
    path = registry(_yaml())
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-999")
    monkeypatch.setenv(BITSTREAM_ENV, "ab" * 32)
    with pytest.raises(UnknownBoardError) as excinfo:
        resolve_raw_frontend_path(registry_path=path)
    assert "BOARD-999" in str(excinfo.value) and "BOARD-123" in str(excinfo.value)


def test_an_unknown_serial_is_a_readiness_failure(monkeypatch):
    monkeypatch.setenv(BOARD_SERIAL_ENV, "NOT-A-REAL-BOARD")
    monkeypatch.setenv(BITSTREAM_ENV, V84)
    status = raw_frontend_status()
    assert status["raw_frontend_active"] is False
    assert status["raw_frontend"] is None
    assert "UnknownBoardError" in status["raw_frontend_error"]
    assert status["raw_frontend_serial"] == "NOT-A-REAL-BOARD"
    assert V84_CAL not in json.dumps(status)


def test_a_serial_listed_without_calibrations_raises(monkeypatch, registry):
    path = registry("boards:\n  BOARD-123:\n    part: xc7a50t\n")
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-123")
    monkeypatch.setenv(BITSTREAM_ENV, "ab" * 32)
    with pytest.raises(UnknownBoardError):
        resolve_raw_frontend_path(registry_path=path)


def test_a_legacy_serial_only_entry_is_refused(monkeypatch, registry):
    """The pre-close-out format (serial -> calibration) has no bitstream: refused."""
    path = registry("boards:\n  BOARD-123:\n    calibration: a/b.json\n")
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-123")
    monkeypatch.setenv(BITSTREAM_ENV, "ab" * 32)
    with pytest.raises(UnknownBoardError):
        resolve_raw_frontend_path(registry_path=path)


def test_a_missing_registry_file_still_refuses(monkeypatch, tmp_path):
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-123")
    monkeypatch.setenv(BITSTREAM_ENV, "ab" * 32)
    with pytest.raises(UnknownBoardError):
        resolve_raw_frontend_path(registry_path=str(tmp_path / "absent.yaml"))


def test_a_malformed_registry_still_refuses(monkeypatch, registry):
    path = registry("boards: [this, is, not, a, mapping]\n")
    monkeypatch.setenv(BOARD_SERIAL_ENV, "BOARD-123")
    monkeypatch.setenv(BITSTREAM_ENV, "ab" * 32)
    with pytest.raises(UnknownBoardError):
        resolve_raw_frontend_path(registry_path=path)


# --------------------------------------------------------------------------- #
# Loading a recorded capture: the pair comes from the capture's own metadata
# --------------------------------------------------------------------------- #
needs_captures = pytest.mark.skipif(
    not (os.path.exists(HLCAP_CAPTURE) and os.path.exists(V84_CAPTURE)),
    reason="recorded captures not on this host")


@needs_captures
def test_v84_calibration_on_hl_cap_top_data_is_REFUSED():
    """The negative test the close-out asked for, on a real hl_cap_top capture."""
    ident = capture_identity(HLCAP_CAPTURE)
    assert (ident["board_serial"], ident["bitstream_sha256"]) == (SERIAL, HLCAP)
    with pytest.raises(UnregisteredCalibrationError, match="not the registered transform"):
        frontend_for_capture(HLCAP_CAPTURE, calibration_path=V84_CAL)


@needs_captures
def test_hl_cap_top_calibration_on_v84_data_is_REFUSED():
    with pytest.raises(UnregisteredCalibrationError):
        frontend_for_capture(V84_CAPTURE, calibration_path=HLCAP_CAL)


@needs_captures
def test_each_capture_loads_its_own_pairs_transform():
    assert frontend_for_capture(HLCAP_CAPTURE).mu_dev == 2761.0
    assert frontend_for_capture(V84_CAPTURE).mu_dev == 2859.0
    assert frontend_for_capture(HLCAP_CAPTURE, calibration_path=HLCAP_CAL).mu_dev == 2761.0


def test_a_capture_with_no_recorded_bitstream_is_REFUSED(tmp_path):
    cap = tmp_path / "run01.csv"
    cap.write_text("x\n")
    with pytest.raises(UnregisteredCalibrationError, match="no recorded"):
        frontend_for_capture(str(cap))


def test_a_capture_whose_pair_has_no_transform_is_REFUSED(tmp_path):
    cap = tmp_path / "run01.csv"
    cap.write_text("x\n")
    (tmp_path / "run01.json").write_text(json.dumps(
        {"board_serial": SERIAL, "bitstream_sha256": "ef" * 32}))
    with pytest.raises(UnregisteredCalibrationError, match="no registered"):
        frontend_for_capture(str(cap))


def test_this_host_has_none_of_the_flags_set_outside_monkeypatch():
    """Invariant: all stay UNSET here. On synthetic traces the front-end
    inverts the defect it fixes."""
    for k in ("ZT_RAW_FRONTEND", BOARD_SERIAL_ENV, BITSTREAM_ENV):
        assert not os.environ.get(k, "").strip(), k


def test_registry_path_constant_points_at_the_shipped_file():
    assert BOARDS_REGISTRY.endswith(os.path.join("config", "boards.yaml"))

"""Tests for the live-traffic gap closure (G1-G4, 2026-08-09).

Each test pins a defect that was *found by running the system*, not by reading
it. They are cheap and offline: no board, no gateway, no model.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- #
# G1 — the 4x401. Two causes, and the second one was missing from the record.
# --------------------------------------------------------------------------- #
def test_token_ttl_is_shorter_than_the_live_run_probe_gap():
    """The committed rule "carry the token" is NOT sufficient, and this is why.

    The live run authenticated at 13:20:15 and probed the dashboard at
    13:55:31 — 2116 s apart — against a 900 s token TTL. A carried token would
    have been expired for 1216 s. If someone ever raises the TTL past the gap
    this test stops being meaningful, which is the point: it fails loudly rather
    than letting the reasoning rot.
    """
    from core.zerotrust.auth_engine import TOKEN_TTL_SECONDS

    live_run_gap_s = 2116
    assert TOKEN_TTL_SECONDS == 900
    assert TOKEN_TTL_SECONDS < live_run_gap_s, (
        "the 4x401 analysis assumes the carried token had expired; if the TTL "
        "now exceeds the 2116 s probe gap, re-derive it")


def test_token_carrier_mints_exactly_once_and_refreshes_before_exp():
    """The carrier's contract, checked without a gateway.

    ``mints`` must be 1 for the life of the object — a second
    ``IdentityManager`` inside one process is still a second root, which is what
    produced ``AUTH cert_invalid: device=dev_live_p3_probe``. And the refresh
    must fire *before* ``exp``, not on a 401, because ``/auth/refresh`` requires
    a still-valid token.
    """
    from models.robustness.dashboard_payload_probe import TokenCarrier

    carrier = TokenCarrier.__new__(TokenCarrier)   # no gateway, no network
    calls = []

    class _FakeResp:
        status_code = 200

        @staticmethod
        def json():
            return {"access_token": "t2", "expires_in": 900}

    class _FakeHttpx:
        @staticmethod
        def post(url, **kw):
            calls.append(url)
            return _FakeResp()

    carrier._httpx = _FakeHttpx
    reported = []
    carrier._report_schr = reported.append           # R2: an SCHR is reported before a refresh
    carrier.port = 1
    carrier.device_id = "d"
    carrier.mints = 1
    carrier.refreshes = 0
    carrier.refresh_failures = 0
    carrier._token = "t1"
    carrier._ttl = 900.0
    carrier._issued = time.time()

    # Fresh token: no refresh, and above all no second mint.
    carrier.headers()
    assert carrier.refreshes == 0
    assert calls == []
    assert carrier.mints == 1

    # Past 2/3 of the TTL: refresh, still exactly one mint.
    carrier._issued = time.time() - 900.0 * TokenCarrier.REFRESH_AT - 1
    hdrs = carrier.headers()
    assert carrier.refreshes == 1
    assert calls and calls[0].endswith("/api/v1/auth/refresh")
    assert carrier.mints == 1, "the carrier must never mint a second certificate"
    assert hdrs["Authorization"] == "Bearer t2"
    assert reported == ["d"], "a refresh needs an SCHR newer than the token (R2)"


def test_a_second_identity_manager_issues_a_cert_the_gateway_rejects(tmp_path):
    """The G1 defect itself, pinned so it cannot come back quietly.

    A second hierarchy is a second root. Its device cert does not verify against
    the manager the gateway holds — which is exactly the 401 the live run
    recorded, and the reason "in-process" was necessary but not sufficient.
    (R2: a manager can no longer be built without a CA, so "second manager" now
    means "second hierarchy".)
    """
    from tests.r2_support import Rig

    a, b = Rig(tmp_path / "a"), Rig(tmp_path / "b")
    cert_from_b = b.provision("dev_probe").cert_pem
    assert a.identity.verify_certificate(cert_from_b).is_valid is False
    assert b.identity.verify_certificate(cert_from_b).is_valid is True


@pytest.mark.skipif(
    not (REPO / "models/robustness/reports/dashboard_payloads.json").exists(),
    reason="evidence not generated on this checkout")
def test_dashboard_payload_evidence_is_4x200_with_a_401_control():
    """The retrieved payloads, and the control that makes them mean something.

    4x200 alone could mean auth is off. The unauthenticated control must be
    4x401 in every mode, or the 200s prove nothing.
    """
    ev = json.loads((REPO / "models/robustness/reports/dashboard_payloads.json")
                    .read_text(encoding="utf-8"))
    assert ev["modes"], "no modes recorded"
    for mode, body in ev["modes"].items():
        assert set(body["http_status"].values()) == {200}, f"mode {mode}"
        assert set(v["http"] for v in body["unauthenticated_control"].values()) \
            == {401}, f"mode {mode}: auth is not enforced"
        assert body["auth"]["mints"] == 1, f"mode {mode} minted more than once"


# --------------------------------------------------------------------------- #
# G2 — the pairing evidence, and the gate that makes it admissible
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(
    not (REPO / "models/robustness/reports/margin_window_pairing.json").exists(),
    reason="evidence not generated on this checkout")
def test_margin_pairing_evidence_passed_its_faithfulness_gate():
    """A re-score that does not reproduce the served verdicts answers nothing.

    Pins the gate, the window count, and — the part that matters — that the
    band's reach is reported as arithmetic and not as a quarantine that never
    happened.
    """
    ev = json.loads((REPO / "models/robustness/reports/margin_window_pairing.json")
                    .read_text(encoding="utf-8"))
    gate = ev["faithfulness_gate"]
    assert gate["gate"] == "PASS", gate["per_capture_diffs"]
    assert gate["n_windows"] == 775
    assert gate["classes"] == {"NO_ATTACK": 770, "FAULT": 4, "DPA": 1}
    assert gate["decisions"] == {"allow": 770, "block": 5}
    assert ev["band_reach"]["quarantined_as_deployed"] == 0, (
        "the re-score ran with the band UNSET, as deployed; a non-zero "
        "quarantine count means it was reconfigured")


@pytest.mark.skipif(
    not (REPO / "models/robustness/reports/margin_window_pairing.json").exists(),
    reason="evidence not generated on this checkout")
def test_every_persisted_capture_keeps_per_window_arrays_not_reductions():
    """The harness lesson, enforced: reductions are not evidence.

    The live run kept per-capture ``margin_min`` only, which is why the
    correlation could not be checked at window granularity and became an open
    item. This test fails if a future edit drops the arrays again.
    """
    ev = json.loads((REPO / "models/robustness/reports/margin_window_pairing.json")
                    .read_text(encoding="utf-8"))
    for c in ev["captures"]:
        assert len(c["windows"]) == c["n_windows"]
        for w in c["windows"]:
            assert {"w", "margin", "confidence", "class_name", "is_attack",
                    "decision"} <= set(w)


# --------------------------------------------------------------------------- #
# G3 — the duplicate block index
# --------------------------------------------------------------------------- #
def test_duplicate_run_numbers_are_detected_and_a_real_collision_is_flagged():
    """Synthetic rows, no board. Two shapes, and only one of them is a loss."""
    from models.robustness.live_traffic_run import duplicate_run_numbers

    clean = [{"run": "01", "t_csv_epoch_ms": "100"},
             {"run": "02", "t_csv_epoch_ms": "200"}]
    assert duplicate_run_numbers(clean)["any_collision"] is False
    assert duplicate_run_numbers(clean)["duplicated_run_numbers"] == {}

    # A number re-used by an arm that never produced a CSV: harmless.
    harmless = clean + [{"run": "01", "t_csv_epoch_ms": "-1"}]
    out = duplicate_run_numbers(harmless)
    assert "01" in out["duplicated_run_numbers"]
    assert out["any_collision"] is False

    # Two real readbacks on one number: one capture has been overwritten.
    collision = clean + [{"run": "01", "t_csv_epoch_ms": "300"}]
    out = duplicate_run_numbers(collision)
    assert out["duplicated_run_numbers"]["01"]["collision"] is True
    assert out["any_collision"] is True


def test_producer_refuses_to_start_a_block_on_a_used_index():
    """The producer's half of G3, read from the committed Tcl.

    A test that ran Vivado would need the board; what is checkable offline is
    that the guard exists, reads the log, and advances ``START`` rather than
    writing over ``run<NN>.csv``.
    """
    tcl = (REPO / "vlsi/syn/vivado/v84_ila_livetraffic.tcl").read_text(
        encoding="utf-8", errors="replace")
    assert "set FIRSTFREE" in tcl, "the disjoint-index guard is gone"
    assert "collides with run numbers already in" in tcl
    assert "set START $FIRSTFREE" in tcl, "the guard detects but does not advance"
    # The padding trap, and it is not cosmetic: the run column is zero-padded
    # ("06") while the compared index is a computed integer ("6"), so a string
    # compare misses every collision on runs 1-9 — exactly the range blocks 1
    # and 2 collided on — and `string is integer` rejects "08"/"09" as bad
    # octal. Verified against the guard: with runs 06/08/09/20 logged, the
    # string version found only 20.
    assert "scan $n %d v" in tcl, (
        "run numbers must be normalised to integers before comparison; a "
        "string compare silently misses zero-padded indices")


# --------------------------------------------------------------------------- #
# G4 — no binary queue DB in the tree
# --------------------------------------------------------------------------- #
def test_throwaway_queue_sqlites_are_ignored():
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8")
    assert "models/robustness/reports/live_traffic_queue.sqlite" in ignore
    assert "models/robustness/reports/dashboard_probe_*.sqlite" in ignore

"""Close-out item (3) — queue VOLUME, and its inversion.

Two things are under test, and they are the two ways this item can be got
wrong:

1. **The inversion arithmetic** (`triage_queue_volume.invert`). Volume =
   cadence x rate; the decision-relevant answer is the other direction — the
   highest cadence at which a cohort's queue stays inside an adjudication
   budget. A zero rate must invert to "no bound", never to a huge number that
   reads as permission to poll arbitrarily fast.

2. **The derivation is self-consistent and stays labelled as HARNESS cadence**
   (`vlsi/sca/campaign_cadence.py`). The campaign FSM has no data-dependent
   stalls, so the strobe period is a constant of the committed RTL: every
   encryption must take the same number of cycles, the campaign must produce
   exactly 2048 strobes, and every constant must carry a `file:line`. The
   label matters as much as the number — the board is a UART-throttled
   characterisation harness, not a fielded node.
"""
import importlib.util
import json
import os
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load(relpath, name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(REPO_ROOT, *relpath.split("/")))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def qv():
    return _load("models/robustness/triage_queue_volume.py", "_qv_under_test")


@pytest.fixture(scope="module")
def cadence():
    return _load("vlsi/sca/campaign_cadence.py", "_cadence_under_test")


# --------------------------------------------------------------------------- #
# 1. the inversion
# --------------------------------------------------------------------------- #
def test_invert_is_the_exact_inverse_of_the_volume(qv):
    """W = budget/rate must reproduce the budget when multiplied back."""
    for rate in (0.00667, 0.04645, 0.02, 0.5, 1.0):
        for budget in (20.0, 100.0, 1.0):
            inv = qv.invert(rate, budget)
            assert inv["max_windows_per_day"] * rate == pytest.approx(budget)


def test_invert_rounds_the_cadence_consistently(qv):
    inv = qv.invert(0.02, 20.0)
    assert inv["max_windows_per_day"] == pytest.approx(1000.0)
    assert inv["max_windows_per_s"] == pytest.approx(1000.0 / 86400.0)
    assert inv["seconds_between_windows"] == pytest.approx(86.4)


def test_zero_rate_gives_no_cadence_bound_not_infinity(qv):
    """A 0 rate is a fact about the measurement, not licence to poll fast."""
    inv = qv.invert(0.0, 20.0)
    assert inv["max_windows_per_day"] is None
    assert inv["max_windows_per_s"] is None
    assert "no cadence bound" in inv["note"]


def test_a_higher_rate_never_permits_a_higher_cadence(qv):
    """Monotonicity: more quarantines per window => poll less often."""
    prev = None
    for rate in (0.001, 0.01, 0.05, 0.2):
        w = qv.invert(rate, 20.0)["max_windows_per_day"]
        if prev is not None:
            assert w < prev
        prev = w


def test_real_rate_is_read_from_evidence_and_labelled_a_bound(qv):
    """The REAL row must be parsed from §4.8's committed evidence, not typed."""
    real = qv.load_real_rate()
    assert real is not None, "the §4.8 real-silicon evidence file is missing"
    assert real["fired"] == 0
    assert real["n_windows"] > 0
    assert real["observed_rate"] == 0.0
    # a 0 observation cannot be costed; the CI upper bound is what is carried
    assert 0.0 < real["ci95_upper"] < 1.0
    assert real["source"].endswith("triage_band_adjudicate.json")


# --------------------------------------------------------------------------- #
# 2. the derivation
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def derived(cadence):
    return cadence.run()


def test_campaign_emits_exactly_2048_strobes(derived):
    """1024 per phase x 2 phases — the same count the ILA capture is judged by."""
    assert derived["campaign"]["total_strobes"] == 2048
    assert derived["campaign"]["strobes_match"] is True


def test_strobe_period_is_a_constant_not_a_distribution(derived):
    """No data-dependent stalls => one inter-strobe gap dominates completely.

    Exactly three of the 2047 gaps differ, and all three are boundary effects,
    not variability: campaign start (the transmitter is idle, so no trailing
    byte to wait out) and the two sides of the phase-0 -> phase-1 warm-up.
    """
    hist = derived["steady_state"]["inter_strobe_gap_histogram"]
    steady = str(derived["steady_state"]["cycles_per_encryption"])
    assert hist[steady] == 2044, hist
    assert sum(v for k, v in hist.items() if k != steady) == 3


def test_the_phase_warmup_costs_the_campaign_nothing(derived):
    """The 256-cycle S_WARMUP runs concurrently with the UART draining the
    previous frame's trailing byte, so the boundary pair sums to exactly two
    steady periods. The warm-up is free."""
    off = derived["steady_state"]["off_period_gaps"]
    assert off["count"] == 3
    assert off["warmup_is_free"] is True


def test_per_state_cycles_sum_to_the_period(derived):
    ss = derived["steady_state"]
    assert sum(ss["per_state_cycles"].values()) == ss["cycles_per_encryption"]


def test_every_constant_is_sourced(derived):
    """G1: a constant that cannot be pointed at is not admissible evidence."""
    for name, c in derived["constants"].items():
        assert c.get("source"), f"{name} has no file:line"
        assert c.get("note"), f"{name} has no note"


def test_the_period_is_dominated_by_uart_wait(derived):
    """§3's framing trap, asserted: this is a harness, not a fielded node."""
    assert derived["uart_accounting"]["uart_wait_fraction"] > 0.95


def test_the_number_is_labelled_harness_never_fielded(derived):
    assert "HARNESS CADENCE" in derived["what"]
    assert "NOT the fielded cadence" in derived["not_what"]


def test_uart_drops_every_second_frame_byte(derived):
    """The FSM re-asserts tx_valid while `ready` is still high, so 3 of the 7
    frame bytes never reach the wire and the period is 4 byte-times, not 7.

    This is the reason the derivation disagrees with the plan's §3 estimate.
    The ILA strobe path is unaffected (one strobe per encryption regardless),
    and the UART line is dead on this host — so it is recorded, not fixed.
    """
    ua = derived["uart_accounting"]
    assert ua["uart_byte_times_per_encryption"] == pytest.approx(4.0)
    assert ua["cycles_per_uart_byte_slot"] == ua["cycles_per_uart_byte_busy"] + 2
    assert ua["bytes_accepted_by_uart"] == 4 * 2048
    assert ua["bytes_dropped_valid_while_busy"] == 3 * 2048


def test_written_report_matches_a_fresh_run(derived):
    """The committed JSON must not drift from the source it claims to derive."""
    path = os.path.join(REPO_ROOT, "vlsi", "reports", "campaign_cadence.json")
    assert os.path.exists(path), "campaign_cadence.json is committed evidence"
    with open(path, encoding="utf-8") as fh:
        onfile = json.load(fh)
    assert (onfile["steady_state"]["cycles_per_encryption"]
            == derived["steady_state"]["cycles_per_encryption"])
    assert (onfile["campaign"]["total_strobes"]
            == derived["campaign"]["total_strobes"])


def test_board_leg_validation_json_does_not_drift():
    """The L2 evidence JSON must still follow from the committed captures.

    `validate_timed_runs.py` writes a tracked file, so a stale or hand-edited
    result would otherwise go unnoticed. `--check` recomputes from the CSVs in
    `vlsi/reports/timed_runs/` and refuses to write, so this is read-only over
    the evidence.
    """
    import subprocess

    script = os.path.join(REPO_ROOT, "vlsi", "sca", "validate_timed_runs.py")
    assert os.path.exists(script)
    proc = subprocess.run([sys.executable, script, "--check"],
                          cwd=REPO_ROOT, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr

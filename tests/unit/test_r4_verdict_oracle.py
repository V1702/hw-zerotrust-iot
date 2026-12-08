"""C-14 (#35): cumulative verdict budget reference, adaptive-evader simulation, mutation controls.

Tier of everything here: SW-SYNTHETIC. The detector is r3_ref.DetectorRef (bit-exact to
detector_r3.sv); the budget is the reference the future RTL is compared against.
"""
import json
import math

import numpy as np
import pytest
from scipy.special import gammaln, logsumexp
from scipy.stats import norm, poisson

from vlsi.r4.host import verdict_oracle as V


# --------------------------------------------------------------------------- Task 1: budget
def _hits(c: V.BudgetCounter, n: int) -> list[bool]:
    return [c.judgement(op_det=True, r1=False, hold=False) for _ in range(n)]


def test_k_hits_pass_and_the_next_trips():
    c = V.BudgetCounter(V.BudgetRules(k=3))
    assert _hits(c, 4) == [False, False, False, True]
    assert c.tripped and c.count == 4


def test_k_zero_trips_on_the_first_hit():
    assert _hits(V.BudgetCounter(V.BudgetRules(k=0)), 1) == [True]


def test_a_miss_counts_nothing():
    c = V.BudgetCounter(V.BudgetRules(k=0))
    assert not c.judgement(op_det=False, r1=False, hold=False) and c.count == 0


def test_hold_is_not_counted_and_the_mutant_counts_it():
    spec = V.BudgetCounter(V.BudgetRules(k=0))
    assert not spec.judgement(op_det=False, r1=False, hold=True) and spec.count == 0
    mut = V.BudgetCounter(V.BudgetRules(k=0, **V.MUTANTS["VO-2_holds_counted"]))
    assert mut.judgement(op_det=False, r1=False, hold=True)


def test_op_det_and_r1_in_one_judgement_count_once():
    c = V.BudgetCounter(V.BudgetRules(k=5))
    c.judgement(op_det=True, r1=True, hold=False)
    assert c.count == 1


def test_r1_alone_counts_in_either_mode():
    c = V.BudgetCounter(V.BudgetRules(k=5))
    c.judgement(op_det=False, r1=True, hold=False)
    assert c.count == 1


def test_op_det_mutant_ignores_per_op_hits_only():
    c = V.BudgetCounter(V.BudgetRules(k=5, **V.MUTANTS["VO-1_op_det_not_counted"]))
    c.judgement(op_det=True, r1=False, hold=False)
    assert c.count == 0
    c.judgement(op_det=False, r1=True, hold=False)
    assert c.count == 1


@pytest.mark.parametrize("kind", ["trusted", "calib", "mode"])
def test_only_por_and_clear_reset(kind):
    c = V.BudgetCounter(V.BudgetRules(k=9))
    _hits(c, 3)
    c.event(kind)
    assert c.count == 3
    c.event("clear")
    assert c.count == 0 and not c.tripped
    _hits(c, 2)
    c.event("por")
    assert c.count == 0


def test_several_non_reset_events_in_one_op_keep_the_count():
    c = V.BudgetCounter(V.BudgetRules(k=9))
    _hits(c, 2)
    for kind in ("calib", "trusted", "mode", "calib"):
        c.event(kind)
    assert c.count == 2


@pytest.mark.parametrize("mutant,kind", [("VO-5_reset_on_trusted", "trusted"),
                                         ("VO-5_reset_on_calib", "calib"),
                                         ("VO-5_reset_on_mode_switch", "mode")])
def test_each_reset_mutant_resets_on_its_event_only(mutant, kind):
    c = V.BudgetCounter(V.BudgetRules(k=9, **V.MUTANTS[mutant]))
    _hits(c, 3)
    for other in {"trusted", "calib", "mode"} - {kind}:
        c.event(other)
    assert c.count == 3
    c.event(kind)
    assert c.count == 0


def test_unknown_event_is_refused():
    with pytest.raises(ValueError):
        V.BudgetCounter(V.BudgetRules(k=1)).event("verdict")


def test_spec_width_saturates_and_the_wrap_mutant_wraps():
    spec = V.BudgetCounter(V.BudgetRules(k=63))
    assert spec.width == 7
    assert _hits(spec, 64)[-1] is True
    for _ in range(500):
        spec.judgement(op_det=True, r1=False, hold=False)
    assert spec.count == 127 and spec.tripped            # saturates, never wraps
    mut = V.BudgetCounter(V.BudgetRules(k=63, **V.MUTANTS["VO-6_narrow_wrapping_counter"]))
    assert mut.width == 6
    assert not any(_hits(mut, 200)) and not mut.tripped  # 63 -> 0: never trips


def test_spec_width_at_power_of_two_boundaries():
    for k in (0, 1, 2, 3, 7, 255):
        c = V.BudgetCounter(V.BudgetRules(k=k))
        assert (1 << c.width) - 1 >= k + 1
        assert _hits(c, k + 1)[-1] is True


def test_off_by_one_mutant_allows_k_plus_1():
    c = V.BudgetCounter(V.BudgetRules(k=3, **V.MUTANTS["VO-3_off_by_one_trip"]))
    assert _hits(c, 5) == [False, False, False, False, True]


def test_no_alarm_mutant_counts_but_never_trips():
    c = V.BudgetCounter(V.BudgetRules(k=1, **V.MUTANTS["VO-4_trip_without_alarm"]))
    assert not any(_hits(c, 10)) and not c.tripped and c.count == c.top == 3   # counts, saturates, silent


def test_trip_is_reported_once():
    c = V.BudgetCounter(V.BudgetRules(k=1))
    assert _hits(c, 4) == [False, True, False, False]


def test_leaky_drain_comparator():
    c = V.BudgetCounter(V.BudgetRules(k=2, drain_every=10))
    _hits(c, 2)
    for _ in range(20):
        c.tick()
    assert c.count == 0
    c.tick()
    assert c.count == 0                                    # never below zero


def test_cumulative_spec_never_drains():
    c = V.BudgetCounter(V.BudgetRules(k=2))
    _hits(c, 2)
    for _ in range(10_000):
        c.tick()
    assert c.count == 2


def test_rules_reject_a_negative_budget():
    with pytest.raises(ValueError):
        V.BudgetRules(k=-1)


# --------------------------------------------------------------------------- Task 2: device, attackers
def _quiet(rules=None, start="TRUSTED", con_loaded=True):
    """A noiseless device: every B0 is exactly the centre plus the injected offset."""
    return V.Device(V.calib_6698(), rules, seed=0, sd_off=0.0, sd_on_scale=0.0, start=start, con_loaded=con_loaded)


def test_calibration_is_the_registered_6698a72d_fit():
    c = V.calib_6698()
    assert (c.median, c.mad, c.k1, c.w, c.n, c.q, c.se2_q, c.sr2_q, c.con_q) == \
        (4622, 1, 12, 16, 4, 3, 325, 584, 1182246)


def test_four_hits_in_a_window_alarm_and_three_only_degrade():
    d = _quiet()
    outs = [d.op(40 if i % 4 == 0 else 0) for i in range(16)]           # 4 hits in 16: both rungs
    assert outs[-4]["alarm"] and d.state == "ALARM" and d.cause == "both"
    d = _quiet()
    outs = [d.op(40 if i % 6 == 0 else 0) for i in range(48)]           # <= 3 in any 16: margin x 3
    assert d.state == "DEGRADED" and sum(o["margin_rise"] for o in outs) == 1
    assert all(o["obs_hit"] for o in outs if o["margin_rise"])          # a margin_cnt rise is a public bit
    assert not any(o["obs_hit"] for o in outs if not o["margin_rise"])  # CM-off rung-1 alone is not
    assert not any(o["alarm"] for o in outs) and all(o["released"] for o in outs)   # CM-off: r1 hides nothing


def test_degraded_per_op_hit_is_visible_as_a_missing_ciphertext():
    d = _quiet(start="DEGRADED")
    o = d.op(0)
    assert o["cm"] and o["released"] and not o["obs_hit"]
    o = d.op(60)
    assert o["suppressed"] and o["obs_hit"] and not o["alarm"] and d.ct_suppressed == 1


def test_saturated_deviation_counts_as_a_hit_not_a_hold():
    d = _quiet(V.BudgetRules(k=0), start="DEGRADED")
    o = d.op(5000)                                                       # |d| > 4096 counts: saturated
    assert o["alarm"] and d.budget.count == 1 and d.state == "ALARM" and d.cause == "budget"
    held = _quiet(V.BudgetRules(k=0), start="DEGRADED", con_loaded=False)
    held.op(5000)                                                        # the same op as a hold: not counted
    assert held.budget.count == 0 and held.state == "DEGRADED"


def test_without_c_on_every_cm_op_is_a_hold_and_nothing_leaves():
    d = _quiet(V.BudgetRules(k=0), start="DEGRADED", con_loaded=False)
    outs = [d.op(60) for _ in range(30)]
    assert not any(o["released"] or o["obs_hit"] for o in outs) and d.budget.count == 0 and d.state == "DEGRADED"


def test_zeroized_device_runs_and_releases_nothing_after_alarm():
    d = _quiet(V.BudgetRules(k=0), start="DEGRADED")
    d.op(60)
    assert d.state == "ALARM"
    o = d.op(0)
    assert not o["ran"] and not o["released"] and not o["obs_hit"]


def test_the_tripping_op_is_suppressed():
    d = _quiet(V.BudgetRules(k=1))
    assert d.op(40)["released"]                                          # CM-off hit 1: released, counted
    o = d.op(40)
    assert o["alarm"] and not o["released"] and o["suppressed"]


def test_clear_outside_alarm_is_refused_and_keeps_the_count():
    d = _quiet(V.BudgetRules(k=9), start="DEGRADED")
    d.op(60)
    assert d.clear() is False and d.budget.count == 1


def test_clear_after_a_budget_alarm_restores_the_budget_in_degraded():
    d = _quiet(V.BudgetRules(k=0), start="DEGRADED")
    d.op(60)
    assert d.clear() is True and d.state == "DEGRADED" and d.budget.count == 0 and d.clears == 1


def test_trusted_verdict_returns_to_cm_off_and_is_refused_in_alarm():
    d = _quiet(V.BudgetRules(k=5), start="DEGRADED")
    d.op(60)
    assert d.verdict_trusted() and d.state == "TRUSTED" and d.budget.count == 1
    d2 = _quiet(V.BudgetRules(k=0), start="DEGRADED")
    d2.op(60)
    assert not d2.verdict_trusted() and d2.state == "ALARM"


def test_public_count_is_reported_only_by_the_mutant():
    spec = _quiet(V.BudgetRules(k=9))
    mut = _quiet(V.BudgetRules(k=9, **V.MUTANTS["VO-7_count_on_public_bus"]))
    a, b = spec.op(40), mut.op(40)                                       # a CM-off rung-1 hit: not public
    assert a["budget_public"] is None and not a["obs_hit"]
    assert b["budget_public"] == 1 and b["obs_hit"]


def test_baseline_staircase_evader_is_unbounded_and_never_alarms():
    r = V.run(V.Device(V.calib_6698(), None, seed=1, start="DEGRADED"), "staircase", "none", 30_000)
    assert r["alarm_op"] is None and r["observed_hits"] > 1000


def test_budget_bounds_the_staircase_evader_to_k():
    r = V.run(V.Device(V.calib_6698(), V.BudgetRules(k=64), seed=1, start="DEGRADED"), "staircase", "none", 30_000)
    assert r["cause"] == "budget" and r["observed_hits"] <= 64


def test_sign_cancelling_pairs_hit_per_op_with_a_quiet_block_sum():
    r = V.run(V.Device(V.calib_6698(), None, seed=2, start="DEGRADED"), "sign_cancel", "none", 30_000)
    assert r["alarm_op"] is None and r["observed_hits"] > 2000


def test_paced_evader_reaches_degraded_without_alarm_then_harvests():
    r = V.run(V.Device(V.calib_6698(), None, seed=3), "evader", "none", 30_000)
    assert r["alarm_op"] is None and r["entered_degraded_op"] is not None and r["observed_hits"] > 1000


def test_budget_aware_evader_gets_at_most_k_and_stops_injecting():
    r = V.run(V.Device(V.calib_6698(), V.BudgetRules(k=64), seed=1, start="DEGRADED"), "budget_aware", "none", 30_000,
              k_known=64)
    assert r["observed_hits"] <= 64


def test_run_is_reproducible_for_a_seed():
    a = V.run(V.Device(V.calib_6698(), V.BudgetRules(k=64), seed=7), "evader", "retrust", 20_000)
    b = V.run(V.Device(V.calib_6698(), V.BudgetRules(k=64), seed=7), "evader", "retrust", 20_000)
    assert a == b


def test_run_refuses_an_unknown_attacker_or_host():
    with pytest.raises(ValueError):
        V.run(_quiet(), "nope", "none", 10)
    with pytest.raises(ValueError):
        V.run(_quiet(), "benign", "nope", 10)


# --------------------------------------------------------------------------- Task 3: mutation matrix
def test_every_mutant_has_a_scenario_and_no_extra_scenarios():
    assert set(V.SCENARIO_FOR) == set(V.MUTANTS)
    assert all(s in V.SCENARIOS for s in V.SCENARIO_FOR.values())


@pytest.mark.parametrize("mutant", sorted(V.MUTANTS))
def test_mutant_is_distinguished_in_its_scenario_and_the_spec_holds(mutant):
    row = V.mutation_row(mutant, k=63, seeds=(11,), horizon=12_000)
    assert row["distinguished"] is True, row
    assert row["spec_holds"] is True, row


@pytest.mark.parametrize("mutant", ["VO-1_op_det_not_counted", "VO-2_holds_counted", "VO-7_count_on_public_bus"])
def test_a_row_is_not_distinguished_when_the_mutant_is_the_spec(mutant):
    """The control can fail: scoring the spec against itself is never 'distinguished', for each of the three
    criteria (default, VO-2 benign ALARM, VO-7 more observed than the spec)."""
    row = V.mutation_row(mutant, k=63, seeds=(11,), horizon=12_000, mutant_rules={})
    assert row["distinguished"] is False and row["spec_holds"] is True


def test_baseline_rtl_loses_every_leakage_scenario():
    for name in ("staircase", "sign_cancel", "retrust", "recal"):
        r = V.scenario_run(name, None, seed=11, horizon=12_000)
        assert r["alarm_op"] is None and r["observed_hits"] > 63, (name, r)


def test_autoclear_gives_k_per_authorised_clear():
    r = V.scenario_run("autoclear", V.BudgetRules(k=63), seed=11, horizon=12_000)
    assert r["clears"] == 3 and r["alarms"] == 4 and r["observed_hits"] <= 63 * 4


def test_leaky_bucket_bounds_the_rate_not_the_total():
    r = V.scenario_run("staircase", V.BudgetRules(k=63, drain_every=10), seed=11, horizon=12_000)
    assert r["alarm_op"] is None and r["observed_hits"] > 63


# --------------------------------------------------------------------------- Task 4: benign analytics, bound
def test_transcript_bits_small_cases():
    assert V.transcript_bits(0, 1e10) == 0.0
    assert V.transcript_bits(1, 3) == pytest.approx(2.0)                 # C(3,0)+C(3,1) = 4
    assert V.transcript_bits(2, 4) == pytest.approx(math.log2(11))       # 1+4+6
    assert V.transcript_bits(5, 5) == pytest.approx(5.0)                 # every transcript
    assert V.transcript_bits(9, 5) == pytest.approx(5.0)                 # k >= n


def test_transcript_bits_truncated_sum_equals_the_full_sum():
    for k, n in ((2500, 1e6), (9000, 1e9), (2000, 6000)):
        j = np.arange(0, k + 1, dtype=float)
        full = logsumexp(gammaln(n + 1) - gammaln(j + 1) - gammaln(n - j + 1)) / math.log(2)
        assert V.transcript_bits(k, n) == pytest.approx(full, rel=1e-12)


def test_transcript_bits_large_n_matches_the_k_log_n_over_k_scale():
    b = V.transcript_bits(64, 1.756e10)
    assert 64 * math.log2(1.756e10 / 64) < b < 64 * (math.log2(1.756e10 / 64) + 1.45)


def test_weighted_transcript_bits_count_each_symbol_of_a_counted_position():
    assert V.transcript_bits(1, 3, a=3) == pytest.approx(math.log2(1 + 3 * 3))
    assert V.transcript_bits(2, 2, a=3) == pytest.approx(4.0)            # (1 + 3)^2 = 16 transcripts
    assert V.transcript_bits(9, 5, a=3) == pytest.approx(10.0)           # k >= n: (1 + a)^n
    assert V.transcript_bits(0, 1e10, a=3) == 0.0
    n, k = 5000.0, 400                                                   # truncation still exact with a weight
    j = np.arange(0, k + 1, dtype=float)
    full = logsumexp(gammaln(n + 1) - gammaln(j + 1) - gammaln(n - j + 1) + j * math.log(3)) / math.log(2)
    assert V.transcript_bits(k, n, a=3) == pytest.approx(full, rel=1e-12)


def test_budget_bits_counts_the_tripping_hit_and_three_outcomes_per_counted_judgement():
    """A counted judgement is op_det only, ev_r1 only, or both: three public outcomes (reviewer finding 1)."""
    assert V.COUNTED_OUTCOMES == 3
    assert V.budget_bits(0, 3) == pytest.approx(math.log2(1 + 3 * 3))    # one counted position (the trip)
    assert V.budget_bits(63, 1e9) == pytest.approx(V.transcript_bits(64, 1e9, a=3))
    assert V.budget_bits(63, 1e9) > V.transcript_bits(64, 1e9) + 64 * math.log2(3) - 1


def test_benign_note_cites_the_corrected_check_c_reading():
    note = V.benign_table()["note"] + " ".join(V.LIMITS)
    assert "8.6" not in note and "11.6" not in note                      # tail-selected, superseded 2026-10-31
    assert "+4.4" in note and "+2.37" in note


def test_result_records_the_toolchain_versions(small_result):
    import scipy
    t = small_result["toolchain"]
    assert t["numpy"] == np.__version__ and t["scipy"] == scipy.__version__ and t["python"].count(".") == 2


def test_dirty_watches_the_analysis_code_and_its_inputs(monkeypatch):
    seen = []
    monkeypatch.setattr(V, "_git", lambda *a: seen.extend(a) or " M vlsi/r4/host/verdict_oracle.py\n")
    assert V._dirty() == [" M vlsi/r4/host/verdict_oracle.py"]
    assert {"vlsi/r4/", "vlsi/r3/host/r3_ref.py", "vlsi/r3/host/cm_model.py", "config/r3_detector_rule.json",
            V.CAL_PATH} <= set(seen)


def test_k_needed_zero_rate_is_zero():
    assert V.k_needed(0.0, 0.05) == 0


def test_k_needed_is_the_smallest_k_meeting_the_tail():
    for lam in (0.3, 7.0, 350.0, 1.8e5):
        k = V.k_needed(lam, 0.05)
        assert poisson.sf(k, lam) <= 0.05 and (k == 0 or poisson.sf(k - 1, lam) > 0.05)


def test_k_needed_refuses_a_bad_alpha():
    with pytest.raises(ValueError):
        V.k_needed(1.0, 0.0)


def test_p_cm_off_is_the_integer_two_sided_tail():
    assert V.p_cm_off(2.0, 12) == pytest.approx(2 * norm.sf(12.5 / 2.0))
    assert V.p_cm_off(0.0, 12) == 0.0


def test_p_cm_per_op_uses_the_detector_z():
    z = 12 / math.sqrt((584 + 2 * 325) / 256)
    assert V.p_cm_per_op(V.calib_6698()) == pytest.approx(2 * norm.sf(z))
    assert V.p_cm_per_op(V.calib_6698(), scale=2.0) == pytest.approx(2 * norm.sf(z / 2))


@pytest.mark.parametrize("mode", sorted(V.CROSS_SCALE))
def test_benign_device_rate_matches_the_analytic_rate(mode):
    r = V.benign_crosscheck(mode, V.CROSS_SCALE[mode], n_ops=150_000, seed=5)
    assert r["expected"] > 30 and abs(r["z"]) < 4, r


def test_benign_table_reports_the_tension():
    t = V.benign_table()
    rows = {(r["p_source"], r["epoch_days"]): r for r in t["k_needed"]}
    worst = rows[("cm_off_worst_boot_cp95_upper", 30)]
    assert worst["k_needed"] > 1000 and worst["transcript_bits_at_k"] > 256
    assert all(r["k_needed"] >= 0 for r in t["k_needed"])
    assert t["ops_per_24h"] == 1.756e10


# --------------------------------------------------------------------------- Task 5: result file
SMALL = {"seeds": (21,), "horizon": 2_500, "cross_ops": 20_000}


def _strip(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in ("batch_nonce", "created_utc", "git_sha")}


@pytest.fixture(scope="module")
def small_result():
    return V.build_result(**SMALL)


def test_build_result_is_reproducible(small_result):
    assert _strip(V.build_result(**SMALL)) == _strip(small_result)


def test_build_result_is_complete(small_result):
    a = small_result
    assert a["tier"].startswith("SW-SYNTHETIC") and a["label"].startswith("EXPLORATORY")
    assert {r["mutant"] for r in a["mutation_controls"]} == set(V.MUTANTS)
    assert all(r["distinguished"] and r["spec_holds"] for r in a["mutation_controls"])
    assert set(a["evader"]) == set(V.SCENARIOS)
    assert a["calibration"]["sha256"] and a["calibration"]["path"] == V.CAL_PATH


def test_k_sweep_hits_at_most_k_for_the_staircase(small_result):
    for row in small_result["k_sweep"]:
        assert row["max_observed_hits"] <= row["k"]
        if 12 * (row["k"] + 1) < SMALL["horizon"]:                     # long enough to spend the budget
            assert row["all_alarmed_by_budget"]


def test_main_dry_writes_a_stamped_file(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "SIZES", {"seeds": (21,), "horizon": 300, "cross_ops": 1_000})
    assert V.main(["--dry", str(tmp_path)]) == 0
    (f,) = tmp_path.glob("*_verdict_oracle.json")
    d = json.loads(f.read_text())
    assert d["git_sha"] == V._git("rev-parse", "HEAD") and len(d["batch_nonce"]) == 32
    assert f.name.startswith(d["git_sha"][:7])


def test_main_refuses_an_uncommitted_tree_unless_dry(monkeypatch):
    monkeypatch.setattr(V, "SIZES", SMALL)
    monkeypatch.setattr(V, "_dirty", lambda: ["vlsi/r4/host/verdict_oracle.py"])
    with pytest.raises(SystemExit, match="uncommitted"):
        V.main([])

"""L-07 judges hardened before registration: the harness is not trusted. Each refusal is paired with an accepts-good case.

Real inputs are used where they exist: the L-06 batch-4 ring exports (tests/fixtures/r3_l06, copied from the build of b685634),
the committed lock constraint file, and the committed Phase A result."""
import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from vlsi.r3.host import prereg_oc_r3 as P
from vlsi.r3.host import prereg_oc_reverify as RUN
from vlsi.r3.host import reverify_l07 as R

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "tests" / "fixtures" / "r3_l06"
CFG = R.load_config()


def _resid(n=900, sd=0.3, seed=5):
    return np.random.default_rng(seed).normal(0, sd, n)


def _trace(k=0.0, seed=1):
    return R.schedule_cycles(CFG["ref_cancellation"], k, _resid(), np.random.default_rng(seed))


def _ref(s):
    return R.judge_ref_cancellation(s, CFG, np.random.default_rng(2), 100)


# ------------------------------------------------------------------ ref cancellation: the judge computes the settle mask itself
def test_settle_mask_is_the_registered_skip_whatever_the_temperature_does():
    skip = CFG["ref_cancellation"]["skip_min"]
    m = np.delete(np.arange(480.0), 100)
    assert np.array_equal(R.settle_keep(m, skip), m % P.PLATEAU_MIN >= skip)
    assert P.PLATEAU_MIN - skip >= R.MIN_KEPT_PER_PLATEAU and skip >= 2 * P.TAU_TH_MIN                        # longer (15) left too few minutes to be runnable


@pytest.mark.parametrize("seed", range(5))
def test_temperature_noise_does_not_stop_an_honest_run(seed):
    s = _trace(0.0, seed)
    s["T"] = np.round(s["T"] + np.random.default_rng(seed + 100).normal(0, 0.2, len(s["m"])), 1)
    assert _ref(s)["verdict"] == "PASS"


def test_a_stuck_readout_is_not_perfect_cancellation(monkeypatch):
    s = _trace()
    s["y"] = np.full(len(s["m"]), 7.0)
    assert _ref(s)["verdict"] == "FAIL"
    ops = np.full(32768, 100.0)
    ci = lambda a: (100.0, 100.0)
    assert R.judge_calibration(ops, 100.0, CFG["calibration"], ci_fn=ci)["verdict"] == "FAIL"
    monkeypatch.setattr(R, "_stuck", lambda x: False)                           # guard off: both pass
    assert _ref(s)["verdict"] == "PASS"
    assert R.judge_calibration(ops, 100.0, CFG["calibration"], ci_fn=ci)["verdict"] == "PASS"


def test_base_plateaus_that_wander_are_inconclusive(monkeypatch):
    s = _trace()
    pl = (s["m"] // P.PLATEAU_MIN).astype(int)
    shift = np.zeros(len(pl))
    for i, p in enumerate(p for p in range(16) if P.SCHEDULE[p % 8] == 0):
        shift[pl == p] = 8.0 if i % 2 == 0 else -8.0
    s["T"] = s["T"] + shift
    assert _ref(s)["verdict"] == "INCONCLUSIVE"
    monkeypatch.setattr(R, "_levels_follow", lambda mean, lvl: True)
    assert _ref(s)["verdict"] != "INCONCLUSIVE"


def test_a_hand_picked_keep_mask_changes_nothing():
    s = _trace(0.2)
    pick = np.zeros(len(s["m"]), bool)
    pick[::3] = True
    a, b = _ref(s), _ref(dict(s, keep=pick, plateau=np.zeros(len(s["m"]))))
    assert a == b and a["verdict"] == "FAIL"


def test_minute_slots_with_sub_minute_jitter_are_accepted():
    s = _trace()
    s["t_min"] = s["m"] + 0.5 + np.random.default_rng(3).uniform(-0.4, 0.4, len(s["m"]))
    assert _ref(s)["verdict"] == "PASS"


@pytest.mark.parametrize("break_it", [
    lambda s: s.update(m=s["m"] + 45),                                             # time origin includes a warm-up
    lambda s: s.update(m=np.where(np.arange(len(s["m"])) == 7, 6, s["m"])),        # two readings in one slot
    lambda s: s.update(m=s["m"] + 0.25),                                           # a timestamp, not a slot index
    lambda s: s.update(t_min=s["m"] + 0.5 + np.arange(len(s["m"])) / 60),          # scheduler drifting out of its slots
    lambda s: s.pop("t_min"),
])
def test_bad_timing_is_inconclusive(break_it):
    s = _trace()
    assert _ref(s)["verdict"] == "PASS"
    break_it(s)
    assert _ref(s)["verdict"] == "INCONCLUSIVE"


def test_a_few_missed_slots_are_tolerated_and_many_are_not():
    s = _trace()
    n = CFG["ref_cancellation"]["max_missing_slots"]
    drop = lambda k: {key: np.delete(v, np.arange(100, 100 + 40 * k, 40)) for key, v in s.items()}
    assert _ref(drop(n))["verdict"] == "PASS"
    assert _ref(drop(n + 1))["verdict"] == "INCONCLUSIVE"


# ------------------------------------------------------------------ record types and identity
def _boots(**over):
    return [{"boot": i, "bitstream_sha256": CFG["bitstream_sha256"], "key_is_zero": 0, "ack_mac_ok": True, **over} for i in range(20)]


def test_puf_accepts_numpy_scalars_and_refuses_type_slips():
    assert R.judge_puf(_boots(), 20)["verdict"] == "PASS"
    assert R.judge_puf(_boots(key_is_zero=np.int64(0), ack_mac_ok=np.True_), 20)["verdict"] == "PASS"
    for over in ({"key_is_zero": False}, {"key_is_zero": np.False_}, {"ack_mac_ok": 1}):
        assert R.judge_puf(_boots(**over), 20)["verdict"] == "FAIL", over


def test_one_boot_copied_twenty_times_fails():
    assert R.judge_puf([_boots()[0]] * 20, 20)["verdict"] == "FAIL"
    assert R.judge_recal([RUN._progs()[0]] * 24, 24)["verdict"] == "FAIL"
    assert R.judge_nonce([{k: v for k, v in p.items() if k != "programming"} for p in RUN._progs()], 24)["verdict"] == "FAIL"


@pytest.mark.parametrize("judge", [
    lambda recs: R.judge_puf(recs, 20),
    lambda recs: R.judge_recal(recs, 24),
    lambda recs: R.judge_nonce(recs, 24),
    R.judge_fail_closed,
])
@pytest.mark.parametrize("sha", ["a" * 64, None, CFG["enrol_bitstream_sha256"]])
def test_records_of_another_bitstream_are_refused(judge, sha):
    with pytest.raises(R.ReverifyConfigError):
        judge([{"bitstream_sha256": sha}])


def test_bitstream_sha_case_does_not_matter():
    R.require_bitstream(CFG, CFG["bitstream_sha256"].upper())


def test_frozen_temperature_sensors_fail():
    good = R.simulate_xadc_pairs(0.0, 200, 0.15, np.random.default_rng(1))
    assert R.judge_xadc(good, CFG)["verdict"] == "PASS"
    assert R.judge_xadc([(40.0, 40.0, i) for i in range(200)], CFG)["verdict"] == "FAIL"
    assert R.judge_xadc([(a, 40.0, i) for a, _, i in good], {**CFG, "xadc_vs_sysmon": {**CFG["xadc_vs_sysmon"], "xadc_tol_c": 99}})["verdict"] == "FAIL"
    np_counter = [(a, b, np.int64(i)) for a, b, i in good]
    assert R.judge_xadc(np_counter, CFG)["verdict"] == "PASS"


# ------------------------------------------------------------------ ring lock on the real build
def _export(v):
    return R.rings_from_export((FIX / f"r3_{v}_ring_loops.txt").read_text(encoding="utf-8"), R.fixed_nets(_tcl()))


def _tcl():
    return (REPO / "vlsi" / "r3" / "constraints" / "r3_ro_loop.tcl").read_text(encoding="utf-8")


def test_fixtures_are_the_registered_l06_exports():
    res = next((REPO / "results" / "r3").glob("b685634_*.json")).read_text(encoding="utf-8")
    for v in ("prod", "enrol"):
        data = (FIX / f"r3_{v}_ring_loops.txt").read_bytes().replace(b"\r\n", b"\n")
        assert {hashlib.sha256(data).hexdigest(), hashlib.sha256(data.replace(b"\n", b"\r\n")).hexdigest()} & set(res.split('"'))


@pytest.mark.parametrize("v", ["prod", "enrol"])
def test_real_exports_match_the_committed_lock(v):
    out = R.judge_ring_lock(R.rings_from_lock_tcl(_tcl()), _export(v))
    assert out["verdict"] == "PASS", out


@pytest.mark.parametrize("old,new", [("SLICE_X4Y8", "SLICE_X6Y8"), ("u_core/u_sens/u_ro_i_1@A5", "u_core/u_sens/u_ro_i_1@A1"), ("INT_L_X4Y8/IMUX_L35", "INT_L_X4Y8/IMUX_L36")])
def test_a_moved_real_ring_fails(old, new):
    text = (FIX / "r3_prod_ring_loops.txt").read_text(encoding="utf-8")
    ref_rows = [ln for ln in text.splitlines() if ln.startswith("16|") and old in ln]
    assert ref_rows
    moved = R.rings_from_export(text.replace(ref_rows[0], ref_rows[0].replace(old, new)), R.fixed_nets(_tcl()))
    assert R.judge_ring_lock(R.rings_from_lock_tcl(_tcl()), moved)["verdict"] == "FAIL"


def test_ring_lock_defaults_to_the_registered_counts_and_keys():
    junk = {str(r): {"luts": ["x"], "pins": ["y"], "routes": []} for r in [*range(16), "u_ref"]}
    assert R.judge_ring_lock(junk, copy.deepcopy(junk))["verdict"] == "FAIL"


# ------------------------------------------------------------------ phase A
def _phase_a_result():
    return json.loads(next((REPO / "results" / "r3").glob("*_regime_char.json")).read_text(encoding="utf-8"))["result"]


def test_phase_a_record_from_the_committed_analysis():
    out = R.judge_phase_a(R.phase_a_record(_phase_a_result()))
    assert out == {"verdict": "PASS", "outcome": "NOT_REPRODUCED"}
    res = _phase_a_result()
    res["readout_control"]["outcome_with_Dp_as_D"] = "COMMON"                    # perturbed readout that flips the outcome
    assert R.judge_phase_a(R.phase_a_record(res))["outcome"] == "INCONCLUSIVE"


@pytest.mark.parametrize("over", [{"DD_ci": [0.1]}, {"DD_ci": None}, {"bad_frac_max": None}])
def test_phase_a_malformed_record_is_void_not_a_crash(over):
    assert R.judge_phase_a(RUN._phase_a(D_on=4.0, **over))["outcome"] == "VOID"


def test_phase_a_record_with_no_cells_is_void_not_a_crash():
    res = _phase_a_result()
    res["cells"] = {}
    assert R.judge_phase_a(R.phase_a_record(res))["outcome"] == "VOID"


def test_guard_off_type_checks(monkeypatch):
    slip = _boots(key_is_zero=False, ack_mac_ok=1)
    assert R.judge_puf(slip, 20)["verdict"] == "FAIL"
    monkeypatch.setattr(R, "_int", lambda v: isinstance(v, (int, np.integer)))
    monkeypatch.setattr(R, "_true", bool)
    monkeypatch.setitem(R.PUF_RULES, "mac_ok", lambda b: bool(b.get("ack_mac_ok")))
    assert R.judge_puf(slip, 20)["verdict"] == "PASS"


def test_guard_off_phase_a_shape(monkeypatch):
    rec = RUN._phase_a(guards_ok="no")
    assert R.judge_phase_a(rec)["outcome"] == "VOID"
    monkeypatch.setattr(R, "_true", lambda v: True)
    assert R.judge_phase_a(rec)["outcome"] != "VOID"


def test_guard_off_ring_lock_registered_totals():
    junk = {str(r): {"luts": ["x"], "pins": ["y"], "routes": []} for r in [*range(16), "u_ref"]}
    lax = R.judge_ring_lock(junk, copy.deepcopy(junk), counts={"loop_luts": 17, "loop_pins": 17, "fixed_routes": 0}, keys=list(junk))
    assert lax["verdict"] == "PASS"                                              # the registered defaults are what refuse it


def test_phase_a_accepts_numpy_record():
    rec = RUN._phase_a(DD_ci=np.array([-0.5, 0.6]), guards_ok=np.True_, complete=np.True_)
    assert R.judge_phase_a(rec)["verdict"] == "PASS"


# ------------------------------------------------------------------ check E eligibility at the differential noise
@pytest.mark.parametrize("blk,below,above", [(0, -9.0, -10.5), (3, -3.5, -4.5)])
def test_check_e_is_not_evaluable_below_the_derived_floor(blk, below, above):
    t = [True] * 72
    assert R.judge_check_e(t, t, below, blk, CFG)["verdict"] == "NOT-EVALUABLE"
    assert R.judge_check_e(t, t, above, blk, CFG)["verdict"] == "PASS"
    assert CFG["check_e"]["mds"][str(blk)] < CFG["check_e"]["eligible_floor"][str(blk)] < 12.0


def test_check_e_floor_gives_no_false_stop_and_catches_a_defective_detector():
    """The registered replay at x sqrt(2): at the floor the good detector never FAILs; a mis-loaded threshold does FAIL at -12."""
    from vlsi.r3.host import check_e_oc as EO
    noise = RUN.load_noise()["check_e"]
    t, y, st, k = np.asarray(noise["t"], float), np.asarray(noise["y"], float), noise["st"], noise["k"]
    trend = np.polyval(np.polyfit(t, y, 2), t)
    y = trend + 2 ** 0.5 * (y - trend)

    def verdicts(d, blk, kk, n=20):
        rng = np.random.default_rng(9)
        out = []
        for _ in range(n):
            r = EO.pairs_run(t, y, st, kk, rng, d, EO.block_size(blk), d_alarm=d / 2 ** 0.5)
            a = [bool(x) for x in r["alarmed"]]
            out.append(R.judge_check_e(a, a, float(P.G.verdict(r["diffs"])["mean"]), blk, CFG)["verdict"])
        return out

    for blk in (0, 3):
        floor = CFG["check_e"]["eligible_floor"][str(blk)]
        assert "FAIL" not in verdicts(-floor, blk, k)
        assert set(verdicts(-12.0, blk, k)) == {"PASS"}
        assert set(verdicts(-12.0, blk, dict(k, thr=k["thr"] * 3))) == {"FAIL"}


@pytest.mark.parametrize("blk", [0, 3])
def test_registered_floor_is_what_the_sweep_derives(blk):
    """The floor is not a chosen number: every run alarms at it, and not every run does one grid step below."""
    from vlsi.r3.host import check_e_oc as EO
    ce = RUN.load_noise()["check_e"]
    floor = CFG["check_e"]["eligible_floor"][str(blk)]
    rate = lambda d: EO.all_alarmed_rate(ce["t"], ce["y"], ce["by_window"], ce["k"], blk, d)
    assert rate(floor) == 1.0 and rate(floor + EO.SWEEP_STEP) == 1.0 and rate(floor - EO.SWEEP_STEP) < 1.0


# ------------------------------------------------------------------ each new guard does the work: switched off alone, the bad input passes
def test_guard_off_bitstream_binding(monkeypatch):
    bad = _boots(bitstream_sha256="a" * 64)
    with pytest.raises(R.ReverifyConfigError):
        R.judge_puf(bad, 20)
    monkeypatch.setattr(R, "_bound", lambda recs, variant="prod": None)
    assert R.judge_puf(bad, 20)["verdict"] == "PASS"


def test_guard_off_one_record_per_event(monkeypatch):
    copies = [_boots()[0]] * 20
    assert R.judge_puf(copies, 20)["verdict"] == "FAIL"
    monkeypatch.setattr(R, "_one_per", lambda recs, key: True)
    assert R.judge_puf(copies, 20)["verdict"] == "PASS"


def test_guard_off_frozen_sensor(monkeypatch):
    frozen = [(40.0, 40.0, i) for i in range(200)]
    assert R.judge_xadc(frozen, CFG)["verdict"] == "FAIL"
    monkeypatch.setitem(R.XADC_RULES, "sensors_move", lambda o, c: True)
    assert R.judge_xadc(frozen, CFG)["verdict"] == "PASS"


def test_guard_off_slot_schedule(monkeypatch):
    s = _trace()
    s["t_min"] = s["t_min"] + 3.0
    assert _ref(s)["verdict"] == "INCONCLUSIVE"
    monkeypatch.setattr(R, "_slots_bad", lambda s, c: None)
    assert _ref(s)["verdict"] == "PASS"


def test_guard_off_eligible_floor():
    t = [True] * 72
    low = {**CFG, "check_e": {**CFG["check_e"], "eligible_floor": {"0": 0.0, "3": 0.0}}}
    assert R.judge_check_e(t, t, -9.0, 0, CFG)["verdict"] == "NOT-EVALUABLE"
    assert R.judge_check_e(t, t, -9.0, 0, low)["verdict"] == "PASS"


def test_oc_result_paths_are_posix_on_every_host():
    from vlsi.r3.host import prereg_oc_reverify as PO
    assert "\\" not in PO._ladder_oc()["file"]

"""drift_legs: synthetic legs through the real analysis, verdict order, and the guards."""
import json
import time

import numpy as np
import pytest

from vlsi.r3.host import drift_legs as L

CFG = {"tier": "test", "settle": 0.1, "coverage_min": 0.9, "power_off_min_s": 3600, "power_on_to_start_max_s": 1800, "start_temp_tol_c": 2.0,
       "readout": {"burst_s": 0.25, "drop_last": 2, "max_bad_frac": 0.001},
       "smoke": {"duration_s": 300, "min_readouts": 673, "b0_range": [4591, 4651], "max_cadence_s": 0.446},
       "legs": {"1": {"state": "QUARANTINED", "cm": True, "duration_h": 4.0, "rule": "slope", "window_min": 90, "delta": True, "delta_rule": "spread_only"},
                "2": {"state": "UNCAL", "cm": False, "duration_h": 4.0, "rule": "slope", "window_min": 90, "delta": False}}}


def _gen(sd, r):
    return lambda n, b: r.normal(0, sd, (b, n))


def _an(leg="2", sd=0.8, seed=11, **kw):
    r = np.random.default_rng(seed)
    return L.analyze_records(L.synth_leg(CFG, leg, _gen(sd, r), r, **kw), CFG, leg, 300, report=False)


def test_flat_leg_passes():
    x = _an()
    assert x["verdict"] == "PASS" and x["settles"] and x["oc_refit"]["runnable"] and not x["fails"]


def test_planted_drift_fails_settles_only():
    x = _an(drift_per_h=0.3)
    assert x["verdict"] == "FAIL" and not x["settles"] and not x["fails"]
    assert abs(x["statistic"] - 0.3) < 0.07
    assert x["oc_refit"]["runnable"]                # the trend must not be read as noise


def test_excess_noise_is_inconclusive_not_pass():
    x = _an(sd=6.0)                                 # white SE at 90 min past the OC limit
    assert x["verdict"] == "INCONCLUSIVE" and not x["oc_refit"]["runnable"]


def test_delta_step_fails_stable_on_cm_on():
    x = _an("1", sd=0.9, delta_step=0.06)
    assert x["delta"]["spread"] > 0.03 and not x["delta"]["stable"] and x["verdict"] == "FAIL"


def test_flat_cm_on_recovers_delta_and_is_stable():
    x = _an("1", sd=0.9)
    assert abs(x["delta"]["pooled"] - 0.102) < 0.005 and x["delta"]["stable"] and x["verdict"] == "PASS"
    assert [h["hour"] for h in x["delta"]["hours"]] == [2, 3, 4]


@pytest.mark.parametrize("plant", ["open", "state", "end", "alarm", "released", "gap", "dropped"])
def test_a_single_guard_fails_the_leg(plant):
    r = np.random.default_rng(12)
    recs = L.synth_leg(CFG, "2", _gen(0.8, r), r)
    if plant == "open":
        recs[1000]["out_open"] = True
    elif plant == "state":
        recs[1000]["state"] = "TRUSTED"
    elif plant == "end":
        recs.pop()
    elif plant == "alarm":
        recs[-2]["alarm_cnt"] = 1
    elif plant == "released":
        recs[-2]["released"] = 1
    elif plant == "dropped":                        # readouts present, but every op of half an hour bad
        for x in recs:
            if x["kind"] == "readout" and 2 * 3600 <= x["t_s"] < 2.5 * 3600:
                x["w"]["bad"] = list(range(64))
    else:
        recs = [x for x in recs if x["kind"] != "readout" or not 2 * 3600 <= x["t_s"] < 2.5 * 3600]
    x = L.analyze_records(recs, CFG, "2", 100, report=False)
    assert x["verdict"] == "FAIL" and x["fails"]


def test_slow_wander_is_inconclusive_where_a_quadratic_per_hour_would_hide_it():
    """Mutation control: wander with a 30 min correlation time, invisible to check D's 600 s of data."""
    x = _an("2", sd=0.8, slow_sd=L.SLOW_SD)
    assert x["verdict"] == "INCONCLUSIVE"


def test_leg2_refusals():
    good = {"leg": "1", "config_sha256": "c", "verdict": "PASS", "start_temp_c": 36.0}
    assert L.leg2_refusal(good, "c") is None
    assert L.leg2_refusal(None, "c")
    assert L.leg2_refusal(good, "other")
    for k, v in (("leg", "2"), ("verdict", "INCONCLUSIVE"), ("verdict", "FAIL"), ("start_temp_c", None)):
        assert L.leg2_refusal(good | {k: v}, "c")


def test_start_temperature_gate():
    assert not L.start_temp_bad(37.9, 36.0, 2.0)
    assert L.start_temp_bad(38.1, 36.0, 2.0) and L.start_temp_bad(33.9, 36.0, 2.0)
    assert L.start_temp_bad(None, 36.0, 2.0)
    assert not L.start_temp_bad(40.0, None, 2.0)    # leg 1 only records its own


def test_same_boot_catches_a_reprogram():
    assert L.same_boot(int(25e6 * 3602), 3600.0)
    assert not L.same_boot(int(25e6 * 1000), 3600.0)   # reprogrammed 2600 s after t0


def test_a_failed_guard_outranks_inconclusive():
    r = np.random.default_rng(13)
    recs = L.synth_leg(CFG, "2", _gen(6.0, r), r)
    recs[1000]["out_open"] = True
    assert L.analyze_records(recs, CFG, "2", 100, report=False)["verdict"] == "FAIL"


def test_compact_round_trips_a_window():
    w = {"seq0": 7, "cyc": [10, 150, 310], "b0": [4620, 4621, 4619], "t_last": 2, "ok": [True, False, True], "both": 0, "margin_q": 0, "dev": [1, 2, 3]}
    e = L.expand(json.loads(json.dumps(L.compact(w))))
    assert e["cyc"] == w["cyc"] and e["ok"] == w["ok"] and e["b0"] == w["b0"]


def test_level_statistic_sees_a_step_between_the_windows():
    t = np.linspace(2, 4, 20000)
    y = np.where(t >= 3, 0.2, 0.0)
    assert abs(L.rule_stat(t, y, "level", 60, 4.0) - 0.2) < 1e-9


def test_noise_segments_remove_the_final_trend():
    r = np.random.default_rng(14)
    t = np.linspace(0, 4, 36000)
    y = r.normal(0, 1, 36000) + 0.5 * np.maximum(t - 3, 0)
    s = L.noise_segments(t, y, "slope", 60, 4.0)
    assert len(s) == 2 and all(abs(np.polyfit(np.arange(len(x)), x, 1)[0]) * len(x) < 0.2 for x in s)


def test_power_off_gate(monkeypatch, tmp_path):
    monkeypatch.setattr(L, "REPORTS", tmp_path)
    assert "no power-off" in L.power_off_ok(CFG, "1")
    (tmp_path / "r3_drift_power_off_leg1_1.json").write_text(json.dumps({"absent_s": 3599, "t1": 1e12}))
    assert "power off only" in L.power_off_ok(CFG, "1")
    (tmp_path / "r3_drift_power_off_leg1_2.json").write_text(json.dumps({"absent_s": 3700, "t1": 0}))
    assert "powered for" in L.power_off_ok(CFG, "1")
    (tmp_path / "r3_drift_power_off_leg1_3.json").write_text(json.dumps({"absent_s": 3700, "t1": time.time()}))
    assert L.power_off_ok(CFG, "1") is None


def test_cm_off_stable_is_not_applicable_never_pass():
    x = _an("2")
    assert x["verdict"] == "PASS" and x["delta_stable"] == "NOT-APPLICABLE" and x["delta"] is None


def test_cm_on_stable_verdict_is_reported():
    assert _an("1", sd=0.9)["delta_stable"] == "PASS"
    assert _an("1", sd=0.9, delta_step=0.06)["delta_stable"] == "FAIL"


def test_spread_only_rule_ignores_the_ci_but_still_catches_a_step():
    cfg = CFG
    em = L.em_model()[0]
    ts = sorted(int(k) for k in em)
    g = np.random.default_rng(20)
    win, t = [], 1.0 + np.arange(90) / 30
    for i in range(90):                             # hourly deltas 0.02 apart with tiny noise: every CI misses, the spread is inside
        d = 0.1 + 0.02 * (i // 30 == 2)
        tt = g.choice(ts, 61)
        win.append([{"b0": 4620 + d * em[str(k)] + g.normal(0, 1e-4), "t": int(k)} for k in tt])
    c = L.delta_table(win, t, em, 4.0, "ci_and_spread")
    o = L.delta_table(win, t, em, 4.0, "spread_only")
    assert not c["all_overlap_pooled"] and c["spread"] <= 0.03 and not c["stable"]
    assert o["rule"] == "spread_only" and o["stable"]
    r = np.random.default_rng(21)
    recs = L.synth_leg(cfg, "1", _gen(0.9, r), r, delta_step=0.06)
    assert L.analyze_records(recs, cfg, "1", 100, report=False)["delta_stable"] == "FAIL"


def _smoke(**kw):
    r = np.random.default_rng(22)
    short = {**CFG, "legs": {**CFG["legs"], "2": {**CFG["legs"]["2"], "duration_h": 300 / 3600}}}
    return [{"kind": "start", "smoke": True, "live_guard": True}] + L.synth_leg(short, "2", _gen(0.8, r), r, **kw)


def test_smoke_clean_passes_and_says_it_is_no_drift_gate():
    x = L.analyze_smoke(_smoke(), CFG)
    assert x["verdict"] == "PASS" and x["smoke_is_not_a_drift_gate"] and x["n_readouts"] >= 673


@pytest.mark.parametrize("plant", ["guard_off", "open", "state", "alarm", "released", "end", "short", "range"])
def test_smoke_fails_on_each_guard(plant):
    r = _smoke()
    if plant == "guard_off":
        r[0]["live_guard"] = False
    elif plant == "open":
        r[100]["out_open"] = True
    elif plant == "state":
        r[100]["state"] = "TRUSTED"
    elif plant == "alarm":
        r[-2]["alarm_cnt"] = 1
    elif plant == "released":
        r[-2]["released"] = 1
    elif plant == "end":
        r.pop()
    elif plant == "short":
        del r[200:-2]
    else:
        r[100]["w"]["b0"] = [4652] * 64
    assert L.analyze_smoke(r, CFG)["verdict"] == "FAIL"


def test_smoke_cadence_alone_fails_it_and_is_reported():
    r = _smoke()
    assert abs(L.analyze_smoke(r, CFG)["cadence_s_median"] - 0.401) < 1e-6
    for x in r:
        if x["kind"] == "readout":
            x["t_s"] *= 1.25
    a = L.analyze_smoke(r, CFG)
    assert a["verdict"] == "FAIL" and len(a["fails"]) == 1 and "UNCAL cadence" in a["fails"][0]


def test_smoke_cadence_at_the_limit_passes():
    r = _smoke()
    for x in r:
        if x["kind"] == "readout":
            x["t_s"] *= 0.445 / 0.401
    assert L.analyze_smoke(r, CFG)["verdict"] == "PASS"


def test_smoke_controls_all_hold_for_their_planted_reason():
    g = np.random.default_rng(30)
    c = L.smoke_mutations(CFG, _gen(0.8, g), g)
    assert all(v["ok"] for v in c.values()), c
    assert "smoke_uncal_cadence_too_slow" in c


def test_a_control_rejects_a_fail_for_another_reason(monkeypatch):
    """Mutation of the control itself: a FAIL from the wrong guard must not satisfy it."""
    assert L.planted_ok({"verdict": "FAIL", "fails": ["output open at 1"]}, "FAIL", "output open")
    assert not L.planted_ok({"verdict": "FAIL", "fails": ["no end record"]}, "FAIL", "output open")
    assert not L.planted_ok({"verdict": "FAIL", "fails": []}, "FAIL", "output open")
    assert not L.planted_ok({"verdict": "PASS", "fails": ["x"]}, "PASS", None)
    g = np.random.default_rng(31)
    monkeypatch.setattr(L, "analyze_smoke", lambda r, c: {"verdict": "FAIL", "fails": ["some other guard"], "cadence_s_median": 0.4})
    c = L.smoke_mutations(CFG, _gen(0.8, g), g)
    assert not any(v["ok"] for v in c.values())


def test_flat_control_fails_only_when_significantly_under_the_bar():
    assert L.wilson_upper(466 / 500, 500) >= 0.95 > L.wilson_upper(465 / 500, 500)     # 0.932 holds, 0.93 does not
    assert L.wilson_upper(0.9586, 500) >= 0.95
    assert L.wilson_upper(0.90, 500) < 0.95


def test_flat_rate_control_uses_the_v3_bar():
    assert L.O.P_JOINT_MIN == 0.95 and L.O.P_PASS_MIN == 0.90     # the joint bar moved, the in-leg re-check's did not


def test_smoke_refusals():
    good = {"config_sha256": "c", "verdict": "PASS", "end_wall": 100.0}
    assert L.smoke_refusal([good], "c", 101.0) is None
    assert L.smoke_refusal([], "c", 101.0)
    assert L.smoke_refusal([good], "other", 101.0)
    assert L.smoke_refusal([good | {"verdict": "FAIL"}], "c", 101.0)
    assert "after the smoke" in L.smoke_refusal([good], "c", 99.0)        # powered off before the smoke: warm-up not reset
    assert L.smoke_refusal([good], "c", None) and L.smoke_refusal([good | {"end_wall": None}], "c", 101.0)
    assert L.smoke_refusal([good, good | {"verdict": "FAIL"}], "c", 101.0)  # a later PASS file cannot shadow a FAIL
    assert L.smoke_refusal([good | {"config_sha256": "other", "verdict": "FAIL"}, good], "c", 101.0) is None


def test_no_checkpoints_is_a_guard_failure():
    r = [x for x in _smoke() if x["kind"] != "checkpoint"]
    assert "checkpoints" in " ".join(L.analyze_smoke(r, CFG)["fails"])


def test_live_guard_control_runs_the_real_loop():
    c = L.live_guard_control(CFG)
    assert all(v["ok"] for v in c.values()), c


def test_live_guard_control_catches_a_loop_with_no_stop(monkeypatch):
    real = L.leg_loop
    monkeypatch.setattr(L, "leg_loop", lambda *a: real(*a[:-1], False))     # the stop deleted from the loop: guard on no longer stops
    c = L.live_guard_control(CFG)
    assert not c["smoke_live_guard_on_stops_at_open_sample"]["ok"]


class _Status:
    def __init__(self, open_):
        self.state, self.cm, self.calibrated, self.out_open = "UNCAL", False, False, open_


class _Board:
    def __init__(self, open_at):
        self.n, self.open_at = 0, open_at

    def status(self):
        self.n += 1
        return _Status(self.n == self.open_at)

    def rd(self, _):
        return 0

    def cycles(self):
        return 0


class _Rec(list):
    append = list.append


def test_live_guard_stops_the_loop_at_the_open_sample(monkeypatch):
    w = {"seq0": 0, "cyc": [0, 1, 2], "b0": [4620] * 3, "t_last": 0, "ok": [True] * 3, "both": 0, "margin_q": 0}
    monkeypatch.setattr(L.C, "readout", lambda b, sm, s: {"window": w, "env": {"temp_c": 36.0, "vccint_v": 1.0, "read_s": 0.0}})
    monkeypatch.setitem(L.leg_loop.__globals__, "checkpoint", lambda b, i, t: {"kind": "checkpoint", "i": i, "t_s": t, "alarm_cnt": 0, "margin_cnt": 0, "released": 0})
    rec = _Rec()
    L.leg_loop(_Board(3), None, rec, {"git_sha": "x", "batch_nonce": "y"}, CFG, "2", time.time(), 0, 0.0, 60.0)
    kinds = [r["kind"] for r in rec]
    assert kinds[-1] == "stop" and "end" not in kinds and sum(k == "readout" for k in kinds) == 3


def test_flat_rates_tally_the_real_verdicts():
    x = L.flat_rates(CFG, n_runs=2, n_sim=200, procs=1)
    assert set(x) == {"flat_cm_on", "flat_cm_on_at_cm_off_noise", "flat_cm_off"}
    assert all(abs(sum(v["got"].values()) - 1) < 1e-9 and v["guard_fails"] == 0 for v in x.values())
    assert x["flat_cm_off"]["delta_stable_values"] == ["NOT-APPLICABLE"]
    assert "NOT-APPLICABLE" not in x["flat_cm_on"]["delta_stable_values"]

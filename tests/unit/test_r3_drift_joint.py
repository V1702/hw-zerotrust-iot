"""drift_joint: the fast OC against the real one, delta against delta_table, and the rule decision."""
import numpy as np
import pytest

from vlsi.r3.host import drift_joint as J
from vlsi.r3.host import drift_legs as L
from vlsi.r3.host import drift_oc as O

CFG = {"legs": {"1": {"cm": True, "duration_h": 4.0, "rule": "slope", "window_min": 90, "delta": True, "delta_rule": "spread_only"},
                "2": {"cm": False, "duration_h": 4.0, "rule": "slope", "window_min": 90, "delta": False}}}


def _ar(phi, sd, n, r):
    return O.ar1_series(phi, sd, n, 1, r)[0]


@pytest.mark.parametrize("sd,phi,blocks", [(0.8, 0.0, (1, 64)), (1.0, 0.5, (16, 256)), (3.0, 0.9, (64, 1024, 4096, 6733))])
def test_fast_oc_matches_the_real_oc(sd, phi, blocks):
    r = np.random.default_rng(1)
    segs = [_ar(phi, sd, 13466, r), _ar(phi, sd, 13466, r)]
    real = O.oc(segs, blocks, "slope", 90, 0.401, r, 3000)
    fast = J.fast_oc(segs, blocks, 90, 0.401, r, 3000)
    assert abs(real["worst_p_pass_true_0"] - fast["p0"]) < 0.03
    assert abs(real["worst_p_pass_true_0.2"] - fast["p2"]) < 0.03


def test_fast_oc_ar1_variance_is_exact():
    r = np.random.default_rng(2)
    segs = [_ar(0.7, 2.0, 40000, r)]
    p0 = J.fast_oc(segs, (), 90, 0.401, r)["by"]["ar1"][0]
    sd, phi = float(segs[0].std()), O.C.lag1(segs)
    sim = O.simulate_rule(lambda n, b: O.ar1_series(phi, sd, n, b, r), "slope", 90, 0.401, 4000)
    assert abs(p0 - sim["p_pass_true_0"]) < 0.02


def test_a_noise_model_without_data_is_not_runnable():
    r = np.random.default_rng(3)
    x = J.fast_oc([r.normal(0, 0.1, 500)], (1, 501), 90, 0.401, r, 200)
    assert x["dropped"] == ["mbb_501"] and not x["runnable"]


def _windows(r, n, delta=0.1):
    em = L.em_model()[0]
    ts = sorted(int(k) for k in em)
    out = []
    for _ in range(n):
        tt = r.choice(ts, 61)
        z = np.rint(4620 + delta * np.array([em[str(t)] for t in tt]) + r.normal(0, 5, 61)).astype(int)
        out.append([{"b0": int(b), "t": int(t)} for b, t in zip(z, tt)])
    return out, em


def test_delta_from_stats_matches_delta_table():
    r = np.random.default_rng(4)
    win, em = _windows(r, 900)
    t = 1.0 + np.arange(900) / 300                  # three hours of 300 windows
    tab = L.delta_table(win, t, em, 4.0, "ci_and_spread")
    st = J.window_stats(win, em)
    s = np.stack([st[300 * i:300 * (i + 1)].sum(0) for i in range(3)])
    d = J.delta_from_stats(s, 300)
    assert d["ci_holds"] == tab["all_overlap_pooled"] and d["spread_ok"] == (tab["spread"] <= 0.03)
    assert d["step_fails"] and J.delta_from_stats(s, 300, bound=0.2)["step_fails"] is False
    b = s[:, 1] / s[:, 0]
    hw = 1.96 * np.sqrt((s[:, 2] - b * s[:, 1]) / (s[:, 3] - 300 - 1) / s[:, 0])
    assert np.allclose(b, [h["delta"] for h in tab["hours"]]) and np.allclose(hw, [h["hw"] for h in tab["hours"]])


def test_one_run_residuals_match_noise_segments():
    """A real slope must not reach the re-check: the same run gives flat and 0.2 together."""
    r = np.random.default_rng(5)
    su = J.prepare(CFG, "2")
    y = r.normal(0, 1, su["n"])
    t = (np.arange(su["n"]) + 1) * 0.401 / 3600
    a = J.one_run(su, y, None, np.random.default_rng(6), 500)
    b = J.one_run(su, y + 0.2 * t, None, np.random.default_rng(6), 500)
    assert abs(b["stat"] - a["stat"] - 0.2) < 1e-9 and a["runnable"] == b["runnable"]
    seg = L.noise_segments(t, y, "slope", 90, 4.0)
    p, q = y[su["pre"]], y[su["m"]]
    mine = [p - su["qp"] @ (su["qp"].T @ p), q - su["qw"] @ (su["qw"].T @ q)]
    assert all(np.allclose(u, v, atol=1e-8) for u, v in zip(seg, mine))


def _m(pf, pb, stable=0.99, step=1.0, ci=0.03):
    row = {"p_leg_pass_flat": pf, "p_leg_pass_slope_0.2": pb, "false_inconclusive": 0.0, "false_fail": 1 - pf}
    return {"runs": 10, "rule": {"ci_and_spread": row, "spread_only": {**row, "p_leg_pass_flat": pf + ci}}, "p_spread_miss_stable": 1 - stable, "p_step_0.06_caught_by_spread": step}


def test_decide_runs_spread_only_at_the_v3_bar():
    d = J.decide({"a": _m(0.93, 0.01)}, {"a": _m(0.93, 0.01)}, "spread_only")       # spread_only 0.96 on both
    assert d["delta_rule"] == "spread_only" and d["runnable"] and not d["retired_ci_rule_leg_1_reported_only"]["runnable"]


def test_decide_refuses_a_rule_the_config_does_not_run():
    d = J.decide({"a": _m(0.93, 0.01)}, {"a": _m(0.93, 0.01)}, "ci_and_spread")
    assert not d["config_matches"] and not d["runnable"]


def test_decide_refuses_when_fast_oc_failed_validation():
    assert not J.decide({"a": _m(0.93, 0.01)}, {"a": _m(0.93, 0.01)}, "spread_only", False)["runnable"]


@pytest.mark.parametrize("leg1,leg2", [(_m(0.91, 0.01), _m(0.93, 0.01)),            # leg 1 0.94: over the old 0.90, under the bar
                                       (_m(0.93, 0.01), _m(0.91, 0.01)),            # leg 2 the same
                                       (_m(0.93, 0.01, stable=0.90), _m(0.93, 0.01)),   # the spread test's own OC fails
                                       (_m(0.93, 0.01, step=0.90), _m(0.93, 0.01)),
                                       (_m(0.93, 0.06), _m(0.93, 0.01))])           # lets a true 0.2 through
def test_decide_stops_on_any_missed_figure(leg1, leg2):
    assert not J.decide({"a": leg1}, {"a": leg2}, "spread_only")["runnable"]


def test_a_chunk_is_deterministic():
    """Same seed, same counts, whichever process runs it. Float sums rely on job order: see run()."""
    r = np.random.default_rng(40)
    segs = [_ar(0.3, 1.0, 13466, r), _ar(0.3, 1.0, 13466, r)]
    stats = np.column_stack([r.uniform(90, 110, 500), r.normal(10, 1, 500), r.uniform(900, 1100, 500), np.full(500, 61.0)])
    J._init(CFG, segs, segs, stats)
    job = ("1", "off", "mbb_16", [0, 1, 2], 123)
    assert J._chunk(job) == J._chunk(job)
    assert J._chunk(job) != J._chunk(("1", "off", "mbb_16", [0, 1, 2], 124))


def test_worst_model_decides():
    d = J.worst({"a": _m(0.99, 0.001), "b": _m(0.91, 0.06)}, "ci_and_spread")
    assert d["p_leg_pass_flat"] == 0.91 and d["p_leg_pass_slope_0.2"] == 0.06 and not d["runnable"]

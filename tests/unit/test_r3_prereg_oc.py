"""prereg_oc_r3: the D2 minute verdict check and the D3/RC-R3-11 temp-step checks can fail, and fail on the right inputs.
Each refusal is also shown passing with its guard disabled (mutation)."""
import numpy as np
import pytest

from vlsi.r3.host import calib_route_stage1 as S
from vlsi.r3.host import prereg_oc_r3 as P


def test_self_check():
    P._self_check()


def test_n_is_the_zero_miss_n():
    assert P.minutes_needed() == P.N_PAIRS == 72
    assert P.cp(72, 72)[0] >= 0.95 > P.cp(71, 71)[0]


def test_minute_check_passes_all_alarm_and_fails_one_miss():
    assert P.minute_check([True] * 72, -164.0)["verdict"] == "PASS"
    miss = [True] * 71 + [False]
    assert P.minute_check(miss, -164.0)["verdict"] == "FAIL"
    raw = lambda x, n: x / n                                     # mutation: the exact bound replaced by the raw fraction
    assert P.minute_check(miss, -164.0, cp_lo=raw)["verdict"] == "PASS"


def test_minute_check_is_not_evaluable_inside_the_mds(monkeypatch):
    assert P.minute_check([False] * 72, -3.0)["verdict"] == "NOT-EVALUABLE"
    monkeypatch.setattr(P, "MDS", 0.0)                           # mutation: applicability guard off
    assert P.minute_check([False] * 72, -3.0)["verdict"] == "FAIL"


def test_minute_check_fails_short_runs(monkeypatch):
    assert P.minute_check([True] * 71, -164.0)["verdict"] == "FAIL"
    monkeypatch.setattr(P, "N_PAIRS", 0)                         # mutation: pair-count guard off
    assert P.minute_check([True] * 71, -164.0, cp_lo=lambda x, n: 1.0)["verdict"] == "PASS"


@pytest.fixture(scope="module")
def leg1():
    g, k = S.leg1(), S.det_consts()
    return g, k, P.flat_blocks(S.blocks_of(g["by_window"], k))


def test_minute_replay_matches_judge(leg1):
    g, k, _ = leg1
    blk = S.blocks_of(g["by_window"][:200], k)
    F = P.flat_blocks(blk)
    c = float(np.mean(np.concatenate([b[2] for b in blk])))
    for d in (0.0, -8.75, -164.0):
        want = [int(S.judge(b, c, k, d)[0].sum()) for b in blk]
        assert P.readout_hits(F, k, 0, len(blk), c, d).tolist() == want


def test_real_pairs_at_minus_3_are_not_evaluable_and_at_minus_164_pass(leg1):
    g, k, F = leg1
    rng = np.random.default_rng(7)
    for d, want in ((-3.0, "NOT-EVALUABLE"), (-164.0, "PASS")):
        r = P.pairs_run(g["t"], g["y"], F, k, rng, d)
        assert P.minute_check(r["alarmed"], float(r["diffs"].mean()))["verdict"] == want


def test_plateau_rule_fails_both_hystereses_and_passes_none(monkeypatch):
    rng = np.random.default_rng(1)
    z = np.zeros(10)
    off = P.temp_step_check(P.schedule(2.24, 2.24, 0.0, z, rng, h_off=1.0), rng, 50)
    rat = P.temp_step_check(P.schedule(2.24, 0.5, 0.0, z, rng), rng, 50)
    assert not off["approach_pass"] and not rat["approach_pass"]
    assert off["hyst_pass"] and rat["hyst_pass"]                 # the retired rule could not fail (RC-R3-11)
    assert P.temp_step_check(P.schedule(2.24, 2.24, 0.0, z, rng), rng, 50)["approach_pass"]
    monkeypatch.setattr(P, "plateau_pass", lambda a, b: True)    # mutation: plateau guard off
    assert P.temp_step_check(P.schedule(2.24, 2.24, 0.0, z, rng, h_off=1.0), rng, 50)["approach_pass"]


def test_plateau_rule_null_pass_rate_at_least_095(leg1):
    g, _, _ = leg1
    r = P.leg1_minute_resid(g["t"], g["y"])
    o = P.temp_oc(r, n_sim=60)
    for name in ("k_0.42", "k_1", "k_2.24", "k_2.24_lag_3"):
        assert o[name]["p_approach_pass"] >= 0.95, (name, o[name])
    assert o["offset_hyst_2.24_h_1"]["p_approach_pass"] <= 0.05 and o["ratchet_2.24_vs_1.12"]["p_approach_pass"] <= 0.2


def test_h3_clean_k_and_lag_recovered():
    rng = np.random.default_rng(0)
    r = P.temp_step_check(P.schedule(2.0, 2.0, 3.0, np.zeros(10), rng), rng, 20)
    assert abs(r["k"] - 2.0) < 0.15 and r["lag_min"] == 3 and r["heldout_pass"] and r["approach_pass"]


def test_h3_k_bar_fails_when_noise_is_too_large(leg1):
    g, _, _ = leg1
    rng = np.random.default_rng(2)
    r = P.leg1_minute_resid(g["t"], g["y"])
    assert not P.temp_step_check(P.schedule(0.42, 0.42, 0.0, r * 6, rng), rng, 50)["k_pass"]


def test_h3_heldout_fails_on_a_ratchet():
    rng = np.random.default_rng(3)
    assert not P.temp_step_check(P.schedule(2.24, 0.5, 0.0, np.zeros(10), rng), rng, 20)["heldout_pass"]


def test_readout_with_no_complete_block_has_zero_hits():
    import numpy as np
    k = {"var_off": 1.0, "thr": 1.0}
    F = {"S": np.array([100.0, 0.0, 100.0]), "Vb": np.ones(3), "b_at": np.array([0, 1, 1, 3])}   # readout 1 has no block
    assert P.readout_hits(F, k, 0, 3, 0.0, 0.0).tolist() == [1, 0, 1]


def test_c1_bar_is_absolute_rc_r3_12(leg1, monkeypatch):
    """RC-R3-12: C1 is k CI95 half-width <= 0.10 counts/degC. Defined at k = 0 (the relative bar was 0.00 there) and
    still FAILs a noisy design; the old relative bar and a bar mutated wide are both caught."""
    g, _, _ = leg1
    r = P.leg1_minute_resid(g["t"], g["y"])
    assert P.K_ABS_HW == 0.10
    rng = np.random.default_rng(5)
    rate = lambda k, res, n: np.mean([P.temp_step_check(P.schedule(k, k, 0.0, res, rng), rng, 50)["k_pass"] for _ in range(n)])
    assert rate(0.0, r, 100) >= 0.90 and rate(0.42, r, 100) >= 0.90      # 0.90: Monte-Carlo slack at n = 100; the stamped OC holds the 0.95 bar
    assert rate(0.42, r * P.K_NOISE_X, 40) <= 0.05
    noisy = P.schedule(0.42, 0.42, 0.0, r * P.K_NOISE_X, rng)
    monkeypatch.setattr(P, "K_ABS_HW", 1.0)                              # mutation: bar widened
    assert P.temp_step_check(noisy, rng, 50)["k_pass"]


def test_c1_runnable_needs_a_gate_that_can_pass_and_fail():
    ok = {"k_0": {"p_k_pass": 0.97}, "k_0.42": {"p_k_pass": 0.96}, "k_0.42_noise_x2": {"p_k_pass": 0.0}}
    assert P.k_runnable(ok)
    assert not P.k_runnable(dict(ok, **{"k_0.42_noise_x2": {"p_k_pass": 1.0}}))   # cannot fail
    assert not P.k_runnable(dict(ok, k_0={"p_k_pass": 0.0}))                       # cannot pass (the relative bar at k = 0)
    assert not P.k_runnable(dict(ok, **{"k_0.42": {"p_k_pass": 0.94}}))


@pytest.mark.parametrize("lag", [3.0, -3.0])
def test_lag_fallback_sign_is_tested_directly(lag, monkeypatch):
    """Finding 5: B0 lagging T by +3 min (or leading by 3) is recovered only with the right sign of the delay. Noise-free,
    so a misaligned T leaves a residual offset between the approach directions and the plateau rule FAILs."""
    rng = np.random.default_rng(11)
    clean = P.schedule(2.0, 2.0, lag, np.zeros(10), rng)
    ok = P.temp_step_check(clean, rng, 20)
    assert ok["lag_min"] == int(lag) and ok["approach_pass"]
    monkeypatch.setattr(P, "_delayed", lambda s, L: np.interp(s["m"] + L, s["m"], s["T"]))     # mutation: sign flipped
    assert not P.temp_step_check(clean, rng, 20)["approach_pass"]

"""drift_oc: the OC rule against the normal answer, and its mutation controls."""
import numpy as np
from scipy.stats import norm

from vlsi.r3.host import drift_char as C
from vlsi.r3.host import drift_oc as O


def _white(sd, r):
    return lambda n, b: r.normal(0, sd, (b, n))


def test_slope_oc_matches_the_normal_answer():
    r = np.random.default_rng(1)
    sd = 0.9
    x = O.simulate_rule(_white(sd, r), "slope", 60, 0.4, 4000)
    se = C.ols_slope_hw(sd, 9000, 1.0) / 1.96
    assert abs(x["stat_sd"] - se) < 0.003
    assert abs(x["p_pass_true_0"] - (2 * norm.cdf(0.1 / se) - 1)) < 0.015


def test_true_slope_is_additive_in_the_statistic():
    """The OC adds the true slope to the noise statistic: check that against a series that really has it."""
    n = 9000
    t = np.linspace(0, 1, n)
    y = np.random.default_rng(2).normal(0, 1, (1, n))
    assert abs(O.slope_stat(y + 0.2 * t, 1.0)[0] - O.slope_stat(y, 1.0)[0] - 0.2) < 1e-9
    t2 = np.linspace(0, 2, 2 * n)
    z = np.random.default_rng(3).normal(0, 1, (1, 2 * n))
    assert abs(O.level_stat(z + 0.2 * t2)[0] - O.level_stat(z)[0] - 0.2) < 1e-3


def test_runnable_needs_both_probabilities():
    r = np.random.default_rng(4)
    unit = C.ols_slope_hw(1.0, 9000, 1.0) / 1.96
    g = O.oc([r.normal(0, 0.05 / unit, 40000)], (1,), "slope", 60, 0.4, r, 1000)
    b = O.oc([r.normal(0, 0.09 / unit, 40000)], (1,), "slope", 60, 0.4, r, 1000)     # mutation: same rule, too noisy
    assert g["runnable"] and not b["runnable"]
    assert b["worst_p_pass_true_0"] < 0.9 and b["worst_p_pass_true_0.2"] > 0.05


def test_worst_case_catches_noise_that_block_1_misses():
    """Mutation control: on AR(1) noise a block-1 bootstrap alone would pass; the worst case must not."""
    r = np.random.default_rng(5)
    segs = [O.ar1_series(0.98, 1.0, 3000, 1, r)[0] for _ in range(12)]
    wide = O.oc(segs, (1, 256), "slope", 60, 0.4, r, 500)
    assert wide["by_noise_model"]["mbb_1"]["stat_sd"] < 0.6 * wide["by_noise_model"]["mbb_256"]["stat_sd"]
    assert wide["worst_stat_sd"] >= wide["by_noise_model"]["mbb_256"]["stat_sd"]


def test_a_noise_model_without_data_is_not_runnable():
    """Mutation control: lost data must not drop the most pessimistic model and flip the verdict."""
    r = np.random.default_rng(8)
    unit = C.ols_slope_hw(1.0, 9000, 1.0) / 1.96
    s = [r.normal(0, 0.03 / unit, 500)]
    assert O.oc(s, (1,), "slope", 60, 0.4, r, 300)["runnable"]
    x = O.oc(s, (1, 501), "slope", 60, 0.4, r, 300)
    assert x["models_without_data"] == ["mbb_501"] and not x["runnable"]


def test_level_rule_uses_two_windows():
    r = np.random.default_rng(6)
    x = O.simulate_rule(_white(0.9, r), "level", 60, 0.4, 2000)
    assert abs(x["stat_sd"] - 0.9 * np.sqrt(2 / 9000)) < 0.002


def test_mbb_series_keeps_blocks_inside_segments():
    r = np.random.default_rng(7)
    y = O.mbb_series([np.zeros(100), np.ones(100)], 50, 100, 200, r)
    assert all(len(set(v[:50].tolist())) == 1 for v in y)
    assert O.mbb_series([np.zeros(100)], 101, 100, 2, r) is None


def test_exp_window_slope_decays_with_leg_length():
    assert abs(O.exp_window_slope(2.0, 0.25, 5.0, 60)) < abs(O.exp_window_slope(2.0, 0.25, 2.0, 60))

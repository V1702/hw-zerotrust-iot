"""oc_common: shared operating-characteristic primitives for the C-09 re-verification pre-regs.
Each helper is checked on both sides of its boundary, and `runnable` is shown refusing on each of its two bars."""
import numpy as np
import pytest

from vlsi.r3.host import oc_common as O
from vlsi.r3.host import prereg_oc_r3 as P


def test_cp_matches_prereg_oc_r3():
    assert O.cp is P.cp


def test_zero_miss_n():
    assert O.zero_miss_n(0.95, upper=False) == 72
    assert O.zero_miss_n(0.01, upper=True) == 368


def test_zero_miss_n_is_the_smallest_n():
    n = O.zero_miss_n(0.01, upper=True)
    assert O.cp(0, n)[1] <= 0.01 < O.cp(0, n - 1)[1]
    n = O.zero_miss_n(0.95, upper=False)
    assert O.cp(n, n)[0] >= 0.95 > O.cp(n - 1, n - 1)[0]


def test_k_max_boundary():
    assert O.k_max(1440, 0.01) == 7
    assert O.k_max(720, 0.01) == 2
    assert O.k_max(368, 0.01) == 0
    assert O.k_max(100, 0.01) == -1


def test_k_max_is_tight_both_sides():
    k = O.k_max(1440, 0.01)
    assert O.cp(k, 1440)[1] <= 0.01 < O.cp(k + 1, 1440)[1]


def test_all_pass_oc_values():
    assert round(O.all_pass_oc(20, 0.001), 4) == 0.9802
    assert round(O.all_pass_oc(20, 0.14), 4) == 0.0490
    assert round(O.all_pass_oc(24, 0.12), 4) == 0.0465


def test_binom_pass_values():
    assert round(O.binom_pass(1440, 7, 0.002), 4) == 0.9906
    assert round(O.binom_pass(1440, 7, 0.01), 4) == 0.0248


def test_block_bootstrap_preserves_rate():
    rng = np.random.default_rng(20261207)
    flags = (rng.random(10_000) < 0.01).astype(float)
    c = O.block_bootstrap_counts(flags, block=30, n_out=1440, n_sim=2000, rng=np.random.default_rng(1))
    assert c.shape == (2000,)
    assert abs(c.mean() / 1440 - flags.mean()) < 0.002


def test_block_bootstrap_inflates_variance_for_clustered():
    flags = np.zeros(6000)
    flags[::300] = 1
    flags = np.clip(np.convolve(flags, np.ones(10), "same"), 0, 1)             # alarms arrive in runs of 10
    v1 = O.block_bootstrap_counts(flags, 1, 1440, 3000, np.random.default_rng(2)).var()
    v30 = O.block_bootstrap_counts(flags, 30, 1440, 3000, np.random.default_rng(2)).var()
    assert v30 > 3 * v1


def test_block_bootstrap_refuses_bad_input():
    with pytest.raises(ValueError):
        O.block_bootstrap_counts(np.zeros(5), block=30, n_out=10, n_sim=2, rng=np.random.default_rng(0))   # shorter than a block
    with pytest.raises(ValueError):
        O.block_bootstrap_counts(np.array([0.0, np.nan, 1.0]), block=1, n_out=10, n_sim=2, rng=np.random.default_rng(0))


def test_runnable_both_sides():
    assert O.runnable(0.95, 0.05)
    assert not O.runnable(0.89, 0.01)           # cannot reasonably pass
    assert not O.runnable(0.99, 0.051)          # cannot reasonably fail
    assert O.runnable(0.90, 0.05)               # both bars inclusive
    assert not O.runnable(float("nan"), 0.01)   # a missing figure is never runnable

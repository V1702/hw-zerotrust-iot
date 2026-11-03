"""prereg_oc_r3: the H2 verdict check and H3 temp-step checks can fail, and fail on the right inputs."""
import numpy as np
import pytest

from vlsi.r3.host import calib_route_stage1 as S
from vlsi.r3.host import prereg_oc_r3 as P


def test_self_check():
    P._self_check()


def test_exact_bounds_and_minute_n():
    assert P.cp(0, 368)[1] <= 0.01 < P.cp(0, 367)[1]
    assert P.minutes_needed(0.95, False) == 72 and P.minutes_needed(0.01, True) == 368


def test_h2_verdict_check_fails_on_weak_on_and_noisy_off():
    assert P.verdict_check((20000, 20000), (0, 20000))["on_pass"]
    assert not P.verdict_check((3000, 20000), (0, 20000))["on_pass"]       # 15 % block hits: window ALARM ~ 0.2
    assert not P.verdict_check((20000, 20000), (2000, 20000))["off_pass"]  # 10 % false block hits


def test_h2_vectorised_hits_match_judge():
    g, k = S.leg1(), S.det_consts()
    blk = S.blocks_of(g["by_window"][:200], k)
    F = P.flat_blocks(blk)
    c = float(np.mean(np.concatenate([b[2] for b in blk])))
    for d in (0.0, -8.75, -164.0):
        want = sum(int(S.judge(b, c, k, d)[0].sum()) for b in blk)
        assert P.hits_in(F, k, 0, len(blk), c, d)[0] == want


@pytest.fixture(scope="module")
def resid():
    g = S.leg1()
    return P.leg1_minute_resid(g["t"], g["y"])


def test_h3_clean_k_and_lag_recovered():
    rng = np.random.default_rng(0)
    s = P.schedule(2.0, 2.0, 3.0, np.zeros(10), rng)
    r = P.temp_step_check(s, rng, 20)
    assert abs(r["k"] - 2.0) < 0.15 and r["lag_min"] == 3 and r["heldout_pass"]


def test_h3_offset_hysteresis_fails_the_proposed_check_and_passes_the_owner_check():
    rng = np.random.default_rng(1)
    r = P.temp_step_check(P.schedule(2.24, 2.24, 0.0, np.zeros(10), rng, h_off=1.0), rng, 20)
    assert not r["approach_pass"]
    assert r["hyst_pass"]          # pinned defect: k_up vs k_dn is blind to offset hysteresis
    r0 = P.temp_step_check(P.schedule(2.24, 2.24, 0.0, np.zeros(10), rng), rng, 20)
    assert r0["approach_pass"]     # accepts-good


def test_h3_k_bar_fails_when_noise_is_too_large(resid):
    rng = np.random.default_rng(2)
    assert not P.temp_step_check(P.schedule(0.42, 0.42, 0.0, resid * 6, rng), rng, 50)["k_pass"]


def test_h3_heldout_fails_on_a_ratchet():
    rng = np.random.default_rng(3)
    assert not P.temp_step_check(P.schedule(2.24, 0.5, 0.0, np.zeros(10), rng), rng, 20)["heldout_pass"]

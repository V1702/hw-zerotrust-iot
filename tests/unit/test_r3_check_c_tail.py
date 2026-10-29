"""check_c_tail: both estimators recover a known block mean from a ring that logs only hits (SYNTHETIC)."""
import numpy as np
import pytest

from vlsi.r3.host import check_c_tail as T

CAL = {"k1": 12, "mad": 1, "se2_q": 325, "sr2_q": 584}       # calibration 7bc9b32
TS = np.arange(2, 41)


def ring(m, n_blocks=2_000_000, seed=5):
    """CM-on blocks, block V from the T schedule, mean S/11 = m: the ring keeps only rung-1 hits."""
    v = T.block_v(CAL, TS, n_blocks, seed)
    s = np.random.default_rng(seed).normal(m * 11, np.sqrt(v))
    z0 = 12 / np.sqrt((584 + 650) / 256)
    hit = s > z0 * np.sqrt(v)
    ev = [{"blk": 1, "r1": 1, "s_q8": round(x * 256), "v_q8": round(y * 256)} for x, y in zip(s[hit], v[hit])]
    blocks = [{"cm": False, "ops": 1000, "ev_cnt": 0, "suppressed": 0, "events": []},
              {"cm": True, "ops": 11 * n_blocks, "ev_cnt": len(ev), "suppressed": 0, "events": ev}]
    return blocks, T.block_v(CAL, TS)


@pytest.mark.parametrize("m", [3.0, 4.4, 10.0])
def test_estimators_recover_the_mean_logged_tail_does_not(m):
    blocks, v_blocks = ring(m)
    r = T.estimate(blocks, CAL, v_blocks)
    assert abs(r["m_from_rate"] - m) < 0.15 and abs(r["m_from_excess"] - m) < 0.5
    if m < 5:
        assert r["logged_S_over_11"][2] > m + 4        # the logged mean is the tail, not m (mutation)

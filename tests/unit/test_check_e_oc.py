"""check_e_oc: the registered check E rule replayed at the rebuilt block sizes, software only (C-09, #30 review)."""
import numpy as np
import pytest

from vlsi.r3.host import check_e_oc as E
from vlsi.r3.host import reverify_l07 as R

K = {"thr": 12.0, "var_off": 4.57, "sr2": 2.0, "se2": 1.0, "em": np.full(64, 20.0)}


def _leg(hours=3.0, period_s=2.0, ops=61, noise=1.0, seed=1):
    rng = np.random.default_rng(seed)
    n = int(hours * 3600 / period_s)
    t = (np.arange(n) + 1) * period_s / 3600
    by = [[{"b0": float(100 + rng.normal(0, noise)), "t": int(rng.integers(0, 64))} for _ in range(ops)] for _ in range(n)]
    y = np.array([np.mean([o["b0"] for o in w]) for w in by])
    return t, y, E.stream_of(by, K)


@pytest.fixture(scope="module")
def leg():
    return _leg()


def test_block_sizes():
    assert [E.block_size(b) for b in range(4)] == [11, 22, 44, 88]


def test_blocks_span_readouts_so_88_ops_exist_in_a_minute(leg):
    t, y, st = leg
    i0, i1 = np.searchsorted(t, [1.0, 1.0 + 1 / 60])
    assert (st["op_at"][i1] - st["op_at"][i0]) // 88 >= E.N_ALARM                  # 61-op readouts, yet a minute holds many 88-op blocks


def test_minute_alarm_with_and_without_an_effect(leg):
    t, y, st = leg
    i0, i1 = np.searchsorted(t, [1.0, 1.0 + 1 / 60])
    c = float(st["b"][:5000].mean())
    for nb in (11, 88):
        assert E.minute_alarmed(st, K, i0, i1, c, -40.0, nb) is True              # a large effect alarms (accepts-good)
        assert E.minute_alarmed(st, K, i0, i1, c, 0.0, nb) is False               # no effect does not


def test_too_short_a_minute_never_alarms(leg):
    t, y, st = leg
    assert E.minute_alarmed(st, K, 5, 6, 100.0, -500.0, 88) is False              # one 61-op readout holds no full 88-op block


def test_ladder_reports_pass_at_a_big_effect_and_not_at_zero(leg):
    t, y, st = leg
    cfg = R.load_config()
    for blk in (0, 3):
        o = E.ladder(t, y, st, K, cfg, blk, n_sim=12)
        assert o["p_pass_at_eligible"] >= 0.9 and o["p_pass_at_zero"] <= 0.05, o


def test_check_e_oc_not_runnable_when_a_block_size_cannot_detect(leg):
    t, y, st = leg
    cfg = R.load_config()
    weak = {**K, "thr": 1e6}                                                      # a detector that never hits can never reach 72/72
    o = E.check_e_oc(t, y, st, weak, cfg, n_sim=6)
    assert o["runnable"] is False


def test_check_e_oc_runnable_on_a_quiet_detector(leg):
    t, y, st = leg
    o = E.check_e_oc(t, y, st, K, R.load_config(), n_sim=12)
    assert o["runnable"] is True and set(o["by_blk_sel"]) == {"0", "3"}

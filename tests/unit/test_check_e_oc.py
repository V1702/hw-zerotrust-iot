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
    o = E.check_e_oc(t, y, st, {**K, "thr": 6.0}, R.load_config(), n_sim=12, n_report=6)
    assert o["runnable"] is True and o["decision_scale"] == "x1.414" and set(o["by_scale"]) == {"x1", "x1.414"}
    assert set(o["by_scale"]["x1.414"]) == {"0", "3"}


def test_check_e_oc_decision_is_taken_at_the_differential_noise_scale(leg):
    """A detector that sees -12 counts at one ring's noise but not at the diluted -8.5 is NOT runnable: the decision scale is x sqrt(2)."""
    t, y, st = leg
    o = E.check_e_oc(t, y, st, {**K, "thr": 18.0}, R.load_config(), n_sim=20, n_report=6)   # thr 18: blk 0 alarms reliably at -12 counts, not at the diluted -8.5
    assert o["by_scale"]["x1"]["0"]["p_pass_at_eligible"] >= 0.9 > o["by_scale"]["x1.414"]["0"]["p_pass_at_eligible"] and o["runnable"] is False


def test_stream_is_a_contiguous_synthetic_stream_with_no_snapshot_gap_structure():
    """Review round 3: the measured snapshots are 13e6 cycles apart; concatenating them made artificial blocks. The stream is generated."""
    t, y, st = _leg(ops=61)
    assert st["b"].size == 61 * len(t) and abs(float(st["b"].mean())) < 0.1
    assert st["v"].size == st["b"].size
    z = st["b"] / np.sqrt(st["v"])
    edge = np.arange(61, z.size, 61)                       # the first op after each readout boundary is not special
    assert abs(float(z[edge].mean())) < 0.1 and 0.9 < float(z.std()) < 1.1


def test_replay_matches_the_rebuilt_detector_reference_block_for_block():
    """The offline replay equals r3_ref.DetectorRef (the software reference of detector_r3.sv) on the same CM-on op stream, both block sizes."""
    from vlsi.r3.host import r3_ref
    rng = np.random.default_rng(11)
    sr2_q, se2_q, k1, c = 303, 361, 10, 100
    k = {"thr": float(k1), "sr2": sr2_q / 256, "se2": se2_q / 256, "var_off": sr2_q / 256 + 2 * se2_q / 256, "em": np.array(r3_ref.EM_Q, float) / 256}
    agree = total = 0
    for blk_sel, nblk in ((0, 11), (3, 88)):
        for d in (0.0, -2.0, -6.0):
            for _ in range(150):
                n_ops = nblk * 40
                t = rng.integers(0, 43, n_ops)
                v = k["sr2"] + k["em"][t] * k["se2"]
                b = np.rint(c + d + rng.normal(0, np.sqrt(v) * 1.2)).astype(int)
                det = r3_ref.DetectorRef(r3_ref.Calib(median=c, mad=1, k1=k1, w=16, n=4, q=3, se2_q=se2_q, sr2_q=sr2_q, con_q=c * 256, blk_sel=blk_sel))
                evs = [det.op(int(x), True, int(tt)) for x, tt in zip(b, t)]
                ref = any(e["both"] for e in evs)
                ref_hits = [bool(e["block_hit"]) for e in evs if e["block"]]
                st = {"b": (b - c).astype(float), "v": v, "op_at": np.array([0, n_ops])}
                mine = E.minute_alarmed(st, k, 0, 1, 0.0, 0.0, nblk)
                hits = E.block_hits(st, k, 0, 1, 0.0, 0.0, nblk)
                assert hits.tolist() == ref_hits, "block-for-block hit sequence differs from DetectorRef"
                agree += ref == mine
                total += 1
    assert agree == total, f"replay disagrees with DetectorRef on {total - agree} of {total} streams"


def test_differential_noise_is_x_sqrt2_with_the_effect_diluted_not_the_calibration():
    """b0_diff noise is sqrt(2) x one ring's; the rebuilt detector calibrates on b0_diff, so the hit statistic is scale-free and the effect is d / sqrt(2)."""
    assert E.effective_effect(-12.0, np.sqrt(2.0)) == pytest.approx(-12.0 / np.sqrt(2.0))
    assert E.effective_effect(-12.0, 1.0) == -12.0

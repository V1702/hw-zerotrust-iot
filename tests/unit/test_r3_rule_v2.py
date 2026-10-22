"""R3 detector rule v2: the offline replay is the RTL rule, and the fit honours the budget."""
import numpy as np

from vlsi.r3.host import rule_v2 as r


def test_vectorised_replay_matches_the_scalar_port():
    rng = np.random.default_rng(7)
    blk = rng.integers(4615, 4636, size=(400, 64))
    for thr in (2, 3, 4, 5, 6, 8):
        a, m = r.replay_blocks(blk, 4625, thr)
        for row, ai, mi in zip(blk, a, m):
            sa, sm = r.replay(row.tolist(), 4625, thr)
            assert (sa if sa is not None else -1) == ai
            assert (sm if sm is not None else -1) == mi


def test_rung2_and_margin_fire_where_the_rtl_would():
    base = [100] * 64
    four = base.copy()
    for i in (5, 6, 7, 8):
        four[i] = 120
    assert r.replay(four, 100, 8) == (8, None)
    one_per_window = base.copy()
    for i in (3, 20, 40):
        one_per_window[i] = 80
    assert r.replay(one_per_window, 100, 8) == (None, 47)
    assert r.replay(base, 100, 8) == (None, None)


def test_fit_meets_the_budget_and_never_goes_below_four_sigma_hat():
    rng = np.random.default_rng(1)
    boots = [{"windows": [{"ok": True, "b0": (4625 + np.rint(rng.normal(b * 0.5, 2.0, 64))).astype(int).tolist()}
                          for _ in range(3000)]} for b in range(3)]
    f = r.fit({"boots": boots})
    last = f["threshold_table"][-1]
    assert last["t"] == f["thr"] and last["lambda_a_per_24h"] <= r.BUDGET and last["lambda_m_per_24h"] <= r.BUDGET
    assert f["thr"] >= 4 * f["sigma_hat"]
    assert all(row["lambda_m_per_24h"] > r.BUDGET or row["lambda_a_per_24h"] > r.BUDGET
               for row in f["threshold_table"][:-1])
    assert f["calib"] == {"median": f["median"], "mad": 1, "k1": f["thr"], "w": 16, "n": 4, "q": 3}
    assert f["detection_power"]["alarm"]["min_shift_lsb"] >= f["thr"] - 4

"""drift_char: the slope half-width against a known answer, AR(1) inflation, the SETTLES probabilities and a failed sysmon read."""
import numpy as np

from vlsi.r3.host import drift_char as C


def test_white_half_width_matches_monte_carlo():
    r = np.random.default_rng(1)
    n, t = 2000, np.linspace(0, 1, 2000)
    s = [np.polyfit(t, r.normal(0, 0.7, n), 1)[0] for _ in range(2000)]
    lo, hi = np.percentile(s, [2.5, 97.5])
    assert abs((hi - lo) / 2 - C.ols_slope_hw(0.7, n, 1.0)) < 0.01 * 6


def test_mbb_sees_autocorrelation_that_block_1_misses():
    """Mutation control: block length 1 on AR(1) noise understates the slope; a long block does not."""
    r = np.random.default_rng(2)
    segs = []
    for _ in range(10):
        e = r.normal(0, 1, 2000)
        x = np.zeros(2000)
        for i in range(1, 2000):
            x[i] = 0.8 * x[i - 1] + e[i]
        segs.append(x)
    hw1 = C.mbb_slope_hw(segs, 4000, 1.0, 1, r, n_sim=300)
    hw256 = C.mbb_slope_hw(segs, 4000, 1.0, 256, r, n_sim=300)
    assert hw256 > 2 * hw1
    assert 0.7 < C.lag1(segs) < 0.9


def test_detrend_removes_the_transient_only():
    r = np.random.default_rng(3)
    noise = r.normal(0, 1, 500)
    x = noise + 5 - 0.02 * np.arange(500) + 1e-5 * np.arange(500) ** 2
    assert abs(C.detrend(x).std() - noise.std()) < 0.02


def test_mode_power_takes_noise_at_the_true_window_spacing():
    """Regression: CM-off windows are 0.1 s apart here, read every 0.4 s. Treating them as 0.4 s apart keeps
    the 0.1 s correlation (lag-1 0.9, not 0.9^4 = 0.66) and claims four times the contiguous span."""
    r = np.random.default_rng(4)
    segs = []
    for _ in range(6):
        e = r.normal(0, 1, 6000)
        x = np.zeros(6000)
        for i in range(1, 6000):
            x[i] = 0.9 * x[i - 1] + e[i]
        segs.append(x)
    m = C.mode_power(segs, 0.1, 0.4, (1, 16), r, n_sim=50)
    assert 0.6 < m["lag1"] < 0.72
    assert abs(m["longest_contiguous_s_measured"] - 600.0) < 1e-6


def test_settle_probabilities_separate_zero_from_point_two():
    p = C.settle_probs(0.05)
    assert p["0.0"] > 0.95 and p["0.2"] < 0.05
    wide = C.settle_probs(0.21)                       # a half-width above 0.2 can never have its CI inside +-0.2
    assert wide["0.0"] == 0.0


def test_spread_bound_detects_a_planted_step():
    assert C.spread_null(0.005) < 0.01 and C.spread_null(0.005, 0.06) > 0.99
    assert C.spread_null(0.05, 0.0) > 0.1             # mutation control: an imprecise delta would false-alarm


def test_env_read_records_a_failed_read_as_a_gap():
    class Bad:
        def read(self):
            raise TimeoutError("sysmon: no reply")
    x = C.env_read(Bad())
    assert x["temp_c"] is None and "TimeoutError" in x["error"]

    class Good:
        def read(self):
            return 1.0, 31.5, 0.998
    assert C.env_read(Good())["temp_c"] == 31.5


def test_readout_reads_sysmon_after_the_workload_stops(monkeypatch):
    log = []
    monkeypatch.setattr(C.D, "burst", lambda b, s: log.append("burst") or {"w": 1})

    class Sm:
        def read(self):
            log.append("sysmon")
            return 1.0, 31.5, 0.998
    r = C.readout(None, Sm(), 0.25)
    assert log == ["burst", "sysmon"]             # mutation control: a read during the burst would log first
    assert r["window"] == {"w": 1} and r["env"]["temp_c"] == 31.5

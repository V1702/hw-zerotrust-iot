"""check_d_t_drift: the model comparison picks the generating model, with mutation controls."""
import numpy as np

from vlsi.r3.host import check_d_t_drift as A

EM = {str(t): 2 + 26 * (1 - np.exp(-t / 14)) for t in range(43)}  # concave like the real E[m|T]


def data(kind, seed=1, n=20000, groups=12):
    r = np.random.default_rng(seed)
    t = r.integers(0, 43, n)
    g = r.integers(0, groups, n)
    em = np.array([EM[str(x)] for x in t])
    mean = {"M0": 0 * em, "M1": 0.06 * t, "M2": 0.1 * em}[kind]
    return mean + r.normal(0, 3, groups)[g] * 0.1 + r.normal(0, 3, n), t, g


def test_picks_generating_model_and_recovers_slope():
    y, t, g = data("M2")
    f = A.compare_models(y, t, g, EM, within=True, n_boot=200)
    assert f["delta_aic"]["M2_minus_M1"] < 0 and f["delta_aic"]["M2_minus_M0"] < -10
    assert f["M2"]["slope_ci95"][0] < 0.1 < f["M2"]["slope_ci95"][1]
    y, t, g = data("M1")
    f = A.compare_models(y, t, g, EM, within=True, n_boot=200)
    assert f["delta_aic"]["M2_minus_M1"] > 0 and f["M1"]["slope_ci95"][0] < 0.06 < f["M1"]["slope_ci95"][1]


def test_mutation_controls_flat_and_shuffled_t_favour_m0():
    y, t, g = data("M0")
    f = A.compare_models(y, t, g, EM, within=True, n_boot=200)
    assert f["delta_aic"]["M1_minus_M0"] > -2 and f["delta_aic"]["M2_minus_M0"] > -2
    y, t, g = data("M2")
    f = A.compare_models(y, np.random.default_rng(2).permutation(t), g, EM, within=True, n_boot=200)
    assert f["delta_aic"]["M2_minus_M0"] > -2


def test_sums_match_direct_fit_and_ic_counts_parameters():
    y, t, g = data("M1", n=2000)
    x = t.astype(float)
    b, a, rss = A.fit_sums(A.group_sums(y, x, np.ones_like(y), g), False)
    p = np.polyfit(x, y, 1)
    assert abs(b - p[0]) < 1e-9 and abs(a - p[1]) < 1e-9 and abs(rss - ((y - np.polyval(p, x)) ** 2).sum()) < 1e-6
    bw, _, rw = A.fit_sums(A.group_sums(y, x, np.ones_like(y), g), True)
    dm = lambda v: v - np.array([v[g == k].mean() for k in g])
    assert abs(bw - dm(x) @ dm(y) / (dm(x) @ dm(x))) < 1e-9
    assert A.ic(rss, 2000, 3)["aic"] - A.ic(rss, 2000, 2)["aic"] == 2


def test_bin_residuals_generating_model_is_flat_and_m0_is_not():
    y, t, g = data("M2", n=60000)
    w = A.bin_residuals(y, t, g, EM)["worst"]
    assert w["M2"] < 0.1 < w["M0"]


def test_trend_models_tell_decay_from_line():
    t = np.linspace(0, 3, 90)
    r = np.random.default_rng(3).normal(0, 0.02, 90)
    d = A.trend_models(t, 5 + 2 * np.exp(-t / 0.5) + r, n_boot=30)
    assert d["exponential_bic"] < d["linear_bic"] - 10 and 0.3 < d["exp_tau_h"] < 0.8
    s = A.trend_models(t, 5 - 0.5 * t + r, n_boot=30)
    assert s["linear_bic"] < s["constant_bic"] and s["exponential_bic"] > s["linear_bic"] - 2
    assert abs(s["linear_per_hour"] + 0.5) < 0.02

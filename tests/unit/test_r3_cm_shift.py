"""cm_shift known answers: synthetic AR(1) data with a planted mean / shift; the widest block-bootstrap
CI must cover the planted value (and is wider than the iid one under autocorrelation)."""
import json

import numpy as np

from vlsi.r3.host import cm_shift, rule_v2


def ar1(rng, n, phi, sd, mean):
    e = rng.normal(0, sd * np.sqrt(1 - phi ** 2), n)
    x = np.empty(n)
    x[0] = rng.normal(0, sd)
    for i in range(1, n):
        x[i] = phi * x[i - 1] + e[i]
    return x + mean


def test_mean_ci_covers_the_planted_mean_under_autocorrelation():
    rng = np.random.default_rng(11)
    x = ar1(rng, 8192, 0.5, 5.7, 4630.25)
    r = cm_shift.mean_ci(x, np.random.default_rng(1), n_boot=800)
    assert r["ci95"][0] <= 4630.25 <= r["ci95"][1]
    w = {k: v[1] - v[0] for k, v in r["ci95_by_block"].items()}
    assert w["256"] > 1.2 * w["1"]                  # the iid CI understates autocorrelated spread
    assert r["half_width"] == (r["ci95"][1] - r["ci95"][0]) / 2


def test_block_boot_covers_the_planted_shift():
    rng = np.random.default_rng(12)
    off = ar1(rng, 4096, 0.25, 2.0, 4631.0)
    on = ar1(rng, 8192, 0.0, 5.7, 4630.2)
    lo, hi = cm_shift.block_boot(off, on, 64, np.random.default_rng(2))
    assert lo <= -0.8 <= hi and hi < 0


def test_con_fit_bounds():
    rng = np.random.default_rng(13)
    t = rng.integers(3, 41, 40000)
    flat = [{"b0": float(b), "t": int(ti)} for b, ti in zip(rng.normal(4630, 5.7, len(t)), t)]
    f = rule_v2.con_fit(flat)
    assert abs(f["c_on"] - 4630) < 0.1 and f["residual_ok"] and f["half_width_ok"]
    assert f["con_q"] == round(256 * f["c_on"])
    # a planted T-dependent shift (+1 count for T >= 27) breaks the +-0.5 residual bound
    tilted = [{"b0": o["b0"] + (1.0 if o["t"] >= 27 else -0.3), "t": o["t"]} for o in flat]
    assert not rule_v2.con_fit(tilted)["residual_ok"]
    # too few ops: the 0.15-count half-width is not met
    assert not rule_v2.con_fit(flat[:4000])["half_width_ok"]


def test_power_check_no_c_on_shift_comes_from_the_committed_calibration(monkeypatch):
    from vlsi.r3.host import cm_check_c as C
    seen, real = [], C.rates
    monkeypatch.setattr(C, "rates", lambda *a, **k: (seen.append(k.get("shift_on", 0.0)), real(*a, **k, n_mc=2000))[1])
    cfg = json.loads(C.CFG_PATH.read_text())
    cal = dict(cfg["power_check"]["stand_in_calibration"], median=4622, con_q=1182246)   # c_on 4618.1484
    out = C.power_check(cal, cfg, n_runs=5)
    assert out["no_c_on"]["shift_source"] == "calibration" and abs(out["no_c_on"]["shift_counts"] + 3.8515625) < 1e-9
    assert -3.8515625 in seen
    out = C.power_check(cfg["power_check"]["stand_in_calibration"], cfg, n_runs=5)      # no c_on yet: stand-in
    assert out["no_c_on"]["shift_counts"] == cfg["power_check"]["no_c_on_shift_counts"]

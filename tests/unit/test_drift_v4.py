"""drift_v4: the L-08 temperature-conditioned drift slope judge and its OC (C-09, #30).
Each refusal is shown firing, its accepts-good pair passes, and the temperature regressor can be switched off alone."""
import json
from pathlib import Path

import numpy as np
import pytest

from vlsi.r3.host import drift_oc
from vlsi.r3.host import drift_v4 as D

REPO = Path(__file__).resolve().parents[2]
SHA = "a" * 64


def _cfg(**over):
    cfg = json.loads((REPO / "config" / "r3_drift_legs_v4.json").read_text(encoding="utf-8"))
    cfg["readout_period_s"] = 36.0                       # 150 readouts in a 90-min window: fast tests, same rule
    for g in cfg["legs"].values():                       # the judge's mechanics are tested on a 4 h / 90 min leg; test_v4_config_registers_D10 pins the registered numbers
        g.update(duration_h=4.0, window_min=90)
    cfg.update(over)
    return cfg


def _series(slope=0.0, k=0.42, noise=0.1, hours=4.0, period_s=36.0, seed=1, ramp=2.0):
    """A leg: y = k*T + slope*t + noise, T a curved 90-min warm-up so T and t are correlated but not collinear."""
    rng = np.random.default_rng(seed)
    n = int(hours * 3600 / period_s)
    t = np.arange(1, n + 1) * period_s / 3600
    x = np.clip((t - (hours - 1.5)) / 1.5, 0, None)
    T = 40.0 + ramp * x ** 2 + rng.normal(0, 0.02, n)
    y = k * T + slope * t + rng.normal(0, noise, n)
    return {"t_h": t, "y": y, "temp_c": T}


def test_conditioned_slope_removes_temperature():
    s = _series(slope=0.0, noise=0.05, period_s=3.6, seed=3)
    out = D.conditioned_slope(s["t_h"], s["y"], s["temp_c"], 90)
    assert abs(out["raw_slope"]) > 0.3 and abs(out["slope"]) < 0.05
    assert out["k"] == pytest.approx(0.42, abs=0.05)


def test_conditioned_slope_keeps_real_drift():
    s = _series(slope=0.2, noise=0.05, period_s=3.6, seed=4)
    out = D.conditioned_slope(s["t_h"], s["y"], s["temp_c"], 90)
    assert out["slope"] == pytest.approx(0.2, abs=0.05)


def test_conditioned_slope_matches_lstsq():
    s = _series(slope=0.13, noise=0.3, seed=5)
    w = s["t_h"] > s["t_h"][-1] - 1.5
    X = np.column_stack([np.ones(w.sum()), s["temp_c"][w], s["t_h"][w]])
    ref = np.linalg.lstsq(X, s["y"][w], rcond=None)[0]
    out = D.conditioned_slope(s["t_h"], s["y"], s["temp_c"], 90)
    assert out["slope"] == pytest.approx(ref[2]) and out["k"] == pytest.approx(ref[1])


def test_collinear_temperature_is_not_evaluable():
    s = _series()
    T = 40.0 + 3.0 * s["t_h"]                                       # T exactly linear in t: k and slope cannot be separated
    out = D.conditioned_slope(s["t_h"], s["y"], T, 90)
    assert not np.isfinite(out["slope"])
    assert D.judge_leg({"t_h": s["t_h"], "y": s["y"], "temp_c": T}, _cfg(), "1")["verdict"] == "INCONCLUSIVE"


def test_leg_boundary():
    s = _series(slope=0.10, noise=0.0, k=0.0, seed=6)
    s["temp_c"] = 40.0 + np.random.default_rng(9).normal(0, 0.3, s["t_h"].size)    # T independent of t
    assert D.judge_leg(s, _cfg(), "1")["verdict"] == "PASS"                         # |slope| = 0.10 exactly
    s = _series(slope=0.1001, noise=0.0, k=0.0, seed=6)
    s["temp_c"] = 40.0 + np.random.default_rng(9).normal(0, 0.3, s["t_h"].size)
    assert D.judge_leg(s, _cfg(), "1")["verdict"] == "FAIL"
    s = _series(slope=-0.1001, noise=0.0, k=0.0, seed=6)
    s["temp_c"] = 40.0 + np.random.default_rng(9).normal(0, 0.3, s["t_h"].size)
    assert D.judge_leg(s, _cfg(), "1")["verdict"] == "FAIL"                         # both signs


def _drop(s, frac, seed=2):
    """Remove frac of the readouts that fall in the final 90-min window."""
    rng = np.random.default_rng(seed)
    last = np.flatnonzero(s["t_h"] > s["t_h"][-1] - 1.5)
    gone = rng.choice(last, size=int(round(frac * last.size)), replace=False)
    keep = np.setdiff1d(np.arange(s["t_h"].size), gone)
    return {k: v[keep] for k, v in s.items()}


def test_leg_low_coverage_inconclusive():
    s = _series(slope=0.0, noise=0.1, seed=7)
    assert D.judge_leg(_drop(s, 0.10), _cfg(), "1")["verdict"] == "PASS"            # coverage 0.90: the bar is inclusive
    out = D.judge_leg(_drop(s, 0.11), _cfg(), "1")
    assert out["verdict"] == "INCONCLUSIVE" and out["coverage"] < 0.9               # even with slope 0 (Review Focus 1)


def test_leg_nan_temperature_reduces_coverage():
    s = _series(slope=0.0, noise=0.1, seed=7)
    last = np.flatnonzero(s["t_h"] > s["t_h"][-1] - 1.5)
    s["temp_c"][last[: int(0.15 * last.size)]] = np.nan                              # a dropped XADC read is a missing readout
    out = D.judge_leg(s, _cfg(), "1")
    assert out["verdict"] == "INCONCLUSIVE" and out["coverage"] == pytest.approx(0.85, abs=0.01)


def test_leg_short_leg_is_inconclusive():
    s = _series(slope=0.0, hours=3.0, seed=7)                                       # the leg stopped an hour early
    assert D.judge_leg(s, _cfg(), "1")["verdict"] == "INCONCLUSIVE"


def test_temperature_guard_off_mutation(monkeypatch):
    s = _series(slope=0.0, noise=0.05, period_s=3.6, seed=3)
    cfg = _cfg(readout_period_s=3.6)
    assert D.judge_leg(s, cfg, "1")["verdict"] == "PASS"
    monkeypatch.setattr(D, "TEMP_REGRESSOR", False)                                  # only the T term is off
    out = D.judge_leg(s, cfg, "1")
    assert out["verdict"] == "FAIL" and abs(out["slope"]) > 0.3


def test_v4_config_copies_v3_rule():
    v3 = json.loads((REPO / "config" / "r3_drift_legs_v3.json").read_text(encoding="utf-8"))
    v4 = json.loads((REPO / "config" / "r3_drift_legs_v4.json").read_text(encoding="utf-8"))
    for k in ("settle", "coverage_min"):
        assert v4[k] == v3[k]
    for leg in ("1", "2"):                                                           # D-10 changes the duration and window only
        assert {k: v for k, v in v4["legs"][leg].items() if k not in ("duration_h", "window_min")} == {k: v for k, v in v3["legs"][leg].items() if k not in ("duration_h", "window_min")}
    assert v4["version"] == 4 and v4["supersedes"].startswith("config/r3_drift_legs_v3.json")
    assert v4["signal"] == "b0_diff" and v4["temperature"] == "xadc" and v4["gated_stat"] == "t_conditioned_slope"
    assert v4["status"].startswith("DRAFT")
    allowed = {"version", "status", "legs", "supersedes", "amendment", "prereg", "tier", "harness", "bitstream_sha256", "smoke",
               "signal", "temperature", "gated_stat", "readout_period_s"}
    changed = {k for k in set(v3) | set(v4) if v3.get(k) != v4.get(k)}
    assert changed <= allowed, changed - allowed
    assert "6698a72d" not in json.dumps({k: v for k, v in v4.items() if k != "supersedes"})


def test_load_config_refuses_pending(tmp_path):
    good = D.load_config()
    assert good["gated_stat"] == "t_conditioned_slope"
    p = tmp_path / "c.json"
    p.write_text(json.dumps(dict(good, bitstream_sha256="PENDING-L-06")), encoding="utf-8")
    with pytest.raises(D.DriftV4ConfigError):
        D.load_config(p)
    p.write_text(json.dumps(dict(good, gated_stat="raw_slope")), encoding="utf-8")
    with pytest.raises(D.DriftV4ConfigError):
        D.load_config(p)


def _gens(sd, phi, rng):
    return {"ar1": lambda n, b: drift_oc.ar1_series(phi, sd, n, b, rng)}


def test_drift_v4_oc_plumbing_and_runnable_on_quiet_noise():
    cfg = _cfg(readout_period_s=0.401)
    rng = np.random.default_rng(11)
    o = D.drift_v4_oc(_gens(0.3, 0.3, rng), {"sd_c": 0.3, "tau_min": 30.0, "lsb_c": 0.123}, cfg, rng, n_sim=250)
    assert set(o["by_noise_model"]) == {"ar1"}
    m = o["by_noise_model"]["ar1"]
    assert m["p_pass_true_0"] >= 0.90 and m["p_pass_true_0.2"] <= 0.05 and o["runnable"] is True


def test_drift_v4_oc_not_runnable_on_loud_noise():
    cfg = _cfg(readout_period_s=0.401)
    rng = np.random.default_rng(12)
    o = D.drift_v4_oc(_gens(8.0, 0.5, rng), {"sd_c": 0.3, "tau_min": 30.0, "lsb_c": 0.123}, cfg, rng, n_sim=250)
    assert o["runnable"] is False                                                    # a gate that cannot reasonably pass says so


def test_drift_v4_oc_reports_raw_slope_pass_rate_with_temperature_leak():
    cfg = _cfg(readout_period_s=0.401)
    rng = np.random.default_rng(13)
    o = D.drift_v4_oc(_gens(0.3, 0.3, rng), {"sd_c": 1.0, "tau_min": 60.0, "lsb_c": 0.123}, cfg, rng, n_sim=250)
    m = o["by_noise_model"]["ar1"]
    assert m["raw_p_pass_true_0"] < m["p_pass_true_0"]                               # the raw slope would have failed on T wander


# ------------------------------------------------------------------ review of PR 106
def test_repeated_timestamps_do_not_inflate_coverage():
    s = _series(slope=0.0, noise=0.05, seed=8)
    assert D.judge_leg(s, _cfg(), "1")["verdict"] == "PASS"                                      # accepts-good
    keep = np.isin(np.arange(s["t_h"].size), np.arange(s["t_h"].size - 4, s["t_h"].size))        # 4 distinct last readouts
    idx = np.flatnonzero(keep)
    rep = np.tile(idx, 40)
    dup = {k: np.asarray(v)[rep] for k, v in s.items()}
    out = D.judge_leg(dup, _cfg(), "1")
    assert out["verdict"] == "INCONCLUSIVE" and out["coverage"] < 0.9


def test_v4_config_registers_D10():
    v4 = json.loads((REPO / "config" / "r3_drift_legs_v4.json").read_text(encoding="utf-8"))
    assert all(g["duration_h"] == 5.0 and g["window_min"] == 120 for g in v4["legs"].values()) and v4["settle"] == 0.1
    assert 120 in drift_oc.WINDOWS_MIN and 5.0 in drift_oc.LEGS_H                    # inside the RC-R3-3 candidate set


# ------------------------------------------------------------------ review round 2: D-14 the full leg verdict (smoke, delta spread, slope)
def _delta_stats(noise_sd, n=1500, seed=0, delta=0.1, k=5):
    """Check-D-like windows: (sxx, sxy, syy, n) with z = delta*x + noise."""
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        x = rng.normal(0, 1, k)
        x -= x.mean()
        z = delta * x + rng.normal(0, noise_sd, k)
        z -= z.mean()
        out.append((x @ x, x @ z, z @ z, k))
    return np.array(out)


def _joint(stats, sd=0.3, n_sim=300, leg="1", **cfg_over):
    cfg = _cfg(readout_period_s=0.401, **cfg_over)
    rng = np.random.default_rng(21)
    return D.joint_leg_oc(_gens(sd, 0.3, rng), {"sd_c": 0.3, "tau_min": 30.0, "lsb_c": 0.123}, cfg, rng, n_sim, stats, leg, nw_hour=400)


def test_joint_leg_oc_quiet_is_runnable_and_catches_the_delta_step():
    o = _joint(_delta_stats(0.05))
    m = o["by_noise_model"]["ar1"]
    assert m["p_leg_pass_flat"] >= 0.95 and m["p_leg_pass_slope_0.2"] <= 0.05 and m["p_step_caught"] >= 0.95 and o["runnable"] is True


def test_joint_leg_oc_a_noisy_delta_alone_fails_the_leg():
    o = _joint(_delta_stats(6.0))
    assert o["by_noise_model"]["ar1"]["p_stable"] < 0.95 and o["runnable"] is False        # the slope part is quiet; the delta part decides


def test_joint_leg_oc_leg2_has_no_delta_component():
    o = _joint(None, leg="2")
    m = o["by_noise_model"]["ar1"]
    assert m["p_stable"] == 1.0 and o["delta_component"] is False and o["runnable"] is True


def test_joint_leg_oc_scaled_delta_noise_is_harsher():
    st = _delta_stats(0.3)
    a, b = _joint(st)["by_noise_model"]["ar1"]["p_stable"], _joint(D.scale_delta_stats(st, 3.0))["by_noise_model"]["ar1"]["p_stable"]
    assert b <= a


def _smoke(**o):
    return {"live_guard": True, "n_readouts": 800, "duration_s": 300.0, "cadence_s": 0.40, "b0": [1.0, 2.0], "bad_ops": 0, **o}


def test_judge_smoke_good_and_each_rule_alone():
    cfg = _cfg(smoke={"duration_s": 300, "min_readouts": 673, "b0_range": [0.0, 3.0], "max_cadence_s": 0.446})
    assert D.judge_smoke(_smoke(), cfg)["verdict"] == "PASS"                                 # accepts-good
    for bad in ({"live_guard": False}, {"n_readouts": 600}, {"duration_s": 250.0}, {"cadence_s": 0.5}, {"b0": [1.0, 9.0]}, {"bad_ops": 2}):
        assert D.judge_smoke(_smoke(**bad), cfg)["verdict"] == "FAIL", bad


def test_judge_smoke_refuses_a_pending_range():
    out = D.judge_smoke(_smoke(), _cfg())                                                    # the registered config still has b0_range PENDING
    assert out["verdict"] == "FAIL" and "PENDING" in out["reason"]


def test_judge_smoke_refuses_non_finite_or_non_numeric_evidence_field_by_field():
    """Review round 3: NaN duration/cadence made both comparisons false, so the smoke passed."""
    cfg = _cfg(smoke={"duration_s": 300, "min_readouts": 673, "b0_range": [0.0, 3.0], "max_cadence_s": 0.446})
    assert D.judge_smoke(_smoke(), cfg)["verdict"] == "PASS"
    for field, vals in (("duration_s", (float("nan"), float("inf"), True, "300")), ("cadence_s", (float("nan"), float("inf"), -1.0, True)),
                        ("n_readouts", (True, 800.0)), ("b0", ([float("nan"), 2.0], [1.0, float("nan")]))):
        for v in vals:
            assert D.judge_smoke(_smoke(**{field: v}), cfg)["verdict"] == "FAIL", (field, v)

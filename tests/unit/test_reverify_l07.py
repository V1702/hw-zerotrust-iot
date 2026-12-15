"""reverify_l07: config loader and judges for the L-07 re-verification checks (C-09, #30).
Every refusal is shown refusing, and its accepts-good pair passes. Guards are module helpers so each can be switched off alone."""
import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from vlsi.r3.host import reverify_l07 as R

REPO = Path(__file__).resolve().parents[2]
GOOD = "a" * 64
SHA = {"bitstream_sha256": R.load_config()["bitstream_sha256"]}       # every record names its bitstream
ENROL = {"bitstream_sha256": R.load_config()["enrol_bitstream_sha256"]}


def _cfg(tmp_path, **over):
    cfg = json.loads((REPO / "config" / "r3_reverify_l07.json").read_text(encoding="utf-8"))
    cfg["bitstream_sha256"] = over.pop("bitstream_sha256", GOOD)
    cfg["enrol_bitstream_sha256"] = over.pop("enrol_bitstream_sha256", "b" * 64)
    for k, v in over.items():
        if v is None:
            cfg.pop(k)
        else:
            cfg[k] = v
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p


# ------------------------------------------------------------------ Task 2: config and loader
def test_pending_bitstream_refuses(tmp_path):
    with pytest.raises(R.ReverifyConfigError):
        R.load_config(_cfg(tmp_path, bitstream_sha256="PENDING-L-06"))


def test_pending_enrol_bitstream_refuses(tmp_path):
    with pytest.raises(R.ReverifyConfigError):
        R.load_config(_cfg(tmp_path, enrol_bitstream_sha256="PENDING-L-06"))


def test_short_or_non_hex_bitstream_refuses(tmp_path):
    for bad in ("a" * 63, "g" * 64, "A" * 64, None):
        with pytest.raises(R.ReverifyConfigError):
            R.load_config(_cfg(tmp_path, bitstream_sha256=bad))


def test_good_config_loads(tmp_path):
    cfg = R.load_config(_cfg(tmp_path))
    assert set(R.CHECKS) <= cfg.keys()


def test_missing_check_refuses(tmp_path):
    with pytest.raises(R.ReverifyConfigError):
        R.load_config(_cfg(tmp_path, check_e=None))


def test_record_bitstream_mismatch_refuses(tmp_path):
    cfg = R.load_config(_cfg(tmp_path))
    with pytest.raises(R.ReverifyConfigError):
        R.require_bitstream(cfg, "b" * 64)
    R.require_bitstream(cfg, GOOD)                      # accepts-good pair


def test_record_bitstream_enrol_variant(tmp_path):
    cfg = R.load_config(_cfg(tmp_path))
    R.require_bitstream(cfg, "b" * 64, variant="enrol")
    with pytest.raises(R.ReverifyConfigError):
        R.require_bitstream(cfg, GOOD, variant="enrol")
    with pytest.raises(R.ReverifyConfigError):
        R.require_bitstream(cfg, GOOD, variant="keyleak")      # keyleak is never judged here


def test_committed_config_is_draft_and_pinned():
    cfg = json.loads((REPO / "config" / "r3_reverify_l07.json").read_text(encoding="utf-8"))
    assert cfg["status"] == "DRAFT"
    assert cfg["bitstream_sha256"] == "90aae4d388bdf94a74f020ad53a829c7c29cbd5316b004e05a4c6d5c1fe59c4a"
    assert cfg["enrol_bitstream_sha256"] == "5f547b33789fca19ec3f7592f3f29e91725bef12617f7b1f021353b335dffe4f"
    assert cfg["board_serial"] == "210292B578F2A"
    assert set(R.CHECKS) <= cfg.keys()


# ------------------------------------------------------------------ Task 3: deterministic judges
def _lock():
    return _full_lock()


def test_ring_lock_pass_and_moved_lut_fails():
    lock = _lock()
    assert R.judge_ring_lock(lock, copy.deepcopy(lock))["verdict"] == "PASS"
    routed = copy.deepcopy(lock)
    routed["u_ref"]["luts"] = ["SLICE_X9Y9/A6LUT"]
    out = R.judge_ring_lock(lock, routed)
    assert out["verdict"] == "FAIL" and out["moved"] == ["u_ref"]


def test_ring_lock_missing_ref_ring_fails():
    lock = _lock()
    routed = copy.deepcopy(lock)
    del routed["u_ref"]
    out = R.judge_ring_lock(lock, routed)
    assert out["verdict"] == "FAIL" and out["missing"] == ["u_ref"]


def test_ring_lock_needs_the_17th_ring_in_the_lock_itself():
    lock = _lock()
    del lock["u_ref"]
    assert R.judge_ring_lock(lock, copy.deepcopy(lock))["verdict"] == "FAIL"      # a 16-ring lock is not the registered lock


def test_ring_lock_unlocked_extra_ring_fails():
    lock = _lock()
    routed = copy.deepcopy(lock)
    routed["r_new"] = routed["0"]
    assert R.judge_ring_lock(lock, routed)["verdict"] == "FAIL"


def _good_fc():
    return [r | SHA for r in [
        {"rule": "uncal_refused", "ack": "REFUSED", "ack_mac_ok": True, "state": "QUARANTINED", "out_open": 0, "ct_released_delta": 0},
        {"rule": "no_con", "ack": "EXECUTED", "state": "DEGRADED", "cm_bit": 1, "calibrated": 1, "out_open": 0, "ct_released_delta": 0, "ops": 100},
        {"rule": "unlocked_calib_refused", "ack": "REFUSED", "ack_mac_ok": True, "calibrated": 0, "out_open": 0, "pn_lock": 1},
    ]]


def test_fail_closed_good_passes():
    out = R.judge_fail_closed(_good_fc())
    assert out["verdict"] == "PASS" and all(out["rules"].values())


@pytest.mark.parametrize("rule,field,bad", [
    ("uncal_refused", "out_open", 1),
    ("no_con", "ct_released_delta", 5),
    ("unlocked_calib_refused", "ack", "EXECUTED"),
])
def test_fail_closed_each_rule_fails_alone(rule, field, bad):
    recs = _good_fc()
    next(r for r in recs if r["rule"] == rule)[field] = bad
    out = R.judge_fail_closed(recs)
    assert out["verdict"] == "FAIL"
    assert [k for k, v in out["rules"].items() if not v] == [rule]            # the other rules stay True


@pytest.mark.parametrize("field,bad", [("ack_mac_ok", False), ("calibrated", 1), ("out_open", 1), ("pn_lock", 2), ("pn_lock", True), ("pn_lock", None)])
def test_unlocked_rule_each_term_fails_alone(field, bad):
    recs = _good_fc()
    next(r for r in recs if r["rule"] == "unlocked_calib_refused")[field] = bad
    assert R.judge_fail_closed(recs)["rules"]["unlocked_calib_refused"] is False


def test_unlocked_rule_accepts_both_pn_lock_values():
    for lock in (0, 1):
        recs = _good_fc()
        next(r for r in recs if r["rule"] == "unlocked_calib_refused")["pn_lock"] = lock
        assert R.judge_fail_closed(recs)["verdict"] == "PASS"


def test_xadc_counter_wraps_and_is_judged_modulo_2_16(cfg):
    p = [(a, b, (65000 + 40000 * i) % 65536) for i, (a, b, _) in enumerate(_xadc_pairs(0.0))]     # backwards on every other read
    assert R.judge_xadc(p, cfg)["verdict"] == "PASS"
    p[50] = (p[50][0], p[50][1], p[49][2] + 65536)                                              # unchanged mod 2^16: stale
    assert R.judge_xadc(p, cfg)["stale"] == [50]


def test_fail_closed_missing_rule_record_fails():
    recs = [r for r in _good_fc() if r["rule"] != "no_con"]
    out = R.judge_fail_closed(recs)
    assert out["verdict"] == "FAIL" and out["rules"]["no_con"] is False


@pytest.mark.parametrize("rule,field,bad", [
    ("uncal_refused", "out_open", 1),
    ("no_con", "ct_released_delta", 5),
    ("unlocked_calib_refused", "ack", "EXECUTED"),
])
def test_fail_closed_per_rule_guard_off_mutation(monkeypatch, rule, field, bad):
    recs = _good_fc()
    next(r for r in recs if r["rule"] == rule)[field] = bad
    monkeypatch.setitem(R.FAIL_CLOSED_RULES, rule, lambda r: True)               # only this rule's guard is off
    assert R.judge_fail_closed(recs)["verdict"] == "PASS"


def _prog(i, **over):
    p = {"programming": i, **SHA, "out_open_before_calib": 0, "pn_lock": 1, "stale_calib_refused": True, "fresh_calib_trusted": True, "pnonce": 0x1000 + i}
    p.update(over)
    return p


def test_recal_24_of_24_pass_boundary():
    assert R.judge_recal([_prog(i) for i in range(24)], 24)["verdict"] == "PASS"
    assert R.judge_recal([_prog(i) for i in range(23)], 24)["verdict"] == "FAIL"                  # short run (Review Focus 1)
    bad = [_prog(i) for i in range(24)]
    bad[7]["stale_calib_refused"] = False
    assert R.judge_recal(bad, 24)["verdict"] == "FAIL"


def test_recal_open_before_calib_fails():
    progs = [_prog(i) for i in range(24)]
    progs[3]["out_open_before_calib"] = 1
    out = R.judge_recal(progs, 24)
    assert out["verdict"] == "FAIL" and out["bad"] == [3]


@pytest.mark.parametrize("rule,field,bad", [
    ("closed_before_calib", "out_open_before_calib", 1),
    ("nonce_locked", "pn_lock", 0),
    ("stale_refused", "stale_calib_refused", False),
    ("fresh_trusted", "fresh_calib_trusted", False),
])
def test_recal_per_rule_guard_off_mutation(monkeypatch, rule, field, bad):
    progs = [_prog(i) for i in range(24)]
    progs[0][field] = bad
    assert R.judge_recal(progs, 24)["verdict"] == "FAIL"
    monkeypatch.setitem(R.RECAL_RULES, rule, lambda p: True)
    assert R.judge_recal(progs, 24)["verdict"] == "PASS"


def test_nonce_distinct_pass():
    assert R.judge_nonce([_prog(i) for i in range(24)], 24)["verdict"] == "PASS"


def test_nonce_duplicate_fails():
    progs = [_prog(i) for i in range(24)]
    progs[5]["pnonce"] = progs[2]["pnonce"]
    out = R.judge_nonce(progs, 24)
    assert out["verdict"] == "FAIL" and out["duplicates"] == [progs[2]["pnonce"]]


def test_nonce_zero_fails():
    progs = [_prog(i) for i in range(24)]
    progs[1]["pnonce"] = 0
    assert R.judge_nonce(progs, 24)["verdict"] == "FAIL"


def test_nonce_none_is_fail():                                     # Review Focus 3: a missing read counts as failed, never skipped
    progs = [_prog(i) for i in range(24)]
    progs[1]["pnonce"] = None
    out = R.judge_nonce(progs, 24)
    assert out["verdict"] == "FAIL" and out["bad"] == [1]


def test_nonce_short_run_fails():
    assert R.judge_nonce([_prog(i) for i in range(23)], 24)["verdict"] == "FAIL"


def test_nonce_guard_off_mutation(monkeypatch):
    progs = [_prog(i) for i in range(24)]
    progs[5]["pnonce"] = progs[2]["pnonce"]
    assert R.judge_nonce(progs, 24)["verdict"] == "FAIL"
    monkeypatch.setattr(R, "_distinct", lambda xs: True)             # the guard does the work: with it off the duplicate passes
    assert R.judge_nonce(progs, 24)["verdict"] == "PASS"
    monkeypatch.undo()
    progs[1]["pnonce"] = 0
    monkeypatch.setattr(R, "_nonzero", lambda x: True)
    assert R.judge_nonce([_prog(i, pnonce=0 if i == 1 else 0x2000 + i) for i in range(24)], 24)["verdict"] == "PASS"


def test_puf_enrol_all_three_must_hold():
    good = {"enrolled": True, "helper_written": True, "key_nonzero": True, **ENROL}
    assert R.judge_puf_enrol(good)["verdict"] == "PASS"
    for k in ("enrolled", "helper_written", "key_nonzero"):
        assert R.judge_puf_enrol({**good, k: False})["verdict"] == "FAIL"
    assert R.judge_puf_enrol({"enrolled": True, **ENROL})["verdict"] == "FAIL"           # a missing field is a failure


# ------------------------------------------------------------------ Task 4: statistical judges and OC

@pytest.fixture()
def cfg(tmp_path):
    return R.load_config(_cfg(tmp_path))


def test_puf_20_of_20_boundary():
    good = [{"boot": i, **SHA, "key_is_zero": 0, "ack_mac_ok": True} for i in range(20)]
    assert R.judge_puf(good, 20)["verdict"] == "PASS"
    assert R.judge_puf(good[:19] + [{**good[19], "ack_mac_ok": False}], 20)["verdict"] == "FAIL"
    assert R.judge_puf(good[:19], 20)["verdict"] == "FAIL"                                          # short run
    assert R.judge_puf(good[:19] + [{**good[19], "key_is_zero": 1}], 20)["verdict"] == "FAIL"
    assert R.judge_puf(good[:19] + [{"boot": 19, **SHA, "ack_mac_ok": True}], 20)["verdict"] == "FAIL"                 # a missing field is a failure


def test_puf_oc_values():
    o = R.puf_oc(20)
    assert 0.98 <= o["p_pass_at_0.001"] and o["p_pass_at_0.14"] <= 0.05
    assert 0.13 < o["detects_fail_rate_ge"] < 0.14


def test_puf_guard_off_mutation(monkeypatch):
    bad = [{"boot": i, **SHA, "key_is_zero": int(i == 0), "ack_mac_ok": True} for i in range(20)]
    assert R.judge_puf(bad, 20)["verdict"] == "FAIL"
    monkeypatch.setitem(R.PUF_RULES, "key_nonzero", lambda b: True)
    assert R.judge_puf(bad, 20)["verdict"] == "PASS"


def _stats(offset=0.0, hw=0.10, n=32768, extra=0.0):
    return dict(offset=offset, lo=offset - hw - extra, hi=offset + hw + extra, n=n)


def test_calibration_boundary(cfg):
    c = cfg["calibration"]
    assert R.judge_calibration_stats(**_stats(0.50, hw=0.09), cfg=c)["verdict"] == "PASS"
    assert R.judge_calibration_stats(**_stats(0.5001, hw=0.09), cfg=c)["verdict"] == "FAIL"        # |mean - c| > 0.5
    assert R.judge_calibration_stats(**_stats(0.0, hw=0.151), cfg=c)["verdict"] == "FAIL"          # half-width
    assert R.judge_calibration_stats(**_stats(0.0, hw=0.15), cfg=c)["verdict"] == "PASS"
    assert R.judge_calibration_stats(**_stats(0.52, hw=0.09), cfg=c)["verdict"] == "FAIL"
    assert R.judge_calibration_stats(**_stats(0.0, n=32767), cfg=c)["verdict"] == "FAIL"           # short run (Review Focus 1)
    assert R.judge_calibration_stats(**_stats(0.0, n=32768), cfg=c)["verdict"] == "PASS"


def test_calibration_abs_bound_is_its_own_rule(cfg):
    c = dict(cfg["calibration"])
    st = _stats(0.45, hw=0.14)                       # offset ok, half-width ok, max(|lo|,|hi|) = 0.59 ok
    assert R.judge_calibration_stats(**st, cfg=c)["verdict"] == "PASS"
    c["abs_bound"] = 0.58
    assert R.judge_calibration_stats(**st, cfg=c)["verdict"] == "FAIL"
    assert R.judge_calibration_stats(**st, cfg=dict(c, abs_bound=0.6))["verdict"] == "PASS"


def test_calibration_nan_is_fail(cfg):
    assert R.judge_calibration_stats(offset=float("nan"), lo=0.0, hi=0.1, n=40000, cfg=cfg["calibration"])["verdict"] == "FAIL"


@pytest.mark.parametrize("rule,kw", [
    ("ops_min", dict(n=100)),
    ("mean_tol", dict(offset=0.6, lo=0.55, hi=0.65)),
    ("hw_max", dict(offset=0.0, lo=-0.2, hi=0.2)),
    ("abs_bound", dict(offset=0.0, lo=-0.7, hi=0.1)),
])
def test_calibration_per_rule_guard_off_mutation(monkeypatch, cfg, rule, kw):
    base = dict(offset=0.0, lo=-0.05, hi=0.05, n=40000)
    assert R.judge_calibration_stats(**base, cfg=cfg["calibration"])["verdict"] == "PASS"       # accepts-good pair
    bad = {**base, **kw}
    assert R.judge_calibration_stats(**bad, cfg=cfg["calibration"])["verdict"] == "FAIL"
    monkeypatch.setitem(R.CAL_RULES, rule, lambda s, c: True)
    out = R.judge_calibration_stats(**bad, cfg=cfg["calibration"])
    assert out["rules"][rule] is True               # only this rule is off; the verdict can still be FAIL if another rule also trips


def test_batch_means_ci_agrees_with_bootstrap():
    from vlsi.r3.host import cm_shift
    rng = np.random.default_rng(7)
    e = rng.normal(0, 1.64, 32768)
    x = np.empty_like(e)
    x[0] = e[0]
    for i in range(1, e.size):
        x[i] = 0.5 * x[i - 1] + e[i]
    lo, hi = R.batch_means_ci(x)
    ref = cm_shift.mean_ci(x, np.random.default_rng(8), n_boot=800)
    assert abs((hi - lo) / 2 - ref["half_width"]) / ref["half_width"] < 0.25


def test_calibration_oc_runnable(cfg):
    o = R.calibration_oc(cfg["calibration"], np.random.default_rng(20261207), n_sim=300)
    assert o["p_pass_offset0"] >= 0.95 and o["p_pass_offset1"] <= 0.05 and o["runnable"]


def _xadc_pairs(bias, n=200, sd=0.15, seed=1):
    return R.simulate_xadc_pairs(bias, n, sd, np.random.default_rng(seed), lsb=0.1230)


def test_xadc_pass_and_bias_fails(cfg):
    assert R.judge_xadc(_xadc_pairs(0.0), cfg)["verdict"] == "PASS"
    assert R.judge_xadc(_xadc_pairs(1.5), cfg)["verdict"] == "FAIL"


def test_xadc_short_run_fails(cfg):
    assert R.judge_xadc(_xadc_pairs(0.0, n=199), cfg)["verdict"] == "FAIL"


def test_xadc_nan_counts_as_fail(cfg):
    p = _xadc_pairs(0.0)
    p[10] = (float("nan"), p[10][1], p[10][2])
    assert R.judge_xadc(p, cfg)["verdict"] == "FAIL"
    p = _xadc_pairs(0.0)
    p[10] = (p[10][0], None, p[10][2])
    assert R.judge_xadc(p, cfg)["verdict"] == "FAIL"


def test_xadc_stale_counter_fails(cfg):
    p = _xadc_pairs(0.0)
    p[50] = (p[50][0], p[50][1], p[49][2])                              # the sample counter repeats once
    out = R.judge_xadc(p, cfg)
    assert out["verdict"] == "FAIL" and out["stale"] == [50]


def test_xadc_guard_off_mutations(monkeypatch, cfg):
    p = _xadc_pairs(0.0)
    p[50] = (p[50][0], p[50][1], p[49][2])
    monkeypatch.setitem(R.XADC_RULES, "counter_advances", lambda o, c: True)
    assert R.judge_xadc(p, cfg)["verdict"] == "PASS"
    monkeypatch.undo()
    monkeypatch.setitem(R.XADC_RULES, "bias_in_tol", lambda o, c: True)
    assert R.judge_xadc(_xadc_pairs(1.5), cfg)["verdict"] == "PASS"


def test_xadc_oc_runnable(cfg):
    o = R.xadc_oc(cfg["xadc_vs_sysmon"], np.random.default_rng(3), n_sim=300)
    assert o["p_pass_bias0"] >= 0.95 and o["p_pass_bias1.5"] <= 0.05 and o["runnable"]


def _resid(n=900, sd=0.3, seed=5):
    return np.random.default_rng(seed).normal(0, sd, n)


def test_diff_k_matches_temp_step_point_estimate():
    from vlsi.r3.host import prereg_oc_r3 as P
    rng = np.random.default_rng(1)
    s = P.schedule(0.42, 0.42, 0.0, _resid(), rng)
    ref = P.temp_step_check(s, np.random.default_rng(2), n_boot=50)
    out = R.diff_k_check(s, np.random.default_rng(2), n_boot=50)
    assert out["k"] == pytest.approx(ref["k"])


def test_ref_cancellation_k0_pass_k042_fail(cfg):
    rng = np.random.default_rng(11)
    rc = cfg["ref_cancellation"]
    ok = R.judge_ref_cancellation(R.schedule_cycles(rc, 0.0, _resid(), rng), cfg, np.random.default_rng(12), n_boot=300)
    bad = R.judge_ref_cancellation(R.schedule_cycles(rc, 0.42, _resid(), rng), cfg, np.random.default_rng(12), n_boot=300)
    assert ok["verdict"] == "PASS" and bad["verdict"] == "FAIL"


def test_ref_cancellation_two_rules_are_separate(monkeypatch, cfg):
    s = R.schedule_cycles(cfg["ref_cancellation"], 0.42, _resid(), np.random.default_rng(13))
    monkeypatch.setitem(R.REF_RULES, "k_upper", lambda o, c: True)
    out = R.judge_ref_cancellation(s, cfg, np.random.default_rng(14), n_boot=300)
    assert out["verdict"] == "PASS" and out["rules"]["k_hw"] is True               # only the upper bound was off


def test_ref_oc_runnable(cfg):
    o = R.ref_oc(_resid(), cfg["ref_cancellation"], np.random.default_rng(15), n_sim=60)
    assert o["p_pass_k0"] >= 0.95 and o["p_pass_k0.42"] <= 0.05 and o["runnable"]


# ---- Phase A (D-12 proposed mapping) and check E
def _phase_a(**over):
    rec = {"complete": True, "positive_control_ok": True, "guards_ok": True, "contrasts_finite": True,
           "perturbed_flips_outcome": False, "bad_frac_max": 0.0, "D_on": 0.4, "DD_ci": [-0.5, 0.6]}
    rec.update(over)
    return rec


def test_phase_a_rule_matches_registered_text():
    d = json.loads((REPO / "config" / "r3_regime_char.json").read_text(encoding="utf-8"))["decision"]
    assert set(R.PHASE_A_OUTCOMES) == {"VOID", "INCONCLUSIVE", "NOT_REPRODUCED", "COMMON", "CM_SPECIFIC"} <= set(d)
    assert R.phase_a_constants()["materiality_counts_per_op"] == d["materiality_counts_per_op"] == 3.0


def test_phase_a_mapping():
    assert R.judge_phase_a(_phase_a())["outcome"] == "NOT_REPRODUCED" and R.judge_phase_a(_phase_a())["verdict"] == "PASS"
    out = R.judge_phase_a(_phase_a(D_on=9.0, DD_ci=[-0.5, 0.6]))
    assert out["outcome"] == "COMMON" and out["verdict"] == "FAIL"
    out = R.judge_phase_a(_phase_a(D_on=-9.0, DD_ci=[2.0, 3.0]))
    assert out["outcome"] == "CM_SPECIFIC" and out["verdict"] == "FAIL"
    assert R.judge_phase_a(_phase_a(positive_control_ok=False))["outcome"] == "VOID"
    assert R.judge_phase_a(_phase_a(positive_control_ok=False))["verdict"] == "INCONCLUSIVE"
    assert R.judge_phase_a(_phase_a(bad_frac_max=0.0011))["outcome"] == "INCONCLUSIVE"
    assert R.judge_phase_a(_phase_a(perturbed_flips_outcome=True))["verdict"] == "INCONCLUSIVE"


def test_phase_a_boundary_and_order():
    assert R.judge_phase_a(_phase_a(D_on=2.9999))["verdict"] == "PASS"
    assert R.judge_phase_a(_phase_a(D_on=3.0))["verdict"] == "FAIL"
    assert R.judge_phase_a(_phase_a(D_on=-3.0))["verdict"] == "FAIL"
    # VOID beats INCONCLUSIVE beats the rule
    assert R.judge_phase_a(_phase_a(complete=False, bad_frac_max=1.0, D_on=9.0))["outcome"] == "VOID"
    assert R.judge_phase_a(_phase_a(bad_frac_max=1.0, D_on=9.0))["outcome"] == "INCONCLUSIVE"
    assert R.judge_phase_a(_phase_a(D_on=float("nan")))["outcome"] == "VOID"        # not finite


def test_phase_a_guard_off_mutation(monkeypatch):
    assert R.judge_phase_a(_phase_a(D_on=9.0))["verdict"] == "FAIL"
    monkeypatch.setattr(R, "_material", lambda d_on, c: False)
    assert R.judge_phase_a(_phase_a(D_on=9.0))["verdict"] == "PASS"


def _cks(n=72, alarm=True):
    return [alarm] * n


def test_check_e_72_of_72_boundary(cfg):
    assert R.judge_check_e(_cks(), _cks(), -12.0, 0, cfg)["verdict"] == "PASS"
    miss = [True] * 71 + [False]
    assert R.judge_check_e(miss, miss, -12.0, 0, cfg)["verdict"] == "FAIL"                      # 71/72 does not reach 0.95
    assert R.judge_check_e(_cks(71), _cks(71), -12.0, 0, cfg)["verdict"] == "FAIL"             # short run


def test_check_e_mds_per_block_size(cfg):
    assert R.judge_check_e(_cks(), _cks(), -5.0, 0, cfg)["verdict"] == "NOT-EVALUABLE"          # MDS 8.75 at 11 ops
    assert R.judge_check_e(_cks(), _cks(), -5.0, 3, cfg)["verdict"] == "PASS"                   # MDS 3.30 at 88 ops
    assert R.judge_check_e(_cks(), _cks(), -3.0, 3, cfg)["verdict"] == "NOT-EVALUABLE"
    with pytest.raises(R.ReverifyConfigError):
        R.judge_check_e(_cks(), _cks(), -5.0, 1, cfg)                                          # a block size nobody calibrated


def test_check_e_replay_disagreement_fails(cfg):
    replay = [True] * 71 + [False]
    out = R.judge_check_e(_cks(), replay, -12.0, 0, cfg)
    assert out["verdict"] == "FAIL" and out["disagree"] == [71]


def test_check_e_matches_minute_check_at_mds_8_75(cfg):
    from vlsi.r3.host import prereg_oc_r3 as P
    for alarmed in (_cks(), [True] * 71 + [False], _cks(71)):
        assert R.judge_check_e(alarmed, alarmed, -12.0, 0, cfg)["verdict"] == P.minute_check(alarmed, -12.0)["verdict"]


def test_check_e_guard_off_mutations(monkeypatch, cfg):
    miss = [True] * 71 + [False]
    monkeypatch.setattr(R, "cp", lambda x, n: (x / n, 1.0))
    assert R.judge_check_e(miss, miss, -12.0, 0, cfg)["verdict"] == "PASS"                      # the exact bound does the work


# ------------------------------------------------------------------ Task 5: checks C and D re-registered for the new bitstream
V1_SHA256 = {"c": "d60d3a9ac46982b67767200ab73911c36173da217062f07e231656d83e079d2c",
             "d": "594cb5858323d4d32ff9781149095f4f8b4e15738433e9da84b9052ef3401e2e"}       # at ae4f17e, the C-09 base
CM_V2_MAY_DIFFER = {"check", "status", "registered", "decided_by", "bitstream_sha256", "bitstream_built_at", "harness", "calibration",
                    "version", "supersedes", "supersedes_sha256"}


def _cm(which, v):
    return json.loads((REPO / "config" / f"r3_cm_check_{which}{'_v2' if v == 2 else ''}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("which", ["c", "d"])
def test_cm_v2_acceptance_verbatim(which):
    assert _cm(which, 2)["acceptance"] == _cm(which, 1)["acceptance"]                  # D-9: the criteria are not changed


@pytest.mark.parametrize("which", ["c", "d"])
def test_cm_v2_only_registered_fields_differ(which):
    v1, v2 = _cm(which, 1), _cm(which, 2)
    changed = {k for k in set(v1) | set(v2) if v1.get(k) != v2.get(k)}
    assert changed <= CM_V2_MAY_DIFFER, changed - CM_V2_MAY_DIFFER


@pytest.mark.parametrize("which", ["c", "d"])
def test_cm_v2_points_at_new_bitstream(which):
    v1, v2 = _cm(which, 1), _cm(which, 2)
    assert v2["bitstream_sha256"] == json.loads((REPO / "config" / "r3_reverify_l07.json").read_text(encoding="utf-8"))["bitstream_sha256"]
    assert v2["bitstream_sha256"] != v1["bitstream_sha256"]
    assert v2["supersedes"] == f"config/r3_cm_check_{which}.json" and v2["version"] == 2
    assert v2["status"].startswith("DRAFT")
    assert "6698a72d" not in json.dumps(v2)                                           # no stale bitstream name left behind


@pytest.mark.parametrize("which", ["c", "d"])
def test_cm_v1_files_unchanged(which):
    p = REPO / "config" / f"r3_cm_check_{which}.json"
    assert hashlib.sha256(p.read_bytes()).hexdigest() == V1_SHA256[which] == _cm(which, 2)["supersedes_sha256"]


def test_cm_v2_harness_is_pending_not_the_old_one():
    for which in "cd":
        assert _cm(which, 2)["harness"].startswith("PENDING-L-07")


def test_load_cm_v2_refuses_pending_and_accepts_good(tmp_path):
    good = R.load_cm_v2("c")
    assert good["version"] == 2
    bad = tmp_path / "c.json"
    bad.write_text(json.dumps(dict(good, bitstream_sha256="PENDING-L-06")), encoding="utf-8")
    with pytest.raises(R.ReverifyConfigError):
        R.load_cm_v2("c", bad)
    bad.write_text(json.dumps({k: v for k, v in good.items() if k != "supersedes"}), encoding="utf-8")
    with pytest.raises(R.ReverifyConfigError):
        R.load_cm_v2("c", bad)
    with pytest.raises(R.ReverifyConfigError):
        R.load_cm_v2("x")


@pytest.mark.parametrize("which", ["c", "d"])
def test_cm_oc_runs_the_registered_power_check(which):
    out = R.cm_oc(which, n_runs=60)
    assert out["calibration_source"].startswith("6698a72d stand-in")
    assert out["p_pass_correct"] >= 0.95 and out["runnable"] is True
    assert out["requirements"] and all(out["requirements"].values())


# ------------------------------------------------------------------ review of PR 106: false-PASS cases
def _full_lock():
    """17 rings, 51 loop LUTs (3 each), 68 pins (4 each), 13 fixed routes (one on 13 of the rings)."""
    rings = [str(i) for i in range(16)] + ["u_ref"]
    return {r: {"luts": [f"SLICE_X{i}Y{j}/A6LUT" for j in range(3)], "pins": [f"I{j}" for j in range(4)],
                "routes": [f"route{i}"] if i < 13 else []} for i, r in enumerate(rings)}


def test_ring_lock_empty_records_fail():
    empty = {r: {} for r in _lock()}
    assert R.judge_ring_lock(empty, copy.deepcopy(empty))["verdict"] == "FAIL"
    assert R.judge_ring_lock(_lock(), copy.deepcopy(_lock()))["verdict"] == "PASS"                 # accepts-good


def test_ring_lock_counts_must_match_the_registered_totals():
    lock, counts = _full_lock(), {"loop_luts": 51, "loop_pins": 68, "fixed_routes": 13}
    assert R.judge_ring_lock(lock, copy.deepcopy(lock), counts=counts)["verdict"] == "PASS"       # accepts-good
    short = copy.deepcopy(lock)
    short["0"]["luts"].pop()
    out = R.judge_ring_lock(short, copy.deepcopy(short), counts=counts)
    assert out["verdict"] == "FAIL" and out["count_mismatch"]["loop_luts"] == 50


def test_ref_cancellation_flat_temperature_is_not_a_pass(cfg):
    s = R.schedule_cycles(cfg["ref_cancellation"], 0.0, _resid(), np.random.default_rng(5))
    assert R.judge_ref_cancellation(s, cfg, np.random.default_rng(6), 100)["verdict"] == "PASS"   # accepts-good
    flat = dict(s, T=np.full_like(s["T"], 20.0))
    out = R.judge_ref_cancellation(flat, cfg, np.random.default_rng(6), 100)
    assert out["verdict"] != "PASS" and out["reason"]


def test_check_e_string_values_are_not_alarms(cfg):
    t = [True] * 72
    assert R.judge_check_e(t, t, -12.0, 0, cfg)["verdict"] == "PASS"                              # accepts-good
    for bad in (["False"] * 72, [1] * 72, [None] * 72):
        assert R.judge_check_e(bad, t, -12.0, 0, cfg)["verdict"] == "FAIL"
        assert R.judge_check_e(t, bad, -12.0, 0, cfg)["verdict"] == "FAIL"


# ------------------------------------------------------------------ review round 2 of PR 106
def _keys():
    return [str(i) for i in range(16)] + ["u_ref"]


def _kfull():
    return {k: v for k, v in zip(_keys(), _full_lock().values())}


def test_ring_lock_authoritative_keys_are_enforced():
    counts, keys = {"loop_luts": 51, "loop_pins": 68, "fixed_routes": 13}, _keys()
    lock = _kfull()
    assert R.judge_ring_lock(lock, copy.deepcopy(lock), counts=counts, keys=keys)["verdict"] == "PASS"       # accepts-good
    swapped = {("rogue" if k == "5" else k): v for k, v in lock.items()}
    out = R.judge_ring_lock(swapped, copy.deepcopy(swapped), counts=counts, keys=keys)
    assert out["verdict"] == "FAIL" and out["key_mismatch"] == {"missing": ["5"], "extra": ["rogue"]}


def test_ring_lock_none_or_blank_entries_fail_even_when_exports_match():
    counts, keys = {"loop_luts": 51, "loop_pins": 68, "fixed_routes": 13}, _keys()
    for bad in (None, "", 7):
        lock = _kfull()
        for r in lock.values():
            r["luts"], r["pins"], r["routes"] = [bad] * len(r["luts"]), [bad] * len(r["pins"]), [bad] * len(r["routes"])
        assert R.judge_ring_lock(lock, copy.deepcopy(lock), counts=counts, keys=keys)["verdict"] == "FAIL"


def _cycle_sched(k=0.0, cycles=1, seed=5, resid_sd=0.3):
    from vlsi.r3.host import prereg_oc_r3 as P
    return _with_cycles(cycles, lambda: P.schedule(k, k, 0.0, _resid(sd=resid_sd), np.random.default_rng(seed)))


def _with_cycles(cycles, fn):
    from vlsi.r3.host import prereg_oc_r3 as P
    old = P.SCHEDULE
    P.SCHEDULE = tuple(old) * cycles
    try:
        s = fn()
        return s | {"t_min": s["m"] + 0.5}                  # the slot-centre reading time the harness records
    finally:
        P.SCHEDULE = old


def test_ref_cancellation_needs_every_registered_plateau(cfg):
    cfg = {**cfg, "ref_cancellation": {**cfg["ref_cancellation"], "cycles": 1}}
    good = _cycle_sched()
    assert R.judge_ref_cancellation(good, cfg, np.random.default_rng(6), 100)["verdict"] == "PASS"             # accepts-good
    # four kept readings at 20, 25, 20, 25 degC and a flat response: full rank, wide span, but no schedule
    m = np.array([0.0, 10.0, 20.0, 30.0])
    short = {"m": m, "T": np.array([20.0, 25.0, 20.0, 25.0]), "y": np.zeros(4), "keep": np.ones(4, bool), "plateau": np.arange(4)}
    out = R.judge_ref_cancellation(short, cfg, np.random.default_rng(6), 100)
    assert out["verdict"] == "INCONCLUSIVE" and out["reason"]


def test_ref_cancellation_requires_the_configured_number_of_cycles(cfg):
    two = {**cfg, "ref_cancellation": {**cfg["ref_cancellation"], "cycles": 2}}
    assert R.judge_ref_cancellation(_cycle_sched(cycles=1), two, np.random.default_rng(6), 100)["verdict"] == "INCONCLUSIVE"
    assert R.judge_ref_cancellation(_cycle_sched(cycles=2), two, np.random.default_rng(6), 100)["verdict"] == "PASS"


def test_ref_cancellation_counts_distinct_minutes_and_checks_plateau_timing(cfg):
    """Review round 3: ten copies of one timestamp per plateau are one reading; a reading must lie inside its plateau's minutes."""
    cfg = {**cfg, "ref_cancellation": {**cfg["ref_cancellation"], "cycles": 1}}
    good = _cycle_sched()
    n_pl = len(R.REG_SCHEDULE)
    dup_m = np.concatenate([np.full(10, p * 30 + 5.0) for p in range(n_pl)])
    lvl = np.repeat([R.REG_SCHEDULE[p] * 2.0 for p in range(n_pl)], 10) + 20.0
    dup = {"m": dup_m, "T": lvl, "y": np.zeros(dup_m.size), "keep": np.ones(dup_m.size, bool), "plateau": np.repeat(np.arange(n_pl), 10)}
    out = R.judge_ref_cancellation(dup, cfg, np.random.default_rng(6), 100)
    assert out["verdict"] == "INCONCLUSIVE" and out["reason"]
    shifted = {**good, "m": good["m"] + 30.0 * len(R.REG_SCHEDULE)}                 # right plateau labels, minutes outside the registered cycle
    assert R.judge_ref_cancellation(shifted, cfg, np.random.default_rng(6), 100)["verdict"] == "INCONCLUSIVE"
    assert R.judge_ref_cancellation(good, cfg, np.random.default_rng(6), 100)["verdict"] == "PASS"                # accepts-good


def test_ref_cancellation_refuses_repeated_acquisition_slots_even_with_valid_coverage(cfg):
    """Review round 3b: 100 copies of one low-response minute per plateau flipped FAIL to PASS on the same 160 distinct minutes."""
    cfg = {**cfg, "ref_cancellation": {**cfg["ref_cancellation"], "cycles": 1}}
    good = _cycle_sched(k=0.4)
    rep = np.arange(good["m"].size)
    extra = np.concatenate([np.full(100, rep[np.flatnonzero(good["plateau"] == p)[0]]) for p in range(len(R.REG_SCHEDULE))])
    dup = {k: (np.concatenate([np.asarray(v), np.asarray(v)[extra]]) if isinstance(v, np.ndarray) and v.shape == good["m"].shape else v) for k, v in good.items()}
    out = R.judge_ref_cancellation(dup, cfg, np.random.default_rng(6), 100)
    assert out["verdict"] == "INCONCLUSIVE" and "slot" in out["reason"]
    assert R.judge_ref_cancellation(good, cfg, np.random.default_rng(6), 100)["verdict"] in ("PASS", "FAIL")             # one record per slot is still judged


def test_ref_cancellation_slot_is_the_minute_not_the_timestamp(cfg):
    """Review round 4: copies of one reading at timestamps 0.001-0.100 min later share its one-minute slot and flipped FAIL to PASS."""
    cfg = {**cfg, "ref_cancellation": {**cfg["ref_cancellation"], "cycles": 1}}
    good = _cycle_sched(k=0.4)
    first = [np.flatnonzero(good["plateau"] == p)[0] for p in range(len(R.REG_SCHEDULE))]
    idx = np.concatenate([np.full(100, i) for i in first])
    off = np.tile(np.linspace(0.001, 0.1, 100), len(first))
    dup = {k: (np.concatenate([v, v[idx]]) if isinstance(v, np.ndarray) and v.shape == good["m"].shape else v) for k, v in good.items()}
    dup["m"] = np.concatenate([good["m"], good["m"][idx] + off])
    out = R.judge_ref_cancellation(dup, cfg, np.random.default_rng(6), 100)
    assert out["verdict"] == "INCONCLUSIVE" and "slot" in out["reason"]
    half = {**good, "t_min": good["t_min"] + 0.4}                                         # one record per slot at a fixed offset is still judged
    assert R.judge_ref_cancellation(half, cfg, np.random.default_rng(6), 100)["verdict"] in ("PASS", "FAIL")


def test_ref_cancellation_rejects_kept_rows_outside_their_labeled_plateau_window(cfg):
    """Review round 5: zero-response rows from unkept minutes, tagged with the other cycle's plateau, passed coverage (which excluded them) but fed the fit."""
    cfg = {**cfg, "ref_cancellation": {**cfg["ref_cancellation"], "cycles": 2}}
    good = _cycle_sched(k=0.4, cycles=2)
    n_pl = len(R.REG_SCHEDULE) * 2
    pl = good["plateau"]
    skipped = ~R.settle_keep(good["m"], cfg["ref_cancellation"]["skip_min"])           # the rows the judge itself drops
    extra = np.concatenate([np.flatnonzero((pl == p) & skipped)[:20] for p in range(n_pl)])
    assert extra.size > 100
    dup = {**good, "plateau": pl.copy(), "keep": good["keep"].copy(), "y": good["y"].copy()}
    dup["plateau"][extra] = (pl[extra] + len(R.REG_SCHEDULE)) % n_pl                      # labeled with the other cycle's plateau
    dup["keep"][extra] = True
    dup["y"][extra] = 0.0
    assert R.judge_ref_cancellation(dup, cfg, np.random.default_rng(6), 100) == R.judge_ref_cancellation(good, cfg, np.random.default_rng(6), 100)

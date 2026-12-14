"""prereg_oc_reverify: one OC entry per re-verification check, and the meta-test that no gate is unfailable or unpassable.
Noise here is synthetic (the runner's real noise comes from committed 6698a72d data); the entries are SW-SYNTHETIC."""
import json

import numpy as np
import pytest

from vlsi.r3.host import prereg_oc_reverify as M
from vlsi.r3.host import reverify_l07 as R


def _noise():
    rng = np.random.default_rng(1)
    segs = [drift_ar1(rng, 0.5, 0.3, 40_000) for _ in range(4)]
    from tests.unit.test_check_e_oc import K, _leg
    t, y, st = _leg(hours=3.0, period_s=2.0, seed=3)
    from tests.unit.test_drift_v4 import _delta_stats
    return {"leg1_resid": rng.normal(0, 0.3, 900), "drift": {"cm_on": (segs, (1, 16)), "cm_off": (segs, (1, 16))},
            "check_e": {"t": t, "y": y, "st": st, "k": K}, "delta_stats": _delta_stats(0.05, n=400),
            "temp_model": {"sd_c": 0.3, "tau_min": 30.0, "lsb_c": 0.123, "k": 0.42},
            "sources": {"leg1_resid": "synthetic test fixture", "drift": "synthetic test fixture"}}


def drift_ar1(rng, phi, sd, n):
    from vlsi.r3.host import drift_oc
    return drift_oc.ar1_series(phi, sd, n, 1, rng)[0]


@pytest.fixture(scope="module")
def entries():
    return M.run_all(_noise(), seed=20261207, n_sim=300, cm_runs=60)


def test_every_check_has_an_oc_entry(entries):
    assert set(entries) == set(R.CHECKS) | {"drift_v4", "benign_24h"}


def test_every_entry_is_labelled(entries):
    for name, e in entries.items():
        assert e["kind"] in ("statistical", "deterministic") and e["tier"].startswith("SW-SYNTHETIC") and e["noise_source"], name


def test_no_gate_cannot_fail(entries):
    M.assert_no_gate_cannot_fail(entries)


def test_no_gate_cannot_pass(entries):
    """On quiet synthetic noise every gate can pass except the two staged ones: benign_24h waits for a measured cluster length (D-11) and drift_v4's
    full verdict waits for the smoke b0_range (D-14); the conditional slope/delta rates are reported beside it."""
    with pytest.raises(AssertionError, match=r"\['drift_v4', 'benign_24h'\]"):
        M.assert_no_gate_cannot_pass(entries)
    M.assert_no_gate_cannot_pass({k: v for k, v in entries.items() if k not in ("benign_24h", "drift_v4")})
    assert entries["drift_v4"]["detail"]["conditional_runnable"] is True


def test_deterministic_entries_carry_both_fixtures(entries):
    det = [n for n, e in entries.items() if e["kind"] == "deterministic"]
    assert {"ring_lock", "puf_enrol", "fail_closed", "recal_programming", "nonce_distinct", "phase_a", "check_e"} <= set(det)
    for n in det:
        assert entries[n]["good_fixture_passes"] is True and entries[n]["bad_fixture_fails"] is True, n


def test_statistical_entries_carry_the_two_probabilities(entries):
    for n, e in entries.items():
        if e["kind"] == "statistical":
            assert 0.0 <= e["p_pass_null"] <= 1.0 and 0.0 <= e["p_pass_min"] <= 1.0, n


def test_benign_entry_reports_clustering_sensitivity(entries):
    b = entries["benign_24h"]
    assert b["registered_cluster_len"] is None and b["runnable"] is False                     # D-11: not runnable until the length is measured
    assert set(b["clustering_sensitivity"]) >= {"1", "2", "5", "10"} and set(b["sizing_by_cluster_len"]) == set(b["event_rule_candidate"]["oc_by_cluster_len"])
    assert b["sizing_by_cluster_len"]["1"]["minutes"]["segments"] == 24 and len(b["staged_registration"]) == 4
    assert b["clustering_sensitivity"]["10"]["runnable"] is False                 # dependence breaks the gate, and the entry says so
    assert b["fragile_to_clustering"] is True


def test_meta_test_catches_a_toothless_gate(monkeypatch):
    monkeypatch.setattr(R, "_distinct", lambda xs: True)                           # the nonce distinctness guard switched off
    e = M.run_all(_noise(), seed=1, n_sim=50, cm_runs=20, only=("nonce_distinct",))
    assert e["nonce_distinct"]["bad_fixture_fails"] is False
    with pytest.raises(AssertionError, match="nonce_distinct"):
        M.assert_no_gate_cannot_fail(e)


def test_meta_test_catches_an_unpassable_gate():
    e = {"x": {"kind": "statistical", "p_pass_min": 0.5, "p_pass_null": 0.0}, "y": {"kind": "deterministic", "good_fixture_passes": False, "bad_fixture_fails": True}}
    with pytest.raises(AssertionError, match="x"):
        M.assert_no_gate_cannot_pass(e)
    with pytest.raises(AssertionError, match="y"):
        M.assert_no_gate_cannot_pass({"y": e["y"]})
    M.assert_no_gate_cannot_pass({"z": {"kind": "statistical", "p_pass_min": 0.95, "p_pass_null": 0.0}})   # accepts-good pair


def test_meta_test_catches_an_unfailable_gate():
    with pytest.raises(AssertionError, match="x"):
        M.assert_no_gate_cannot_fail({"x": {"kind": "statistical", "p_pass_min": 0.99, "p_pass_null": 0.06}})
    M.assert_no_gate_cannot_fail({"x": {"kind": "statistical", "p_pass_min": 0.99, "p_pass_null": 0.05}})


def test_main_refuses_dirty_tree(monkeypatch, tmp_path):
    monkeypatch.setattr(M, "_dirty", lambda: "M vlsi/r3/host/reverify_l07.py")
    with pytest.raises(SystemExit, match="uncommitted"):
        M.main([])
    monkeypatch.setattr(M, "_dirty", lambda: "")
    monkeypatch.setattr(M, "load_noise", _noise)
    assert M.main(["--dry", str(tmp_path), "--n-sim", "50", "--cm-runs", "20"]) == 0               # dry run works on a dirty tree too


def test_main_dry_writes_stamped_json(monkeypatch, tmp_path):
    monkeypatch.setattr(M, "load_noise", _noise)
    assert M.main(["--dry", str(tmp_path), "--n-sim", "50", "--cm-runs", "20"]) == 0
    (f,) = list(tmp_path.glob("*_reverify_oc.json"))
    d = json.loads(f.read_text(encoding="utf-8"))
    assert len(d["git_sha"]) == 40 and len(d["batch_nonce"]) == 16 and int(d["batch_nonce"], 16) >= 0
    assert d["label"] == "OC of DRAFT pre-regs; not a gate" and set(d["entries"]) == set(R.CHECKS) | {"drift_v4", "benign_24h"}
    with pytest.raises(FileExistsError):                                              # opened with "x": a result is never overwritten
        M._write(tmp_path, d["git_sha"], f.name.split("_", 1)[1].split("_reverify")[0], d)


# ------------------------------------------------------------------ review of PR 106
def test_check_e_entry_carries_the_proposed_rule_oc(entries):
    e = entries["check_e"]
    assert set(e["proposed_rule_oc"]["by_scale"]["x1.414"]) == {"0", "3"} and e["runnable"] is e["proposed_rule_oc"]["runnable"]
    assert M._entry_ok(e) is (e["good_fixture_passes"] and e["bad_fixture_fails"] and e["runnable"])


def test_drift_entry_is_the_full_leg_verdict(entries):
    e = entries["drift_v4"]
    assert set(e["detail"]["by_leg"]) == {"1", "2"} and e["detail"]["by_leg"]["1"]["delta_component"] is True and e["detail"]["by_leg"]["2"]["delta_component"] is False
    sm = e["detail"]["smoke_fixtures"]
    assert sm["good_passes"] and sm["bad_fail"] and sm["pending_refused"]


def test_cm_summary_cannot_override_a_rejected_power_check(monkeypatch):
    fake = {"p_pass_correct": 1.0, "p_pass_old_rule": 0.0, "calibration_source": "x", "requirements": {"a": False}, "discriminable": {}, "n_runs": 5, "runnable": False}
    monkeypatch.setattr(R, "cm_oc", lambda which, n=None: dict(fake))
    cfg = R.load_config()
    assert M.BUILDERS["check_c"]({"cm_runs": 5}, cfg)["runnable"] is False
    monkeypatch.setattr(R, "cm_oc", lambda which, n=None: dict(fake, runnable=True))
    assert M.BUILDERS["check_c"]({"cm_runs": 5}, cfg)["runnable"] is True                          # accepts-good
    assert M._entry_ok({"kind": "statistical", "runnable": False}) is False


def test_ring_lock_entry_has_empty_and_short_count_fixtures(entries):
    assert entries["ring_lock"]["n_bad_fixtures"] == 7


def test_meta_test_honours_a_statistical_veto():
    e = {"c": {"kind": "statistical", "p_pass_min": 0.98, "p_pass_null": 0.01, "runnable": False}}
    with pytest.raises(AssertionError, match="cannot reasonably pass"):
        M.assert_no_gate_cannot_pass(e)
    e["c"]["runnable"] = True
    M.assert_no_gate_cannot_pass(e)
    M.assert_no_gate_cannot_fail(e)


def test_load_noise_returns_every_input_the_builders_read():
    n = M.load_noise()
    assert {"leg1_resid", "drift", "temp_model", "check_e", "delta_stats", "sources"} <= set(n)
    assert n["delta_stats"].shape[1] == 4 and set(n["check_e"]) == {"t", "y", "st", "k", "by_window"}


def test_drift_entry_full_verdict_is_not_runnable_while_the_smoke_range_is_pending():
    """Review round 3b: the outer runnable flag (read by _entry_ok) is the FULL leg verdict; the slope/delta rates are reported separately."""
    import inspect
    src = inspect.getsource(M._drift)
    assert 'runnable=False' in src and 'conditional_runnable' in src

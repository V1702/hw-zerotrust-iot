"""C-04: the nightly Docker collector, secrets guard and DOCKER_STACK switch. Synthetic inputs only
(no Docker, no gateway): what a healthy run writes, then one defect at a time."""
import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/ci"))
import nightly_docker as nd  # noqa: E402

def _junit(cases):
    rows = "".join(
        f'<testcase classname="tests.integration.test_launcher" name="{n}" time="1">{body}</testcase>'
        for n, body in cases)
    return f'<testsuites><testsuite name="pytest" tests="{len(cases)}">{rows}</testsuite></testsuites>'


STAGES = "".join(f"{s} rc=0 10s\n" for s in nd.PRODUCER_STAGES) + "crash_mut rc=1 10s\npowerloss_mut rc=3 10s\n"


def good_set():
    """What a healthy hosted run writes (shapes taken from run 47584703441)."""
    checks = {k: {"pass": True, "tier": "SW-MEASURED", "evidence": {}} for k in nd.SCHR_REQUIRED}
    checks[nd.FUZZ_CHECK] = {"pass": True, "tier": "SW-MEASURED", "evidence": {
        "n_mutations": 1000, "accepted": 0, "clopper_pearson_95_upper_bound": 0.003}}
    checks[nd.REPLAY_CHECK] = {"pass": True, "tier": "SW-MEASURED replay (of MEASURED-HW captures)",
                               "evidence": {"records": 961, "accepted": 961}}
    checks["latency_schr_verify_p99_under_gate"] = {"pass": True, "tier": "SW-MEASURED", "evidence": {"p99": 3.2}}
    kill = {"runs": 64, "killed": 5, "window_kills_landed": 1, "completed_before_kill": 59, "post_commit": 64,
            "post_commit_pass": 64, "acked_but_lost": 0, "revocations_lost": 0, "all_pass": True,
            "ack_ms": {"p99": 75.6}}
    return {
        "stages.txt": STAGES,
        "feasibility.json": {"captures": 31, "rejected": 5, "windows": 961, "replay_n": 961},
        "launcher.xml": _junit([(n, "") for n in nd.LAUNCHER_ITEMS] + [("test_check_is_the_default_action", "")]),
        "schr.json": {"raw": {"checks": checks}},
        "schr_mutant.json": {"points": ["step6_digest"], "check": {
            "pass": False, "evidence": {"n_mutations": 1000, "accepted": 77}}},
        "powerloss_on.json": {"no_recovery_mutation": False, "summary": {
            "crash_points": 34, "crashed": 34, "acked_then_crash_points": 34,
            "acked_then_crash_points_lost": 0, "acked_revocations_lost": 0, "fail": 0, "all_pass": True}},
        "powerloss_mut.json": {"no_recovery_mutation": True, "summary": {
            "crash_points": 5, "crashed": 5, "acked_then_crash_points": 5,
            "acked_then_crash_points_lost": 5, "acked_revocations_lost": 5, "fail": 5, "all_pass": False}},
        "crash.json": {"no_recovery_mutation": False, "summary": kill},
        "crash_mut.json": {"no_recovery_mutation": True,
                           "summary": kill | {"post_commit_pass": 0, "revocations_lost": 64, "all_pass": False}},
    }


def write(tmp_path, files, skip=()):
    for name, body in files.items():
        if name not in skip:
            (tmp_path / name).write_text(body if isinstance(body, str) else json.dumps(body))
    return tmp_path


def failed(tmp_path, files, skip=()):
    return [x["name"] for x in nd.evaluate(write(tmp_path, files, skip)) if x["status"] == "FAIL"]


def _sum(s, f):
    return s[f]["summary"]


def _chk(s, k):
    return s["schr.json"]["raw"]["checks"][k]


def _stage_rc(name, rc):
    return lambda s: s.__setitem__("stages.txt", s["stages.txt"].replace(f"{name} rc=", f"{name} rc={rc}#"))


def _launcher_names(f):
    return lambda s: s.__setitem__("launcher.xml", _junit([(n, "") for n in f(list(nd.LAUNCHER_ITEMS))]))


#: one defect per judge rule; each breaks exactly that rule on its line
BREAKS = {
    **{f"stage_{n}_exit_0": _stage_rc(n, 1) for n in nd.PRODUCER_STAGES},
    **{f"stage_{n}_ran_and_failed": _stage_rc(n, 0) for n in nd.CONTROL_STAGES},
    "replay_n_is_every_window_capped_at_1000": lambda s: s["feasibility.json"].update(replay_n=960),
    "launcher_every_item_ran": _launcher_names(lambda n: n[:-1]),
    "launcher_no_unexpected_or_duplicate_item": _launcher_names(lambda n: n + n[:1]),
    "launcher_none_failed_errored_or_skipped": lambda s: s.__setitem__("launcher.xml", s["launcher.xml"].replace(
        'name="test_serve_answers_health_over_a_real_socket" time="1">',
        'name="test_serve_answers_health_over_a_real_socket" time="1"><skipped message="host_only"/>')),
    "fuzz_harness_pass": lambda s: _chk(s, nd.FUZZ_CHECK).update(**{"pass": False}),
    "fuzz_n_is_1000": lambda s: _chk(s, nd.FUZZ_CHECK)["evidence"].update(n_mutations=999),
    "fuzz_0_accepted": lambda s: _chk(s, nd.FUZZ_CHECK)["evidence"].update(accepted=1),
    "replay_harness_pass": lambda s: _chk(s, nd.REPLAY_CHECK).update(**{"pass": False}),
    "replay_records_eq_n": lambda s: _chk(s, nd.REPLAY_CHECK)["evidence"].update(records=900),
    "replay_accepted_eq_n": lambda s: _chk(s, nd.REPLAY_CHECK)["evidence"].update(accepted=960),
    "replay_tier_is_sw_replay": lambda s: _chk(s, nd.REPLAY_CHECK).update(tier="MEASURED-HW"),
    "schr_no_harness_error": lambda s: s["schr.json"]["raw"].update(harness_error="RuntimeError: boom"),
    "schr_every_required_check_present": lambda s: s["schr.json"]["raw"]["checks"].pop("negative_N13b"),
    "schr_every_non_timing_check_passes": lambda s: _chk(s, "hsm_unavailable_fails_closed").update(**{"pass": False}),
    "schr_mutant_ran_without_error": lambda s: s["schr_mutant.json"].update(error="Traceback"),
    "schr_mutant_is_the_registered_point": lambda s: s["schr_mutant.json"].update(points=["step3_mac"]),
    "schr_mutant_full_1000": lambda s: s["schr_mutant.json"]["check"]["evidence"].update(n_mutations=10),
    "schr_mutant_check_failed": lambda s: s["schr_mutant.json"]["check"].update(**{"pass": True}),
    "schr_mutant_accepted_some": lambda s: s["schr_mutant.json"]["check"]["evidence"].update(accepted=0),
    "pl_on_recovery_on": lambda s: s["powerloss_on.json"].update(no_recovery_mutation=True),
    "pl_on_all_pass": lambda s: _sum(s, "powerloss_on.json").update(all_pass=False),
    "pl_on_34_crash_points": lambda s: _sum(s, "powerloss_on.json").update(crash_points=35),
    "pl_on_every_point_crashed": lambda s: _sum(s, "powerloss_on.json").update(crashed=33),
    "pl_on_every_point_acked_before_crash": lambda s: _sum(s, "powerloss_on.json").update(acked_then_crash_points=33),
    "pl_on_0_points_lost": lambda s: _sum(s, "powerloss_on.json").update(acked_then_crash_points_lost=1),
    "pl_on_0_revocations_lost": lambda s: _sum(s, "powerloss_on.json").update(acked_revocations_lost=1),
    "pl_on_0_fail": lambda s: _sum(s, "powerloss_on.json").update(fail=1),
    "pl_mut_recovery_off": lambda s: s["powerloss_mut.json"].update(no_recovery_mutation=False),
    "pl_mut_5_crash_points": lambda s: _sum(s, "powerloss_mut.json").update(crash_points=4),
    "pl_mut_every_point_crashed": lambda s: _sum(s, "powerloss_mut.json").update(crashed=4),
    "pl_mut_every_point_acked_before_crash": lambda s: _sum(s, "powerloss_mut.json").update(acked_then_crash_points=4),
    "pl_mut_lost_some": lambda s: _sum(s, "powerloss_mut.json").update(acked_then_crash_points_lost=0),
    "pl_mut_not_all_pass": lambda s: _sum(s, "powerloss_mut.json").update(all_pass=True),
    "kill_all_pass": lambda s: _sum(s, "crash.json").update(all_pass=False),
    "kill_post_commit_eq_runs": lambda s: _sum(s, "crash.json").update(post_commit=63),
    "kill_post_commit_pass_eq_runs": lambda s: _sum(s, "crash.json").update(post_commit_pass=63),
    "kill_0_revocations_lost": lambda s: _sum(s, "crash.json").update(revocations_lost=1),
    "kill_0_acked_lost": lambda s: _sum(s, "crash.json").update(acked_but_lost=1),
    "kill_counts_add_up": lambda s: _sum(s, "crash.json").update(completed_before_kill=58),
    "kill_recovery_on": lambda s: s["crash.json"].update(no_recovery_mutation=True),
    "kill_mut_recovery_off": lambda s: s["crash_mut.json"].update(no_recovery_mutation=False),
    "kill_mut_not_all_pass": lambda s: _sum(s, "crash_mut.json").update(all_pass=True),
    "kill_mut_same_runs": lambda s: _sum(s, "crash_mut.json").update(runs=20),
    "kill_mut_lost_some": lambda s: _sum(s, "crash_mut.json").update(revocations_lost=0),
}


def _line_with(tmp_path, s, rule):
    lines = [x for x in nd.evaluate(write(tmp_path, s)) if rule in x["rules"]]
    assert len(lines) == 1, rule
    return lines[0]


def test_a_healthy_run_passes(tmp_path):
    lines = nd.evaluate(write(tmp_path, good_set()))
    assert [x["name"] for x in lines if x["status"] != "PASS" and not x["info"]] == []


def test_every_judge_rule_has_its_own_planted_defect(tmp_path):
    rules = {r for x in nd.evaluate(write(tmp_path, good_set())) for r in x["rules"]}
    assert rules == set(BREAKS)


@pytest.mark.parametrize("rule", sorted(BREAKS))
def test_each_defect_fails_exactly_its_rule(tmp_path, rule):
    s = good_set()
    BREAKS[rule](s)
    x = _line_with(tmp_path, s, rule)
    assert x["status"] == "FAIL" and x["failed_rules"] == [rule]


@pytest.mark.parametrize("rule", sorted(BREAKS))
def test_each_rule_is_load_bearing_disabled_alone_its_defect_passes(tmp_path, monkeypatch, rule):
    """Per-rule mutation control (PR_ACCEPTANCE D2): switch off ONE rule and its defect goes green."""
    s = good_set()
    BREAKS[rule](s)
    monkeypatch.setattr(nd, "DISABLED", {rule})
    assert _line_with(tmp_path, s, rule)["status"] != "FAIL"


def test_main_writes_report_and_exits_zero_only_when_no_line_fails(tmp_path):
    write(tmp_path, good_set())
    assert nd.main(["judge", "--dir", str(tmp_path)]) == 0
    rep = json.loads((tmp_path / "report.json").read_text())
    assert rep["failed"] == [] and "not evidence" in rep["timing_note"] and rep["scope"] == nd.SCOPE
    (tmp_path / "crash.json").unlink()
    assert nd.main(["judge", "--dir", str(tmp_path)]) == 1


@pytest.mark.parametrize("name", sorted(good_set()))
def test_a_missing_output_fails_by_name(tmp_path, name):
    assert failed(tmp_path, good_set(), skip=(name,))


# the review's six probes (PR #71), each by name
def test_review_probe_a_missing_launcher_parametrisation_fails(tmp_path):
    s = good_set()
    s["launcher.xml"] = s["launcher.xml"].replace("[--serve]", "")
    assert failed(tmp_path, s) == ["launcher_docker_stack_tests"]


def test_review_probe_missing_schr_checks_fail(tmp_path):
    s = good_set()
    for k in nd.SCHR_REQUIRED[:5]:
        del s["schr.json"]["raw"]["checks"][k]
    assert failed(tmp_path, s) == ["schr_harness_correctness_checks"]


def test_review_probe_failed_prerequisite_stages_fail(tmp_path):
    s = good_set()
    for n in ("ca_setup", "launcher", "powerloss_count"):
        _stage_rc(n, 1)(s)
    x = _line_with(tmp_path, s, "stage_ca_setup_exit_0")
    assert x["status"] == "FAIL" and x["failed_rules"] == [
        "stage_ca_setup_exit_0", "stage_launcher_exit_0", "stage_powerloss_count_exit_0"]


def test_review_probe_inconsistent_powerloss_totals_fail(tmp_path):
    s = good_set()
    _sum(s, "powerloss_on.json").update(crash_points=35, crashed=35)       # 35 points, only 34 acked
    assert failed(tmp_path, s) == ["regression_powerloss_34_of_34_post_ack"]


def test_review_probe_a_short_negative_control_fails(tmp_path):
    s = good_set()
    _sum(s, "powerloss_mut.json").update(crash_points=1, crashed=1, acked_then_crash_points=1,
                                         acked_then_crash_points_lost=1)
    assert failed(tmp_path, s) == ["control_powerloss_norecovery_fails"]


def test_review_probe_sigkill_with_no_window_kill_is_unobserved_not_pass(tmp_path, capsys):
    s = good_set()
    _sum(s, "crash.json").update(killed=0, window_kills_landed=0, completed_before_kill=64)
    _sum(s, "crash_mut.json").update(killed=0, window_kills_landed=0, completed_before_kill=64)
    x = _line_with(tmp_path, s, "kill_all_pass")
    assert x["status"] == "UNOBSERVED" and x["pass"] is True
    assert nd.main(["judge", "--dir", str(tmp_path)]) == 0
    assert "1 UNOBSERVED" in capsys.readouterr().out


def test_review2_swapped_sigkill_recovery_flags_fail_both_lines(tmp_path):
    s = good_set()
    s["crash.json"]["no_recovery_mutation"], s["crash_mut.json"]["no_recovery_mutation"] = True, False
    assert failed(tmp_path, s) == ["regression_sigkill_window_all_post_commit_recover",
                                   "control_sigkill_norecovery_fails"]


@pytest.mark.parametrize("report", ["crash.json", "crash_mut.json"])
def test_review2_a_sigkill_report_without_its_recovery_flag_fails(tmp_path, report):
    s = good_set()
    del s[report]["no_recovery_mutation"]
    assert len(failed(tmp_path, s)) == 1


# --------------------------------------------------------------------------- r2 stage exit (review 2, finding 1)
R2_OK = {"exit_code": 0, "raw": {"checks": {"a": {"pass": True}}}}


@pytest.mark.parametrize("result, command, rc", [
    (R2_OK, False, 0),
    ({"exit_code": 23, "raw": {"checks": {}}}, False, 23),                       # nested driver crash
    ({"error": "pki init failed", "log": "x"}, False, 1),                        # never reached the harness
    ({"exit_code": 0}, False, 1),                                                # exit 0 but no harness JSON
    ({"exit_code": 3, "raw": {"checks": {"latency_x": {"pass": False}}}}, False, 0),   # timing only: INFO
    ({"exit_code": 3, "raw": {"checks": {"latency_x": {"pass": False}, "b": {"pass": False}}}}, False, 3),
    ({"exit_code": 3, "raw": {"checks": {}, "harness_error": "boom"}}, False, 3),
    ({"exit_code": 0}, True, 0),                                                 # the mutant command: no harness JSON
    ({"exit_code": 3}, True, 3),
])
def test_r2_stage_rc_keeps_every_producer_failure(result, command, rc):
    assert nd.r2_stage_rc(result, command) == rc


def test_the_r2_stage_cli_returns_the_nested_driver_failure(monkeypatch, capsys):
    """Runner level: what nightly-docker.sh's r2() runs. A driver that exits 23 must not come back as 0."""
    seen = {}

    def fake_run_main(run_id, sha, extra_env, command):
        seen.update(run_id=run_id, extra_env=extra_env, command=command)
        return {"exit_code": 23, "log_tail": "boom"}
    monkeypatch.setattr(nd, "_run_main", fake_run_main)
    monkeypatch.setenv("ZT_R1_GIT_SHA", "abc")
    assert nd.main(["r2-stage", "1", "961"]) == 23
    assert seen == {"run_id": 1, "extra_env": {"ZT_R2_REPLAY_N": "961"}, "command": None}
    monkeypatch.setattr(nd, "_run_main", lambda *a, **k: R2_OK)
    assert nd.main(["r2-stage", "1", "961"]) == 0


def test_a_failed_timing_check_is_informational_only(tmp_path):
    s = good_set()
    _chk(s, "latency_schr_verify_p99_under_gate")["pass"] = False
    lines = nd.evaluate(write(tmp_path, s))
    assert [x["name"] for x in lines if x["status"] == "FAIL"] == []
    info = [x for x in lines if x["name"] == "info_latency_schr_verify_p99_under_gate"]
    assert info and info[0]["tier"] == "CI host, informational, not evidence" and info[0]["status"] == "INFO"


def test_every_judged_line_is_scoped_as_a_regression_check_or_a_control(tmp_path):
    for x in nd.evaluate(write(tmp_path, good_set())):
        assert x["info"] or nd.SCOPE in x["tier"] or "mutation control" in x["tier"] or "counted" in x["tier"], x
        assert "durability" not in x["name"], x["name"]


def test_replay_n_is_all_windows_up_to_1000():
    assert nd.replay_n(961) == 961 and nd.replay_n(5000) == 1000 and nd.replay_n(0) == 0


def test_the_required_schr_checks_match_the_harness():
    """SCHR_REQUIRED = every H.check name in r2_harness.py (less fuzz, replay, timing and the per-case
    f-string) + one negative_<id> per case in r2_cases.py + N12b, which r2_harness adds itself."""
    import re
    h = (ROOT / "deployment/r2/r2_harness.py").read_text()
    names = set(re.findall(r'H\.check\(C,\s*"([a-z0-9_]+)"', h))
    names -= {nd.FUZZ_CHECK, nd.REPLAY_CHECK} | {n for n in names if n.startswith("latency_")}
    ids = re.findall(r'^\s+(?:Auth)?Case\("(N\w+)"', (ROOT / "deployment/r2/r2_cases.py").read_text(), re.M)
    ids += re.findall(r'"id": "(N\w+)"', h)
    assert set(nd.SCHR_REQUIRED) == names | {f"negative_{i}" for i in ids}
    assert len(nd.SCHR_REQUIRED) == len(set(nd.SCHR_REQUIRED)) == 39


def test_the_harness_labels_its_replay_verdict_as_a_sw_replay():
    h = (ROOT / "deployment/r2/r2_harness.py").read_text()
    call = h[h.index(f'H.check(C, "{nd.REPLAY_CHECK}"'):][:200]
    assert '"SW-MEASURED replay (of MEASURED-HW captures)"' in call and '"MEASURED-HW",' not in call


# --------------------------------------------------------------------------- operating characteristic
def test_oc_every_gate_can_pass_when_healthy():
    assert nd.p_all_ok(1000, 0.0) == 1.0 and nd.p_all_ok(34, 0.0) == 1.0


def test_oc_the_fuzz_gate_fails_a_verifier_that_accepts_one_percent():
    assert nd.p_all_ok(1000, 0.01) < 1e-4            # 4.3e-5
    assert 0.04 < nd.p_all_ok(1000, 0.003) < 0.06     # the 95 % bound: ~5 % chance to pass


def test_oc_the_replay_and_powerloss_gates_fail_a_systematic_defect():
    assert nd.p_all_ok(961, 0.01) < 1e-4             # 1 % false rejects
    assert nd.p_all_ok(34, 0.1) < 0.03                # 10 % of crash points lose a write


def test_oc_the_mutant_controls_go_red_when_the_defect_is_real():
    assert 1 - nd.p_all_ok(1000, 0.077) > 0.999999    # SCHR mutant: 77/1000 accepted on the runner
    assert 1 - nd.p_all_ok(5, 0.5) > 0.96             # power-loss mutant at the reduced N = 5


# --------------------------------------------------------------------------- secrets guard
@pytest.mark.parametrize("planted, reported", [
    ("deployment/ca/ca.env", "deployment/ca/ca.env"),
    ("certs/intermediate.key", "certs/intermediate.key"),
    ("certs/crl-db/index.txt", "certs/crl-db"),
    ("config/r3_benign_gate.json", "config/r3_benign_gate.json"),
    ("config/mosquitto/certs/crl.pem", "config/mosquitto/certs"),
    ("vlsi/reports/r3_cm_check_d_raw/ro.csv", "vlsi/reports/r3_cm_check_d_raw"),
    ("vlsi/reports/r3_drift_raw/x.npz", "vlsi/reports/r3_drift_raw")])
def test_guard_fails_on_planted_material(tmp_path, planted, reported):
    (tmp_path / "certs").mkdir()
    (tmp_path / "certs/.gitkeep").write_text("")
    assert nd.guard(tmp_path) == []
    p = tmp_path / planted
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x")
    assert nd.guard(tmp_path) == [reported]


def test_guard_passes_on_this_checkout_shape(tmp_path):
    (tmp_path / "certs").mkdir()
    (tmp_path / "certs/.gitkeep").write_text("")
    (tmp_path / "deployment/ca").mkdir(parents=True)
    (tmp_path / "deployment/ca/ca.env.example").write_text("HSM_PIN=\n")
    assert nd.guard(tmp_path) == []


# --------------------------------------------------------------------------- DOCKER_STACK switch
def _launcher_module():
    spec = importlib.util.spec_from_file_location("launcher_under_test", ROOT / "tests/integration/test_launcher.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_docker_stack_marker_is_host_only_unless_the_switch_is_on():
    mk = _launcher_module().docker_stack_mark
    assert mk({}).name == "host_only"
    assert mk({"ZT_CI": "1"}).name == "host_only"            # ci stays Docker-free
    assert mk({"ZT_DOCKER_STACK": "0"}).name == "host_only"
    assert mk({"ZT_DOCKER_STACK": "1", "ZT_CI": "1"}).name == "docker_stack"


def test_every_listed_launcher_test_carries_the_marker():
    src = (ROOT / "tests/integration/test_launcher.py").read_text()
    for n in nd.LAUNCHER_DOCKER_TESTS:
        head = src.split(f"def {n}(")[0].rsplit("\n\n\n", 1)[-1]
        assert "@DOCKER_STACK" in head, n
    assert src.count("@DOCKER_STACK") == len(nd.LAUNCHER_DOCKER_TESTS)


def test_good_set_is_not_mutated_between_cases():
    assert copy.deepcopy(good_set()) == good_set()

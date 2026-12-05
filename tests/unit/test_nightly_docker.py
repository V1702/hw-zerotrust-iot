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

LAUNCHER = [f"test_launcher.{n}" for n in nd.LAUNCHER_DOCKER_TESTS]


def _junit(cases):
    rows = "".join(
        f'<testcase classname="tests.integration.test_launcher" name="{n}" time="1">{body}</testcase>'
        for n, body in cases)
    return f'<testsuites><testsuite name="pytest" tests="{len(cases)}">{rows}</testsuite></testsuites>'


def good_set():
    names = [n if n != "test_startup_fails_closed_when_the_token_volume_is_absent" else f"{n}[{a}]"
             for n in nd.LAUNCHER_DOCKER_TESTS for a in (["--check", "--serve"]
             if n == "test_startup_fails_closed_when_the_token_volume_is_absent" else [None])]
    checks = {k: {"pass": True, "tier": "SW-MEASURED", "evidence": {}} for k in (
        "ca_one_hierarchy_signing_through_hsm", "negatives_all_rejected_and_every_control_demonstrated",
        "verdicts_identical_to_the_r1_path_on_the_same_captures", "hsm_unavailable_fails_closed")}
    checks["fuzz_1000_mutations_0_accepted"] = {"pass": True, "tier": "SW-MEASURED", "evidence": {
        "n_mutations": 1000, "accepted": 0, "clopper_pearson_95_upper_bound": 0.003}}
    checks["valid_replayed_records_1000_all_accepted"] = {"pass": True, "tier": "MEASURED-HW", "evidence": {
        "records": 961, "accepted": 961}}
    checks["latency_schr_verify_p99_under_gate"] = {"pass": True, "tier": "SW-MEASURED",
                                                    "evidence": {"p99": 3.2}}
    pl_runs = [{"summary": {"phase": "after_ack", "crashed": True, "acked": True, "pass": True}}] * 34
    return {
        "feasibility.json": {"captures": 31, "windows": 961, "replay_n": 961},
        "launcher.xml": _junit([(n, "") for n in names] + [("test_check_is_the_default_action", "")]),
        "schr.json": {"exit_code": 0, "raw": {"checks": checks}},
        "schr_mutant.json": {"points": ["step6_digest"], "check": {
            "pass": False, "evidence": {"n_mutations": 1000, "accepted": 83}}},
        "powerloss_on.json": {"no_recovery_mutation": False, "runs": pl_runs, "summary": {
            "crash_points": 34, "crashed": 34, "acked_then_crash_points": 34,
            "acked_then_crash_points_lost": 0, "acked_revocations_lost": 0, "fail": 0, "all_pass": True}},
        "powerloss_mut.json": {"no_recovery_mutation": True, "runs": pl_runs[:5], "summary": {
            "crash_points": 5, "crashed": 5, "acked_then_crash_points": 5,
            "acked_then_crash_points_lost": 5, "fail": 5, "all_pass": False}},
        "crash.json": {"summary": {"runs": 34, "post_commit": 34, "post_commit_pass": 34,
                                   "acked_but_lost": 0, "revocations_lost": 0, "all_pass": True,
                                   "ack_ms": {"p99": 103.5}}},
        "crash_mut.json": {"summary": {"runs": 34, "post_commit": 34, "post_commit_pass": 0,
                                       "acked_but_lost": 0, "revocations_lost": 34, "all_pass": False}},
    }


def write(tmp_path, files, skip=()):
    for name, body in files.items():
        if name not in skip:
            (tmp_path / name).write_text(body if isinstance(body, str) else json.dumps(body))
    return tmp_path


def failed(tmp_path, files, skip=()):
    return [line["name"] for line in nd.evaluate(write(tmp_path, files, skip)) if not line["pass"]]


def test_a_healthy_run_passes(tmp_path):
    assert failed(tmp_path, good_set()) == []


def test_main_writes_report_and_exits_zero_only_when_every_correctness_line_passes(tmp_path, capsys):
    write(tmp_path, good_set())
    assert nd.main(["judge", "--dir", str(tmp_path)]) == 0
    rep = json.loads((tmp_path / "report.json").read_text())
    assert rep["failed"] == [] and "not evidence" in rep["timing_note"]
    (tmp_path / "crash.json").unlink()
    assert nd.main(["judge", "--dir", str(tmp_path)]) == 1


@pytest.mark.parametrize("name", sorted(good_set()))
def test_a_missing_output_fails_by_name(tmp_path, name):
    assert failed(tmp_path, good_set(), skip=(name,))


@pytest.mark.parametrize("body", ['<failure message="x"/>', '<error message="x"/>', '<skipped message="host_only"/>'])
def test_a_launcher_test_that_fails_errors_or_is_skipped_fails(tmp_path, body):
    s = good_set()
    s["launcher.xml"] = s["launcher.xml"].replace(
        'name="test_serve_answers_health_over_a_real_socket" time="1">',
        f'name="test_serve_answers_health_over_a_real_socket" time="1">{body}')
    assert failed(tmp_path, s) == ["launcher_docker_stack_tests"]


def test_a_launcher_test_that_never_ran_fails(tmp_path):
    s = good_set()
    s["launcher.xml"] = s["launcher.xml"].replace("test_bare_invocation_is_identical_to_check", "renamed")
    assert failed(tmp_path, s) == ["launcher_docker_stack_tests"]


def test_a_fuzz_false_accept_fails(tmp_path):
    s = good_set()
    c = s["schr.json"]["raw"]["checks"]["fuzz_1000_mutations_0_accepted"]
    c["pass"], c["evidence"]["accepted"] = False, 1
    assert failed(tmp_path, s) == ["schr_fuzz_1000_0_accepted"]


def test_fewer_fuzz_records_than_1000_fails_even_if_the_harness_says_pass(tmp_path):
    s = good_set()
    s["schr.json"]["raw"]["checks"]["fuzz_1000_mutations_0_accepted"]["evidence"]["n_mutations"] = 999
    assert failed(tmp_path, s) == ["schr_fuzz_1000_0_accepted"]


def test_a_replay_shorter_than_the_feasible_n_fails(tmp_path):
    s = good_set()
    s["schr.json"]["raw"]["checks"]["valid_replayed_records_1000_all_accepted"]["evidence"]["records"] = 900
    assert failed(tmp_path, s) == ["schr_replay_n_of_n_accepted"]


def test_any_other_failed_correctness_check_or_harness_crash_fails(tmp_path):
    s = good_set()
    s["schr.json"]["raw"]["checks"]["hsm_unavailable_fails_closed"]["pass"] = False
    assert failed(tmp_path, s) == ["schr_harness_correctness_checks"]
    s = good_set()
    s["schr.json"]["raw"]["harness_error"] = "RuntimeError: boom"
    assert "schr_harness_correctness_checks" in failed(tmp_path, s)


def test_a_failed_timing_check_is_informational_only(tmp_path):
    s = good_set()
    s["schr.json"]["raw"]["checks"]["latency_schr_verify_p99_under_gate"]["pass"] = False
    lines = nd.evaluate(write(tmp_path, s))
    assert [line["name"] for line in lines if not line["pass"]] == []
    info = [line for line in lines if line["name"] == "info_latency_schr_verify_p99_under_gate"]
    assert info and info[0]["tier"] == "CI host, informational, not evidence"


def test_a_schr_mutant_that_is_not_caught_fails(tmp_path):
    s = good_set()
    s["schr_mutant.json"]["check"]["pass"] = True
    s["schr_mutant.json"]["check"]["evidence"]["accepted"] = 0
    assert failed(tmp_path, s) == ["control_schr_mutant_verifier_turns_fuzz_red"]


def test_a_lost_acked_write_under_power_loss_fails(tmp_path):
    s = good_set()
    s["powerloss_on.json"]["summary"].update(acked_then_crash_points_lost=1, all_pass=False, fail=1)
    assert failed(tmp_path, s) == ["durability_powerloss_34_of_34_post_ack"]


def test_fewer_than_34_post_ack_points_or_a_point_that_never_crashed_fails(tmp_path):
    for k, v in (("acked_then_crash_points", 33), ("crashed", 33)):
        s = good_set()
        s["powerloss_on.json"]["summary"][k] = v
        assert failed(tmp_path, s) == ["durability_powerloss_34_of_34_post_ack"], k


def test_a_powerloss_mutant_that_does_not_fail_fails(tmp_path):
    s = good_set()
    s["powerloss_mut.json"]["summary"].update(acked_then_crash_points_lost=0, all_pass=True, fail=0)
    assert failed(tmp_path, s) == ["control_powerloss_norecovery_fails"]


def test_a_sigkill_loss_or_a_pre_commit_run_fails(tmp_path):
    s = good_set()
    s["crash.json"]["summary"].update(revocations_lost=1, post_commit_pass=33, all_pass=False)
    assert failed(tmp_path, s) == ["durability_sigkill_window_all_post_commit_recover"]
    s = good_set()
    s["crash.json"]["summary"].update(post_commit=33)
    assert failed(tmp_path, s) == ["durability_sigkill_window_all_post_commit_recover"]


def test_a_sigkill_mutant_that_does_not_fail_fails(tmp_path):
    s = good_set()
    s["crash_mut.json"]["summary"].update(revocations_lost=0, all_pass=True, post_commit_pass=34)
    assert failed(tmp_path, s) == ["control_sigkill_norecovery_fails"]


def test_replay_n_is_all_windows_up_to_1000():
    assert nd.replay_n(961) == 961 and nd.replay_n(5000) == 1000 and nd.replay_n(0) == 0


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

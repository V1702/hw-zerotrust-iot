#!/usr/bin/env python3
"""C-04 nightly Docker stack: secrets guard, replay feasibility, the SCHR mutant run and the verdict.

    nightly_docker.py guard              fail (exit 1) on CA material, certs or PUF raw data in the checkout
    nightly_docker.py feasibility        count replayable MEASURED-HW windows -> JSON with replay_n
    nightly_docker.py fuzz-mutant        IN the r2 gateway container: g_fuzz through a mutant verifier
    nightly_docker.py r2-stage ID N [CMD...]   run the R2 lab (run_r2.run_main); exit with the producer's outcome
    nightly_docker.py judge --dir D      judge D (written by nightly-docker.sh); exit 1 on any FAIL

Every judged line is a CI stack regression check on a GitHub runner: never durability, latency or gate
evidence (PR_ACCEPTANCE B5). A SIGKILL run with no kill inside the window is UNOBSERVED, not PASS.

The verdict judges correctness only. Timing (latency, p99, rates) on a GitHub runner is logged as
"CI host, informational, not evidence" and never gates (issue #25, ruling 5). Writes nothing under
results/ (append-only, stamped separately). Every token, PIN and CA in this job is TEST-GRADE.
"""
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

#: the 8 @DOCKER_STACK tests in tests/integration/test_launcher.py (9 items: one is parametrised)
LAUNCHER_DOCKER_TESTS = (
    "test_check_exits_zero_and_reports_ready",
    "test_bare_invocation_is_identical_to_check",
    "test_serve_answers_health_over_a_real_socket",
    "test_serve_reports_ready_with_the_resolved_model_config",
    "test_serve_still_requires_a_bearer_on_a_protected_route",
    "test_serve_arms_the_monitoring_pipeline",
    "test_production_startup_signs_with_the_docker_ca_token",
    "test_startup_fails_closed_when_the_token_volume_is_absent",
)
FUZZ_N = 1000
POWERLOSS_POST_N = 34
#: the SCHR negative control: the feature-digest check off, so the "stats" mutation class gets through
SCHR_MUTANT_POINTS = ["step6_digest"]
TIMING_TIER = "CI host, informational, not evidence"

#: present in a fresh checkout = leaked or planted; this job makes its own TEST-GRADE material later
GUARDED = ("deployment/ca/ca.env", "config/r3_benign_gate.json", "config/mosquitto/certs",
           "vlsi/reports/r3_cm_check_d_raw", "vlsi/reports/r3_drift_raw")


def guard(root: Path) -> list[str]:
    root = Path(root)
    bad = [g for g in GUARDED if (root / g).exists()]
    certs = root / "certs"
    if certs.is_dir():
        bad += [f"certs/{p.name}" for p in certs.iterdir() if p.name != ".gitkeep"]
    return sorted(bad)


def replay_n(windows: int) -> int:
    """All admissible windows, capped at the registered 1000; never padded (ruling 2)."""
    return min(windows, FUZZ_N)


def feasibility() -> dict:
    from deployment.r1 import r1_harness as H      # sets process env only; nothing is started
    from models.robustness import live_traffic_run as L
    H.REPO = ROOT                                   # the harness reads /repo inside its container
    c = H.benign_corpus(L)
    windows = sum(len(L.windows_from_capture(p)) for p in c["paths"])
    return {"tier": "MEASURED-HW captures tracked in git", "files_per_dir": c["files_per_dir"],
            "captures": c["n_unique_admissible"], "rejected": len(c["rejected"]),
            "windows": windows, "replay_n": replay_n(windows)}


def fuzz_mutant() -> int:
    """Run the harness's own fuzz check against a verifier with one check disabled; it must go red."""
    import traceback
    from deployment.r2 import mutants as MU, r2_harness as R2
    try:
        R2.init_token_once()
        gw = R2.H.Gateway()
        ctx = R2.Ctx(gw)
        gw.puf.nonces._rate_max = 10 ** 9         # as the harness does for its bulk groups
        from core.zerotrust import schr
        mod = MU.load_mutant(MU.SCHR, SCHR_MUTANT_POINTS, "c04")
        # the copy defines its own SchrParseError, but schr_v2/v3 raise the production class: bind it, or
        # the mutant crashes on a malformed frame instead of rejecting it (hosted run 47576874120)
        mod.SchrParseError = schr.SchrParseError
        ctx.svc.verifier = mod.SchrVerifier(ctx.cfg, gw.puf, gw.r2store)
        R, C = {}, {}
        R2.g_fuzz(ctx, R, C)
        out = {"points": SCHR_MUTANT_POINTS, "check": C["fuzz_1000_mutations_0_accepted"]}
    except Exception:                             # noqa: BLE001 -- recorded; the judge fails on it
        out = {"points": SCHR_MUTANT_POINTS, "error": traceback.format_exc()[-3000:]}
    (R2.OUT / "ci_schr_mutant.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, default=str)[:3000])
    return 0


# --------------------------------------------------------------------------- the r2 stage
def _run_main(run_id, sha, extra_env, command):
    from deployment.r2 import run_r2
    return run_r2.run_main(run_id, sha=sha, extra_env=extra_env, command=command)


def r2_stage_rc(r: dict, command: bool) -> int:
    """The exit code of an r2 stage, so stages.txt records whether the PRODUCER completed.

    The harness exits 3 when any check fails; a run whose only failed checks are latency_* (CI-host
    timing, informational) is classified 0 here, every other failure keeps a non-zero code. A harness
    run (no command) must also have written its JSON."""
    if r.get("error") or not isinstance(r.get("exit_code"), int):
        return 1
    rc = r["exit_code"]
    if command:
        return rc
    raw = r.get("raw")
    if not isinstance(raw, dict):
        return rc or 1
    failed = [k for k, v in raw.get("checks", {}).items() if v.get("pass") is not True]
    if rc == 3 and not raw.get("harness_error") and failed and all(k.startswith("latency_") for k in failed):
        return 0
    return rc


def r2_stage(argv: list[str]) -> int:
    import os
    run_id, n, cmd = int(argv[0]), argv[1], argv[2:]
    r = _run_main(run_id, os.environ["ZT_R1_GIT_SHA"], {"ZT_R2_REPLAY_N": n}, cmd or None)
    print(r.get("log_tail", ""))
    print(json.dumps({k: v for k, v in r.items() if k not in ("raw", "log_tail")}, default=str)[:4000])
    rc = r2_stage_rc(r, bool(cmd))
    print(f"[r2-stage] run {run_id}: driver exit {r.get('exit_code')}, error {r.get('error')} -> stage rc {rc}")
    return rc


# --------------------------------------------------------------------------- judging
#: the 9 launcher items, by exact JUnit name (one test is parametrised)
LAUNCHER_ITEMS = tuple(
    f"{n}[{a}]" if n == "test_startup_fails_closed_when_the_token_volume_is_absent" else n
    for n in LAUNCHER_DOCKER_TESTS
    for a in (("--check", "--serve") if n == "test_startup_fails_closed_when_the_token_volume_is_absent" else ("",)))
#: every non-timing r2_harness check besides fuzz and replay: the 19 named checks + the 20 negative cases
#: (tests/unit/test_nightly_docker.py keeps this in step with deployment/r2/r2_harness.py and r2_cases.py)
SCHR_REQUIRED = (
    "ca_one_hierarchy_signing_through_hsm", "ca_refuses_to_start_without_one", "revocation_single_ledger",
    "puf_keys_in_hsm_token_not_in_database", "cert_extension_present_kept_on_renewal_issuance_needs_proof",
    "pre_r2_nonce_only_forgery_rejected_at_head", "hardware_trust_requires_valid_fresh_schr_and_valid_puf_proof",
    "jwt_carries_schr_counter_and_config_digest", "negatives_all_rejected_and_every_control_demonstrated",
    "verdicts_identical_to_the_r1_path_on_the_same_captures", "concurrent_submissions_exactly_one_accepted",
    "stale_schr_auto_downgrades_to_degraded_within_t", "stale_schr_quarantines_jwt_revoked_nft_element_readback",
    "restore_needs_operator_and_a_fresh_valid_schr", "invalid_record_quarantines_only_on_an_authenticated_channel",
    "token_refresh_refused_unless_a_newer_valid_schr_exists",
    "revoked_zeroises_verifier_keys_and_revokes_certificate", "hsm_unavailable_fails_closed",
    "nonce_issue_limit_enforced_after_bulk_groups",
) + tuple(f"negative_{i}" for i in (
    "N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09", "N10", "N11", "N13", "N13b", "N14", "N15",
    "N12", "N16", "N17", "N18", "N12b"))
FUZZ_CHECK, REPLAY_CHECK = "fuzz_1000_mutations_0_accepted", "valid_replayed_records_1000_all_accepted"
#: a stage that produces judged data must exit 0; a control stage must run and exit non-zero (it fails)
PRODUCER_STAGES = ("ca_setup", "launcher", "schr", "schr_mutant", "crash", "powerloss_count", "powerloss_on")
CONTROL_STAGES = ("crash_mut", "powerloss_mut")
POWERLOSS_MUT_N = 5
REPLAY_TIER = "SW-MEASURED replay"
#: every result here is a CI stack regression check on a GitHub runner, never durability or gate evidence (B5)
SCOPE = "CI stack regression, not evidence"
#: rule names switched off by the per-rule mutation tests only; always empty in a real run
DISABLED: set = set()


def line(name, target, actual, rules: dict, tier, info=False, unobserved=False) -> dict:
    failed = sorted(k for k, ok in rules.items() if not ok and k not in DISABLED)
    status = "INFO" if info else "FAIL" if failed else "UNOBSERVED" if unobserved else "PASS"
    return {"name": name, "target": target, "actual": actual, "status": status, "pass": status != "FAIL",
            "failed_rules": failed, "rules": sorted(rules), "tier": tier, "info": info}


def p_all_ok(n: int, p_bad: float) -> float:
    """Operating characteristic of an all-of-n gate (0 of n bad): P(pass) when each item is bad with p_bad."""
    return (1.0 - p_bad) ** n


def _load(d: Path, name: str):
    try:
        v = json.loads((d / name).read_text())
        return v if isinstance(v, dict) else {"_error": f"{name}: not an object"}
    except (OSError, ValueError) as e:
        return {"_error": f"{name}: {type(e).__name__}"}


def _err(x: dict) -> dict:
    return {"error": x["_error"]} if "_error" in x else {}


def _stages(d: Path) -> list[dict]:
    rc = {}
    f = d / "stages.txt"
    for ln in (f.read_text().splitlines() if f.exists() else []):
        parts = ln.split()
        if len(parts) >= 2 and parts[1].startswith("rc="):
            rc[parts[0]] = int(parts[1][3:]) if parts[1][3:].lstrip("-").isdigit() else None
    rules = {f"stage_{s}_exit_0": rc.get(s) == 0 for s in PRODUCER_STAGES}
    rules |= {f"stage_{s}_ran_and_failed": isinstance(rc.get(s), int) and rc[s] != 0 for s in CONTROL_STAGES}
    return [line("stages_complete", "every producer stage exits 0; every control stage runs and exits non-zero",
                 rc, rules, SCOPE)]


def _feasibility(d: Path) -> tuple[list[dict], object]:
    f = _load(d, "feasibility.json")
    n, w = f.get("replay_n"), f.get("windows")
    rules = {"replay_n_is_every_window_capped_at_1000": isinstance(w, int) and w > 0 and n == replay_n(w)}
    return [line("feasibility_replay_n", "replay N = every admissible window of the tracked captures, <= 1000",
                 {k: f.get(k) for k in ("captures", "rejected", "windows", "replay_n")} | _err(f), rules,
                 "MEASURED-HW captures (counted, not replayed)")], n


def _launcher(d: Path) -> list[dict]:
    try:
        cases, xml_err = list(ET.parse(d / "launcher.xml").getroot().iter("testcase")), None
    except (OSError, ET.ParseError) as e:                # nothing ran: every item is missing
        cases, xml_err = [], type(e).__name__
    names = [c.get("name", "") for c in cases if c.get("name", "").split("[")[0] in LAUNCHER_DOCKER_TESTS]
    bad = sorted(c.get("name") for c in cases if c.get("name") in names
                 and any(c.find(t) is not None for t in ("failure", "error", "skipped")))
    missing = [n for n in LAUNCHER_ITEMS if n not in names]
    rules = {"launcher_every_item_ran": not missing,
             "launcher_no_unexpected_or_duplicate_item": len(names) == len(set(names))
             and set(names) <= set(LAUNCHER_ITEMS),
             "launcher_none_failed_errored_or_skipped": not bad}
    return [line("launcher_docker_stack_tests", f"exactly the {len(LAUNCHER_ITEMS)} @DOCKER_STACK items, all pass",
                 f"{len(names) - len(bad)}/{len(LAUNCHER_ITEMS)} passed; failed/skipped {bad}; never ran {missing}"
                 + (f"; launcher.xml {xml_err}" if xml_err else ""),
                 rules, f"SW-MEASURED ({SCOPE})")]


def _schr(d: Path, n_replay) -> list[dict]:
    r = _load(d, "schr.json")
    raw = r.get("raw") or {}
    checks = raw.get("checks", {})
    err = r.get("_error") or r.get("error") or raw.get("harness_error")
    fz = checks.get(FUZZ_CHECK, {})
    fe = fz.get("evidence", {})
    rp = checks.get(REPLAY_CHECK, {})
    re_ = rp.get("evidence", {})
    timing = {k: v for k, v in checks.items() if k.startswith("latency_")}
    other = {k: v for k, v in checks.items() if k not in timing and k not in (FUZZ_CHECK, REPLAY_CHECK)}
    missing = [k for k in SCHR_REQUIRED if k not in other]
    failed = sorted(k for k, v in other.items() if v.get("pass") is not True)
    out = [
        line("schr_fuzz_1000_0_accepted", f"{FUZZ_N} mutated records, 0 accepted",
             f"{fe.get('n_mutations')} mutated, {fe.get('accepted')} accepted, 95% upper bound "
             f"{fe.get('clopper_pearson_95_upper_bound')}",
             {"fuzz_harness_pass": fz.get("pass") is True, "fuzz_n_is_1000": fe.get("n_mutations") == FUZZ_N,
              "fuzz_0_accepted": fe.get("accepted") == 0}, f"SW-MEASURED ({SCOPE})"),
        line("schr_replay_n_of_n_accepted", f"{n_replay}/{n_replay} valid replayed records accepted",
             f"{re_.get('accepted')}/{re_.get('records')}, harness tier {rp.get('tier')}",
             {"replay_harness_pass": rp.get("pass") is True,
              "replay_records_eq_n": isinstance(n_replay, int) and re_.get("records") == n_replay,
              "replay_accepted_eq_n": isinstance(n_replay, int) and re_.get("accepted") == n_replay,
              "replay_tier_is_sw_replay": str(rp.get("tier", "")).startswith(REPLAY_TIER)},
             f"{REPLAY_TIER} of MEASURED-HW captures ({SCOPE})"),
        line("schr_harness_correctness_checks",
             f"all {len(SCHR_REQUIRED)} required non-timing r2_harness checks present and passing, no harness error",
             f"{len(other) - len(failed)}/{len(other)} pass; missing {missing}; error {err}; failed {failed}",
             {"schr_no_harness_error": not err, "schr_every_required_check_present": not missing,
              "schr_every_non_timing_check_passes": bool(other) and not failed}, f"SW-MEASURED ({SCOPE})"),
    ]
    out += [line(f"info_{k}", "logged only", v.get("evidence"), {}, TIMING_TIER, info=True)
            for k, v in sorted(timing.items())]
    return out


def _schr_mutant(d: Path) -> list[dict]:
    m = _load(d, "schr_mutant.json")
    c = m.get("check", {})
    ev = c.get("evidence", {})
    acc = ev.get("accepted")
    return [line("control_schr_mutant_verifier_turns_fuzz_red",
                 f"fuzz check FAILS with {SCHR_MUTANT_POINTS} disabled",
                 f"check pass={c.get('pass')}, {acc}/{ev.get('n_mutations')} mutated records accepted; "
                 f"{m.get('_error') or m.get('error')}",
                 {"schr_mutant_ran_without_error": not (m.get("_error") or m.get("error")),
                  "schr_mutant_is_the_registered_point": m.get("points") == SCHR_MUTANT_POINTS,
                  "schr_mutant_full_1000": ev.get("n_mutations") == FUZZ_N,
                  "schr_mutant_check_failed": c.get("pass") is False,
                  "schr_mutant_accepted_some": isinstance(acc, int) and acc > 0},
                 "SW-MEASURED (mutation control)")]


def _pl_keys(s: dict) -> dict:
    return {k: s.get(k) for k in ("crash_points", "crashed", "acked_then_crash_points",
                                  "acked_then_crash_points_lost", "acked_revocations_lost", "fail", "all_pass")}


def _powerloss(d: Path) -> list[dict]:
    on, mut = _load(d, "powerloss_on.json"), _load(d, "powerloss_mut.json")
    s, m = on.get("summary", {}), mut.get("summary", {})
    return [
        line("regression_powerloss_34_of_34_post_ack",
             f"{POWERLOSS_POST_N}/{POWERLOSS_POST_N} post-ack crash points crash and recover, 0 acked writes lost",
             _pl_keys(s) | _err(on),
             {"pl_on_recovery_on": on.get("no_recovery_mutation") is False, "pl_on_all_pass": s.get("all_pass") is True,
              "pl_on_34_crash_points": s.get("crash_points") == POWERLOSS_POST_N,
              "pl_on_every_point_crashed": s.get("crashed") == POWERLOSS_POST_N,
              "pl_on_every_point_acked_before_crash": s.get("acked_then_crash_points") == POWERLOSS_POST_N,
              "pl_on_0_points_lost": s.get("acked_then_crash_points_lost") == 0,
              "pl_on_0_revocations_lost": s.get("acked_revocations_lost") == 0, "pl_on_0_fail": s.get("fail") == 0},
             f"SW-MEASURED, emulated power loss ({SCOPE})"),
        line("control_powerloss_norecovery_fails",
             f"the no-recovery mutant, {POWERLOSS_MUT_N} post-ack points, loses acked writes",
             _pl_keys(m) | _err(mut),
             {"pl_mut_recovery_off": mut.get("no_recovery_mutation") is True,
              "pl_mut_5_crash_points": m.get("crash_points") == POWERLOSS_MUT_N,
              "pl_mut_every_point_crashed": m.get("crashed") == POWERLOSS_MUT_N,
              "pl_mut_every_point_acked_before_crash": m.get("acked_then_crash_points") == POWERLOSS_MUT_N,
              "pl_mut_lost_some": isinstance(m.get("acked_then_crash_points_lost"), int)
              and m["acked_then_crash_points_lost"] > 0,
              "pl_mut_not_all_pass": m.get("all_pass") is False},
             "SW-MEASURED (mutation control)"),
    ]


def _crash(d: Path) -> list[dict]:
    on, mut = _load(d, "crash.json"), _load(d, "crash_mut.json")
    s, m = on.get("summary", {}), mut.get("summary", {})
    keys = ("runs", "killed", "window_kills_landed", "completed_before_kill", "post_commit", "post_commit_pass",
            "acked_but_lost", "revocations_lost")
    runs = s.get("runs")
    ok_runs = isinstance(runs, int) and runs > 0
    landed = s.get("window_kills_landed")
    return [
        line("regression_sigkill_window_all_post_commit_recover",
             "every run post-commit and recovered, 0 revocations lost; UNOBSERVED if no kill landed in the window",
             {k: s.get(k) for k in keys} | _err(on),
             {"kill_recovery_on": on.get("no_recovery_mutation") is False, "kill_all_pass": s.get("all_pass") is True,
              "kill_post_commit_eq_runs": ok_runs and s.get("post_commit") == runs,
              "kill_post_commit_pass_eq_runs": ok_runs and s.get("post_commit_pass") == runs,
              "kill_0_revocations_lost": s.get("revocations_lost") == 0, "kill_0_acked_lost": s.get("acked_but_lost") == 0,
              "kill_counts_add_up": ok_runs and isinstance(s.get("killed"), int)
              and s.get("killed") + (s.get("completed_before_kill") or 0) == runs
              and isinstance(landed, int) and 0 <= landed <= s["killed"]},
             f"SW-MEASURED, SIGKILL ({SCOPE})", unobserved=not (isinstance(landed, int) and landed > 0)),
        line("control_sigkill_norecovery_fails", "the no-recovery mutant, same run count, loses revocations",
             {k: m.get(k) for k in keys} | _err(mut),
             {"kill_mut_recovery_off": mut.get("no_recovery_mutation") is True,
              "kill_mut_not_all_pass": m.get("all_pass") is False,
              "kill_mut_same_runs": ok_runs and m.get("runs") == runs,
              "kill_mut_lost_some": isinstance(m.get("revocations_lost"), int) and m["revocations_lost"] > 0},
             "SW-MEASURED (mutation control)"),
    ] + [line("info_sigkill_ack_ms", "logged only", s.get("ack_ms"), {}, TIMING_TIER, info=True)]


def evaluate(d: Path) -> list[dict]:
    d = Path(d)
    feas, n = _feasibility(d)
    return (_stages(d) + feas + _launcher(d) + _schr(d, n) + _schr_mutant(d) + _powerloss(d) + _crash(d))


def stage_seconds(d: Path) -> dict:
    f = Path(d) / "stages.txt"
    return dict(ln.split(" ", 1) for ln in f.read_text().splitlines() if " " in ln) if f.exists() else {}


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "guard":
        bad = guard(ROOT)
        print(f"[guard] {'FAIL: present in the checkout: ' + ', '.join(bad) if bad else 'clean'}")
        return 1 if bad else 0
    if cmd == "feasibility":
        print(json.dumps(feasibility()))
        return 0
    if cmd == "fuzz-mutant":
        return fuzz_mutant()
    if cmd == "r2-stage" and len(argv) >= 3:
        return r2_stage(argv[1:])
    if cmd == "judge" and len(argv) == 3 and argv[1] == "--dir":
        d = Path(argv[2])
        lines = evaluate(d)
        bad = [x["name"] for x in lines if x["status"] == "FAIL"]
        rep = {"lines": lines, "failed": bad, "unobserved": [x["name"] for x in lines if x["status"] == "UNOBSERVED"],
               "stage_seconds": stage_seconds(d), "scope": SCOPE,
               "timing_note": "every latency/rate figure and stage time here is from a GitHub runner: "
                              "a cost figure, informational, not evidence (different host)",
               "test_grade": "the CA, SoftHSM tokens and PINs were generated in the job: TEST-GRADE"}
        (d / "report.json").write_text(json.dumps(rep, indent=1, default=str))
        for x in lines:
            print(f"{x['status']:10} {x['tier']:60} {x['name']}: {x['actual']}"
                  + (f" FAILED RULES {x['failed_rules']}" if x["failed_rules"] else ""))
        n = [x for x in lines if not x["info"]]
        print(f"\n{sum(x['status'] == 'PASS' for x in n)}/{len(n)} correctness lines PASS, "
              f"{len(rep['unobserved'])} UNOBSERVED, {len(bad)} FAIL ({SCOPE})")
        return 1 if bad else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

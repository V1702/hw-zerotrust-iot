#!/usr/bin/env python3
"""C-04 nightly Docker stack: secrets guard, replay feasibility, the SCHR mutant run and the verdict.

    nightly_docker.py guard              fail (exit 1) on CA material, certs or PUF raw data in the checkout
    nightly_docker.py feasibility        count replayable MEASURED-HW windows -> JSON with replay_n
    nightly_docker.py fuzz-mutant        IN the r2 gateway container: g_fuzz through a mutant verifier
    nightly_docker.py judge --dir D      judge D (written by nightly-docker.sh); exit 1 on any correctness FAIL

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


# --------------------------------------------------------------------------- judging
def line(name, target, actual, ok, tier, info=False) -> dict:
    return {"name": name, "target": target, "actual": actual, "pass": bool(ok), "tier": tier, "info": info}


def _load(d: Path, name: str):
    try:
        return json.loads((d / name).read_text())
    except (OSError, ValueError) as e:
        return {"_error": f"{name}: {type(e).__name__}"}


def _launcher(d: Path) -> list[dict]:
    try:
        cases = ET.parse(d / "launcher.xml").getroot().iter("testcase")
    except (OSError, ET.ParseError) as e:
        return [line("launcher_docker_stack_tests", "9/9 passed", f"launcher.xml: {type(e).__name__}",
                     False, "SW-MEASURED")]
    ran = {}
    for c in cases:
        base = c.get("name", "").split("[")[0]
        if base in LAUNCHER_DOCKER_TESTS:
            ok = not any(c.find(t) is not None for t in ("failure", "error", "skipped"))
            ran[c.get("name")] = ok
    missing = [n for n in LAUNCHER_DOCKER_TESTS if not any(k.split("[")[0] == n for k in ran)]
    bad = sorted(k for k, ok in ran.items() if not ok)
    passed = sum(ran.values())
    return [line("launcher_docker_stack_tests", f"all {len(LAUNCHER_DOCKER_TESTS)} @DOCKER_STACK tests pass",
                 f"{passed}/{len(ran)} items passed; failed/skipped {bad}; never ran {missing}",
                 not bad and not missing, "SW-MEASURED")]


def _schr(d: Path, n_replay) -> list[dict]:
    r = _load(d, "schr.json")
    raw = r.get("raw") or {}
    checks = raw.get("checks", {})
    err = r.get("_error") or r.get("error") or raw.get("harness_error")
    fz = checks.get("fuzz_1000_mutations_0_accepted", {})
    fe = fz.get("evidence", {})
    rp = checks.get("valid_replayed_records_1000_all_accepted", {})
    re_ = rp.get("evidence", {})
    timing = {k: v for k, v in checks.items() if k.startswith("latency_")}
    other = {k: v for k, v in checks.items() if k not in timing    # fuzz and replay have their own lines
             and k not in ("fuzz_1000_mutations_0_accepted", "valid_replayed_records_1000_all_accepted")}
    out = [
        line("schr_fuzz_1000_0_accepted", f"{FUZZ_N} mutated records, 0 accepted",
             f"{fe.get('n_mutations')} mutated, {fe.get('accepted')} accepted, 95% upper bound "
             f"{fe.get('clopper_pearson_95_upper_bound')}",
             fz.get("pass") is True and fe.get("n_mutations") == FUZZ_N and fe.get("accepted") == 0,
             "SW-MEASURED"),
        line("schr_replay_n_of_n_accepted", f"{n_replay}/{n_replay} valid replayed records accepted",
             f"{re_.get('accepted')}/{re_.get('records')}",
             rp.get("pass") is True and isinstance(n_replay, int) and n_replay > 0
             and re_.get("records") == n_replay and re_.get("accepted") == n_replay,
             "SW-MEASURED replay of MEASURED-HW captures"),
        line("schr_harness_correctness_checks", "every non-timing r2_harness check passes, no harness error",
             f"{sum(v.get('pass') is True for v in other.values())}/{len(other)} pass; error {err}; failed "
             f"{sorted(k for k, v in other.items() if v.get('pass') is not True)}",
             not err and other and all(v.get("pass") is True for v in other.values()), "SW-MEASURED"),
    ]
    out += [line(f"info_{k}", "logged only", v.get("evidence"), True, TIMING_TIER, info=True)
            for k, v in sorted(timing.items())]
    return out


def _schr_mutant(d: Path) -> list[dict]:
    m = _load(d, "schr_mutant.json")
    c = m.get("check", {})
    acc = c.get("evidence", {}).get("accepted")
    return [line("control_schr_mutant_verifier_turns_fuzz_red",
                 f"fuzz check FAILS with {SCHR_MUTANT_POINTS} disabled",
                 f"check pass={c.get('pass')}, {acc} mutated records accepted; {m.get('_error') or m.get('error')}",
                 c.get("pass") is False and isinstance(acc, int) and acc > 0, "SW-MEASURED (mutation control)")]


def _powerloss(d: Path) -> list[dict]:
    on, mut = _load(d, "powerloss_on.json"), _load(d, "powerloss_mut.json")
    s, m = on.get("summary", {}), mut.get("summary", {})
    return [
        line("durability_powerloss_34_of_34_post_ack",
             f"{POWERLOSS_POST_N}/{POWERLOSS_POST_N} post-ack crash points recover, 0 acked writes lost",
             {k: s.get(k) for k in ("crash_points", "crashed", "acked_then_crash_points",
                                    "acked_then_crash_points_lost", "acked_revocations_lost", "fail")}
             | ({"error": on["_error"]} if "_error" in on else {}),
             on.get("no_recovery_mutation") is False and s.get("all_pass") is True
             and s.get("acked_then_crash_points") == POWERLOSS_POST_N
             and s.get("acked_then_crash_points_lost") == 0 and s.get("fail") == 0
             and s.get("crashed") == s.get("crash_points"),
             "SW-MEASURED (emulated power loss)"),
        line("control_powerloss_norecovery_fails", "the no-recovery mutant loses acked writes (reduced N)",
             {k: m.get(k) for k in ("crash_points", "acked_then_crash_points", "acked_then_crash_points_lost")}
             | ({"error": mut["_error"]} if "_error" in mut else {}),
             mut.get("no_recovery_mutation") is True and m.get("all_pass") is False
             and (m.get("acked_then_crash_points_lost") or 0) > 0,
             "SW-MEASURED (mutation control)"),
    ]


def _crash(d: Path) -> list[dict]:
    on, mut = _load(d, "crash.json"), _load(d, "crash_mut.json")
    s, m = on.get("summary", {}), mut.get("summary", {})
    keys = ("runs", "killed", "window_kills_landed", "completed_before_kill", "post_commit", "post_commit_pass",
            "acked_but_lost", "revocations_lost")
    return [
        line("durability_sigkill_window_all_post_commit_recover",
             "every run post-commit and recovered, 0 revocations lost",
             {k: s.get(k) for k in keys} | ({"error": on["_error"]} if "_error" in on else {}),
             s.get("all_pass") is True and s.get("revocations_lost") == 0 and s.get("acked_but_lost") == 0
             and isinstance(s.get("runs"), int) and s.get("runs") > 0
             and s.get("post_commit") == s.get("runs") == s.get("post_commit_pass"),
             "SW-MEASURED (SIGKILL)"),
        line("control_sigkill_norecovery_fails", "the no-recovery mutant loses revocations",
             {k: m.get(k) for k in keys} | ({"error": mut["_error"]} if "_error" in mut else {}),
             m.get("all_pass") is False and (m.get("revocations_lost") or 0) > 0,
             "SW-MEASURED (mutation control)"),
    ] + [line("info_sigkill_ack_ms", "logged only", s.get("ack_ms"), True, TIMING_TIER, info=True)]


def evaluate(d: Path) -> list[dict]:
    d = Path(d)
    feas = _load(d, "feasibility.json")
    n = feas.get("replay_n")
    return ([line("feasibility_replay_n", "replay N computed from the tracked MEASURED-HW captures",
                  {k: feas.get(k) for k in ("captures", "windows", "replay_n", "_error")},
                  isinstance(n, int) and 0 < n <= FUZZ_N, "MEASURED-HW captures (counted)")]
            + _launcher(d) + _schr(d, n) + _schr_mutant(d) + _powerloss(d) + _crash(d))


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
    if cmd == "judge" and len(argv) == 3 and argv[1] == "--dir":
        d = Path(argv[2])
        lines = evaluate(d)
        bad = [x["name"] for x in lines if not x["pass"]]
        rep = {"lines": lines, "failed": bad, "stage_seconds": stage_seconds(d),
               "timing_note": "every latency/rate figure and stage time here is from a GitHub runner: "
                              "a cost figure, informational, not evidence (different host)",
               "test_grade": "the CA, SoftHSM tokens and PINs were generated in the job: TEST-GRADE"}
        (d / "report.json").write_text(json.dumps(rep, indent=1, default=str))
        for x in lines:
            print(f"{'INFO' if x['info'] else 'PASS' if x['pass'] else 'FAIL':5} {x['tier']:42} {x['name']}: "
                  f"{x['actual']}")
        n = [x for x in lines if not x["info"]]
        print(f"\n{len(n) - len(bad)}/{len(n)} correctness lines PASS")
        return 1 if bad else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

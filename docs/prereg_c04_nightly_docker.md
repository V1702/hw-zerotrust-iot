# C-04 Nightly Docker: registration of the CI stack regression checks

Issue #25. Registered 2026-12-06, in a docs-only commit, before the hosted run it governs.
Code it governs: `scripts/ci/nightly_docker.py` (judge), `scripts/ci/nightly-docker.sh` (stages),
`.github/workflows/nightly-docker.yml`, at the commit before this one.

## Scope (what these checks are, and are not)

Every check below is a **CI stack regression check** on a GitHub-hosted runner. It answers one question:
does the Docker stack still behave correctly after a change? It is never durability, latency, rate or
gate evidence (PR_ACCEPTANCE B5). The SoftHSM CA, tokens and PINs are TEST-GRADE, made inside the job.

Tiers:
- captures counted by the feasibility step: MEASURED-HW (counted, not replayed)
- the replay verdict: SW-MEASURED replay (of MEASURED-HW captures), never gate evidence (B2)
- launcher, SCHR fuzz and harness checks: SW-MEASURED, CI stack regression
- power-loss: SW-MEASURED, emulated power loss, CI stack regression
- SIGKILL: SW-MEASURED, SIGKILL, CI stack regression
- mutation controls: SW-MEASURED (mutation control)
- every latency, p99 and rate figure: CI host, informational, not evidence. Never judged.

## Thresholds and where they come from

The targets are #25's "done when" list and the owner's rulings 2-4 on the C-04 prompt. All were set before
any hosted data existed. Nothing below is changed after data.

| line | target | rules (all must hold) |
|---|---|---|
| `stages_complete` | every producer stage exits 0; every control stage runs and exits non-zero | `stage_<s>_exit_0` for ca_setup, launcher, schr, schr_mutant, crash, powerloss_count, powerloss_on; `stage_<s>_ran_and_failed` for crash_mut, powerloss_mut |
| `feasibility_replay_n` | replay N = every admissible window of the captures tracked in git, capped at 1000; never padded (ruling 2) | `replay_n_is_every_window_capped_at_1000` |
| `launcher_docker_stack_tests` | exactly the 9 `@DOCKER_STACK` items (8 tests, one parametrised), each passes | `launcher_every_item_ran`, `launcher_no_unexpected_or_duplicate_item`, `launcher_none_failed_errored_or_skipped` |
| `schr_fuzz_1000_0_accepted` | 1000 mutated records, 0 accepted | `fuzz_harness_pass`, `fuzz_n_is_1000`, `fuzz_0_accepted` |
| `schr_replay_n_of_n_accepted` | N/N valid replayed records accepted | `replay_harness_pass`, `replay_records_eq_n`, `replay_accepted_eq_n`, `replay_tier_is_sw_replay` |
| `schr_harness_correctness_checks` | all 39 required non-timing r2_harness checks present and passing (19 named + 20 negative cases) | `schr_no_harness_error`, `schr_every_required_check_present`, `schr_every_non_timing_check_passes` |
| `control_schr_mutant_verifier_turns_fuzz_red` | with `step6_digest` disabled, the same 1000-record fuzz check FAILS | `schr_mutant_ran_without_error`, `schr_mutant_is_the_registered_point`, `schr_mutant_full_1000`, `schr_mutant_check_failed`, `schr_mutant_accepted_some` |
| `regression_powerloss_34_of_34_post_ack` | 34/34 post-ack crash points crash and recover, 0 acked writes lost (ruling 3) | `pl_on_recovery_on`, `pl_on_all_pass`, `pl_on_34_crash_points`, `pl_on_every_point_crashed`, `pl_on_every_point_acked_before_crash`, `pl_on_0_points_lost`, `pl_on_0_revocations_lost`, `pl_on_0_fail` |
| `control_powerloss_norecovery_fails` | the no-recovery mutant at the reduced N = 5 loses acked writes (ruling 4) | `pl_mut_recovery_off`, `pl_mut_5_crash_points`, `pl_mut_every_point_crashed`, `pl_mut_every_point_acked_before_crash`, `pl_mut_lost_some`, `pl_mut_not_all_pass` |
| `regression_sigkill_window_all_post_commit_recover` | every run post-commit and recovered, 0 revocations lost | `kill_all_pass`, `kill_post_commit_eq_runs`, `kill_post_commit_pass_eq_runs`, `kill_0_revocations_lost`, `kill_0_acked_lost`, `kill_counts_add_up` |
| `control_sigkill_norecovery_fails` | the no-recovery mutant, same run count, loses revocations | `kill_mut_not_all_pass`, `kill_mut_same_runs`, `kill_mut_lost_some` |

Outcomes: a line is FAIL if any rule fails, and any FAIL makes the job red. The SIGKILL line is
**UNOBSERVED**, not PASS, when no kill landed inside the publish window (`window_kills_landed == 0`). UNOBSERVED
does not turn the job red: a GitHub runner often finishes a run before the kill lands, so this check's
window coverage is thin. The power-loss line is the main durability regression check.

## Operating characteristic (coded as `p_all_ok` in `nightly_docker.py`, unit-tested)

Each all-of-n line passes with probability (1 - p)^n when each item is independently bad with probability p.

| line | n | P(pass), healthy (p = 0) | P(pass) with a defect |
|---|---|---|---|
| SCHR fuzz, 0 of 1000 accepted | 1000 | 1.0 | p = 0.01: 4.3e-5; p = 0.003 (the 95 % bound): 0.050; p = 0.001: 0.37 |
| replay, N of N accepted | 961 | 1.0 | 1 % false rejects: 6.4e-5 |
| power-loss, 34 of 34 recover | 34 | 1.0 | 10 % of points lose a write: 0.028; 5 %: 0.18 |
| SCHR mutant control goes red | 1000 | - | P(red) at the 7.7 % accept rate seen on the runner: > 0.999999 |
| power-loss mutant control goes red | 5 | - | P(red) = 0.97 if half the points lose a write; observed: all 5 lost |

Every line can pass (P = 1.0 when healthy), and every line fails a systematic defect. A defect rarer than
about 1 in 1000 records can still pass the fuzz line. That is the stated limit of a 1000-record regression
check, not a claim about the verifier.

Unit tests (`tests/unit/test_nightly_docker.py`):
- one planted defect per rule, failing exactly that rule;
- the same defect passing when that rule alone is switched off (per-rule mutation control, D2);
- a coverage test: every rule the judge emits has its own defect;
- the OC bounds above;
- `SCHR_REQUIRED` kept in step with `deployment/r2/r2_harness.py` and `r2_cases.py`.

## Data plan

The governed data is the first hosted Nightly Docker run on the commit that contains this file. Its job log
and the judge output are committed as the stamped result. Earlier hosted runs on PR #71
(47573002281, 47576874120, 47580160964, 47582440716, 47584703441) are development iterations under an
earlier judge; they are listed, not used as evidence.

A FAIL on the registered run is recorded as FAIL. There is no rerun-until-green: a red run is debugged, and
any fix is a new code commit, which needs this registration's rules to be re-run on the new head.

Not covered: a timed run (owner decision 2026-12-06); replay inputs that are laptop-only (`p2_fp_runs`,
`p5_live_runs`); power-loss pre-ack points (`--n 40`).

## Amendment 1 (2026-12-06, before the next governed run)

Reason: the second review of PR #71 (REJECT, head bba869e) found two paths the judge did not enforce. The
targets above are unchanged; this adds rules that make the existing targets enforceable. It is registered in a
docs-only commit before the hosted run that it governs. The runs listed in the data plan above, and 47619524635
(the stamped run at 3d3fd16), predate it.

1. **The SCHR stages report the producer's outcome.** `nightly-docker.sh` runs `nightly_docker.py r2-stage`, whose
   exit code is `r2_stage_rc`:
   - 1 if the R2 lab never reached the harness (`error`), or the harness wrote no JSON;
   - the harness exit code otherwise. The one exception is exit 3 when the only failed checks are `latency_*`
     (CI-host timing, informational): that is classified 0.
   - For the mutant stage (a command, no harness JSON), the command's exit code.

   `stages_complete` (rules `stage_schr_exit_0`, `stage_schr_mutant_exit_0`) therefore fails when the nested
   producer failed. Tests: `test_r2_stage_rc_keeps_every_producer_failure` (9 cases) and the runner-level
   `test_the_r2_stage_cli_returns_the_nested_driver_failure` (a driver exiting 23 gives stage rc 23).
2. **SIGKILL recovery mode is enforced on both reports.** New rules:
   - `kill_recovery_on`: the normal report has `no_recovery_mutation` false;
   - `kill_mut_recovery_off`: the control has it true.

   Each has its own planted defect and per-rule switch-off test. Swapping or dropping the flags fails
   (`test_review2_*`).

The judge now has 53 rules. The operating characteristic above is unchanged: both rules are identity checks,
P(pass) = 1 when the run is configured as registered and 0 when it is not.

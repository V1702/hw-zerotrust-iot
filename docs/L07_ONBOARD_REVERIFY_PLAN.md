# L-07 (#8) on-board re-verification: staged plan

Read with `docs/prereg_r3_l07_reverify.md` (criteria, record contract) and `docs/r3_board_session_preflight.md`.
This file is a plan. It registers nothing and authorises no board time.

## Rules that do not bend

1. **Use the merged judges.** `vlsi/r3/host/reverify_l07.py` and `config/r3_reverify_l07.json` as merged into `phase-r3-fixes`
   by the pre-work PR. No rewrite, no private copy of a rule, no `keep` mask or threshold in the harness. A judge that
   looks wrong is fixed before data, through review; after data it is not touched.
2. **A night stop is only safe at a registered session boundary.** An unplanned power loss or reprogramming is a STOP
   (pre-flight section 7). So the day boundaries below, and what is redone at the start of each day (program, calibrate),
   are written into the registration **before** any data.
3. FAIL, INCONCLUSIVE and NOT-EVALUABLE all mean STOP, with no retry on that bitstream.

## Checkpoints and saved results

- Reuse the pattern of `vlsi/r3/host/r3_session.py`: detached process (PID logged), `start` / `resume RAW`, one raw
  `.jsonl` per segment, flushed and fsynced line by line, a checkpoint with the raw's sha256 after every block,
  one retry per block, analysis separate from acquisition.
- Never append to a manifest-listed raw file. Append each finished raw to the manifest and commit it alone (Git LFS)
  before the next segment starts.
- Analysis reads committed raw files only and can be rerun at any time, so a crash in analysis costs no board time.
- Before the first board data, the harness passes the replay tests of pre-flight section 5 (cut file, changed byte,
  counter behind checkpoint, double resume).
- Each day ends with `L07_STATUS.md` (outside the run checkout): segment done, raw sha256, verdict, next command.
  The next day starts by reading it.

## Stages (desk, no board)

| Stage | Work | Checkpoint |
|---|---|---|
| S0 | Verify the code: `git merge-base --is-ancestor 91c6e12 HEAD` succeeds (pre-work, #107); run the L-07 tests (`tests/unit/test_reverify_l07*.py`) | test counts |
| S1 | Owner rulings (list below); decide the day boundaries and what each day redoes | written ruling |
| S2 | Harness, under its own backlog issue (a harness PR cannot close #8): one segment per row below; v2 harness for checks C and D; records exactly as the draft's "Record contract"; replay and crash tests | merged PR |
| S3 | Registration commit (docs only), OC restamp at the harness commit, docs-only harness pin (D-13 order as written in the draft) | commits |

## Harness (C-40): B1 only

`python -m vlsi.r3.host.l07_session {start|run} B1 | resume RAW | smoke`, then `python -m vlsi.r3.host.l07_analyze RAW`.
B2..B6 are not built and are refused (#111, C-41).

Host error vs STOP: a board that does not answer in time or does not reach its state (`TimeoutError`), or a re-read
enrol response that differs from the enrolment commitment, is a final STOP. Everything else (programming tool, serial
link, register bus error, ID mismatch) is a host error: exit 4, one `resume` per block, then STOP. The acknowledge wait is
2 s, so a stalled host can cause a STOP: run nothing else. A resume from another checkout, with another board or other
build files is refused and writes nothing.

## Board days (ESTIMATE, from the 6698a72d campaign, ±30 %; not measured on the new bitstream)

Source: `docs/r3_rebuild_scope_DRAFT.md` section 3, plus 4 h for the second reference cycle (D-7). Total about 32 h.
No day needs the laptop overnight.

| Day | Segment | Hours | Can it pause inside? |
|---|---|---|---|
| B1 | ring lock (from the build export, no board), PUF enrolment + 20 boots | 3 | between boots, if registered |
| B2 | calibration blk_sel 0 and 3, fail-closed, recal refusal, nonces, XADC pairs | 4 to 6 | between block sizes |
| B3 | Phase A, then check E (stimulus pre-check, 72 judged minutes) | 5 | between the two |
| B4 | checks C (and A to C time budget of the scope doc) | up to 6 | between blocks |
| B5 | check D, 24 boots | 8 | between boots, if registered |
| B6 | reference-ring cancellation, 2 cycles | 8 + warm-up | **no**: 480 one-minute slots on one time origin, at most 9 missing |
| close | analysis, verdicts, docs, PR that closes #8 | desk | yes |

The scope doc budgets checks A to C together; the draft judges only C, D and E, so B4 may be shorter.
Start B6 early in the day, on AC power, lid open, sleep off.

## Carried from C-09 (issue #8 comment)

1. One record per one-minute slot for reference cancellation: `m`, `t_min`, `T`, `y`. Ring lock uses 17 keys (16 + `u_ref`).
2. Check E stimulus d = -12 counts (owner to confirm). Check the stimulus reaches the floor before the judged minutes.
3. Record the calibration centre; L-08 needs it for `smoke.b0_range` (#9).
4. Record benign false-ALARM minute flags, in order, with no gate; L-09 needs them (#10).
5. D-13 order for registration, harness, restamp, pin.

## Harness work known to be missing

- `cm_check_d.py` hard-codes the 6698a72d calibration path; the check C and D harnesses load the v1 configs.
- Nothing yet writes the L-07 records; the on-die == replay comparison for check E is untested.

## Owner rulings needed before registration

- Check E floor 10.25 (blk 0) / 4.25 (blk 3), NOT-EVALUABLE = STOP, stimulus pre-check (all PROPOSED).
- Settle rule: skip the first 12 minutes of each 30-minute plateau (PROPOSED). It assumes a thermal time constant near
  5 min, which is unmeasured. If a temperature-only bring-up (no judged data) shows the rig much slower, amend before data.
- Check E stimulus -12; D-11, D-12, D-13 pin location, D-14.

## If stuck

Stop the segment, keep the raw, write what happened in `L07_STATUS.md`, ask the owner. Never reprogram to recover,
never edit a raw file, never change a rule after data.

## Prompt for the fresh L-07 session

**SUPERSEDED 2026-12-14:** the rulings below are given (`docs/prereg_r3_l07_reverify.md`). Start from `current_state.md` and PR #110; first step: re-review the fix commit.

```
Start L-07 (#8). First read docs/L07_ONBOARD_REVERIFY_PLAN.md, the #8 comments,
docs/prereg_r3_l07_reverify.md and docs/r3_board_session_preflight.md.
Verify `git merge-base --is-ancestor 91c6e12 HEAD` and run the L-07 tests; if either fails, stop.
Use the merged judges as they are. Do not rewrite or copy them.
Ask me for the owner rulings listed in the plan before building anything that depends on them.
Then work stage by stage (S0..S3, B1..B6), one stage per session if that is cleaner. Every board
segment must be resumable from a committed, fsynced checkpoint, and end the day with L07_STATUS.md.
Address every carried item in the #8 comments inside this issue. No overnight runs.
No board time before registration, restamp and harness pin are committed.
```


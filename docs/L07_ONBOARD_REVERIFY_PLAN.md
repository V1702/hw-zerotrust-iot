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

## Harness (C-40, C-41): B1 and B2

`python -m vlsi.r3.host.l07_session {start|run} B1|B2 | resume RAW | smoke [B1|B2]`, then `python -m vlsi.r3.host.l07_analyze RAW`.
B3..B6 are not built and are refused (#111, C-41). A pin must name the segment in its `Segment` row: the B1 pin does not
pin B2, so the B2 pin (docs only, after the restamp) edits that row and is the commit HEAD must stay at.

Host error vs STOP: a board that does not answer in time or does not reach its state (`TimeoutError`), a re-read enrol
response that differs from the enrolment commitment, a probe CALIB the board will not take, a frozen or non-contiguous freeze
ring, a detector that acted under the probe, or more than 0.1 % bad ops is a final STOP. Everything else (programming tool,
serial link, register bus error, ID mismatch) is a host error: exit 4, one `resume` per block, then STOP. A device answer that a
judge scores (a refused or accepted CALIB, a nonce that did not lock, a sysmon read that failed) is written as data and the
segment goes on.

### B2 (calibration, fail-closed, recal, nonce, XADC)

Blocks (each programs the board itself; none reads another block's boot, so a resume never needs to attach):
`enrol` (re-enrolment, public values only, no `puf_enrol` record: only B1 judges it), `cal_0`, `cal_3`, `fc_uncal`,
`fc_no_con`, `fc_unlocked`, `prog_00..prog_23`, `xadc`. About 11 + 4 + 3 + 24 + 1 programmings.

- Calibration (correction 12): the probe CALIB (`r3_ref.probe_calib`, shared with the RTL-SIM testbench) carrying the
  programming's blk_sel; ops are the freeze ring's deviation word (= b0_diff), 20 ms bursts, last 2 records of each ring
  read dropped, `ok` ops only. The **centre** is the mean of one capture of 32768 ops; the judged `ops` are 32768 ops from a
  second, fresh programming (the judge's OC assumes the centre carries its own error). The centre is also written as
  `committed_calibration` (probe parameters without the nonce), which is what a later day reloads on its own nonce.
- `fc_uncal`, `fc_no_con`: as check C's `fail_closed_uncal` / `fail_closed_no_con`; `no_con` loads the probe (it has no c_on).
- `prog_NN`: before CALIB the output is closed and `pn_lock` is read; a CALIB carrying the previous programming's nonce
  (same blk_sel, so only the nonce differs; rebuilt from the raw on resume) must be refused; the fresh one must be trusted.
  The nonce read is the `nonce_distinct` record (one record serves both judges). blk_sel alternates 0, 3.
- `xadc`: 200 pairs (hw_sysmon over JTAG, XADC register), in a window of their own with no workload; Sysmon lives only in
  this block and is closed before any programming.
- Kept Vivado output: a failed programming writes its whole output (also a timeout's) to
  `vlsi/reports/r3_l07_raw/vivado_fail/program_<utc>.log` and names it in the error record.

### Two judge amendments made before any B2 data

Both are in `docs/prereg_r3_l07_amendment_b2_judges.md`: `unlocked_calib_refused` no longer needs `pn_lock` 0 (silicon cannot
show it with an acked CALIB), and the XADC sample counter is judged modulo 2^16 (the register wraps about every 0.27 s). The
harness records the register as read; nothing is unwrapped.

Next session (smoke, restamp, pin, B2 board day), in this order: merge this PR (the OC restamp must print identical: the judge amendments change no OC number); new run checkout;
`python -m vlsi.r3.host.l07_session smoke B2` (sysmon opens: first Vivado hw_manager session); OC restamp (about 10 min,
background, tree clean, code frozen before it); pin edit of the `Segment` row; `start B2` (about 4 to 6 h, AC in, lid open,
one host job only). The raw, its manifest and `results/r3/L07_B2_SHA256SUMS` travel in their own data PR, never in the PR
that holds the restamped OC file.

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

## Prompt for the fresh L-07 session (2026-12-15: smoke, restamp, pin, B1)

```
L-07 (#8) board session, segment B1 only. B2..B6 are not built (#111). Read first: docs/L07_ONBOARD_REVERIFY_PLAN.md,
docs/prereg_r3_l07_reverify.md (incl. corrections 12-15), docs/r3_board_session_preflight.md sections 4, 5, 7, the #8
comments, and docs/process/WORKFLOW.md + PR_ACCEPTANCE.md on origin/ops-workflow-ci-lfs.

HARNESS COMMIT = the merge commit of PR #110 on phase-r3-fixes.

SETUP (PowerShell, from the main checkout)
  git fetch origin
  $H = gh pr view 110 --json mergeCommit -q .mergeCommit.oid
  git worktree add ../wt-L07 -b L-07-r3-l07-board $H
  cd ../wt-L07
  git merge-base --is-ancestor 91c6e12 HEAD; if ($LASTEXITCODE) { throw "STOP: 91c6e12 is not an ancestor" }
  New-Item -ItemType Directory -Force vlsi\r3\build | Out-Null
  foreach ($f in "r3_prod.bit","r3_prod.bit.provenance.json","r3_enrol.bit","r3_enrol.bit.provenance.json","r3_prod_ring_loops.txt") { Copy-Item "..\wt-L06\vlsi\r3\build\$f" vlsi\r3\build\ }
  python -m pytest tests/unit/test_l07_session.py -q        # must pass, else stop

MY RULINGS
  Given 2026-12-14, all in docs/prereg_r3_l07_reverify.md. Board smoke test before the pin is allowed, about 30
  minutes: only to show the harness talks to the board, programs it, writes records with the right fields, stops and
  resumes. No verdicts, no comparing readings with thresholds, no changing any rule, threshold or config because of it.
  Output outside results/, labelled SMOKE - NOT EVIDENCE, never reused. A B1-only pin is allowed; B2+ get their own
  smoke and pin.

ORDER. Ask me before any step not listed.
 1. Host pre-flight (pre-flight section 4): AC in, lid open with lid action "do nothing", sleep never, no reboot
    pending, updates paused, 0 Docker containers, no Vivado open, board 210292B578F2A attached.
 2. SMOKE:  python -m vlsi.r3.host.l07_session smoke
    One command: enrol, one boot, deliberate stop, resume, one boot. About 23 programmings (estimate 8 to 10 min).
    Output: ..\L07_smoke. Success = exit 0. Report only that, and which record kinds were written.
 3. If it finds a harness bug: its own issue, branch, review and merge; then a new run checkout; then continue. No pin
    on a harness that failed smoke. A board or bitstream fault is not a harness bug: stop and tell me.
 4. OC RESTAMP (Python 3.13.14, numpy 2.4.2, scipy 1.17.1; duration not recorded):
      python -m vlsi.r3.host.prereg_oc_reverify
    Every field except git_sha and batch_nonce must equal the old result; must print identical, else STOP:
      python -c "import json,sys; a,b=[json.load(open(f,encoding='utf-8')) for f in sys.argv[1:]]; [x.pop(k) for x in (a,b) for k in ('git_sha','batch_nonce')]; print('identical' if a==b else 'STOP')" results/r3/91c6e12_20261214T142851Z_reverify_oc.json results/r3/<new file>
    Commit the new file alone. Then add results/retired/91c6e12_20261214T142851Z_reverify_oc.json, a "superseded" record in the same
    form as the other *_reverify_oc.json files there, and commit it.
 5. PIN (docs only): docs/prereg_r3_l07_amendment_harness_pin.md with: segment B1 only; harness commit $H; restamped OC
    file and batch_nonce; the smoke (date, exit code, "not evidence"). Commit, then push L-07-r3-l07-board.
    HEAD must stay at this commit, with no tracked change, until B1's last record.
 6. B1:
      $env:ZT_BATCH_NONCE = python -c "import secrets; print(secrets.token_hex(8))"     # record it in L07_STATUS.md
      python -m vlsi.r3.host.l07_session start B1
    It detaches and prints pid and log. READ THE LOG within a minute: a refusal by the child appears only there.
    Status: ..\L07_STATUS.md. Raw: vlsi/reports/r3_l07_B1_*.jsonl. Run nothing else on the host until the end record.
 7. RESUME, only after a host error (exit 4) or a crash, once per block, same checkout, same nonce. resume does not
    detach by itself, and losing its shell spends the block's one resume, so launch it separately:
      Start-Process python -ArgumentList '-m','vlsi.r3.host.l07_session','resume','vlsi\reports\<raw>.jsonl' -WindowStyle Hidden -RedirectStandardOutput ..\L07_resume.log -RedirectStandardError ..\L07_resume.err.log

STOP RULES (pre-flight section 7; no retry on this bitstream)
  Board power loss, any reprogramming the harness did not do, CPU-RESET, checkpoint sha mismatch, a second resume of one
  block, cycle counter behind the checkpoint, a TimeoutError from the board, enrol response differing from its
  commitment. Never reprogram to recover, never edit a raw file, never start a second B1 on this bitstream.
  Different from section 7: a resume from the wrong checkout or with wrong build files is REFUSED and writes nothing.

END OF DAY
  When the end record is written: add the raw and its .sha256.jsonl (vlsi/reports/r3_l07_*; raw goes to LFS), the log
  (git add -f), and results/r3/L07_B1_SHA256SUMS listing both .jsonl files; commit. Then
      python -m vlsi.r3.host.l07_analyze vlsi\reports\<raw>.jsonl
  commit the results/r3/*_l07_b1.json, run scripts/ci/precheck.py --base origin/phase-r3-fixes, open a PR
  ("Refs #8"), do not merge. Leave vlsi/reports/r3_l07_raw/ uncommitted and tell me what is in it. The board may be
  powered off after B1: a later day re-enrols (ruling 10). There is no B2 until #111 is done.
  A FAIL or a STOP is reported as it is; nothing is rerun.

CARRIED FROM #8 (all belong to #111 / #9 / #10 except the last)
  ref-cancellation one record per minute slot (m, t_min, T, y); check E stimulus d = -12 and floor pre-check; record the
  calibration centre (#9) and benign false-ALARM minute flags (#10); D-13 order: registration, harness, restamp, pin.

NOT TESTED
  Nothing in this harness has touched a board: real programming and register reads, the detached start, the host
  pre-flight on this run path, l07_analyze on a real raw, the LFS commit of a raw. Only B1 exists. No die-temperature or
  detector guard in B1. The harness does not record pre-registration blob hashes; the pin commit fixes them.
```

# R3 pre-registration hardening batch H1-H6 (EXPLORATORY; zero board hours; nothing registered)

**Commits:**

- 83ef04d: code. Suite 1826 passed, 16 skipped.
- 9f93187: data, `results/r3/83ef04d_20261103T134339Z_prereg_oc.json`, nonce 0b2e67a1b68b77de.
- This commit: docs.

No board, Vivado, synthesis or reprogramming was used. All pre-regs stay DRAFT.

## H1: Validator hardening (RC-R3-10-note-2), and RC-R3-10 ADOPTED

**Owner decision.** RC-R3-10 was APPROVED on 2026-11-03. Two entries were appended to `config/r3_amendments.json`:

- `RC-R3-10-ADOPTED`: status DRAFT to ADOPTED;
- `RC-R3-10-note-2`.

RC-R3-10 and RC-R3-10-note-1 are not edited.

**Change.** In `vlsi/r3/host/validate_stamps.py`, under `--data-commits-ok`:

- A path under `results/` or `vlsi/reports/` counts as data only with a data extension: `.json .jsonl .csv .bin
  .npz .png .svg .txt .log .rpt`, case-insensitive.
  - `.jsonl` is added to the owner's list because the R3 raw legs and `drift_raw_manifest.jsonl` are `.jsonl`.
  - Any other extension, or none, FAILs.
- The diff is `git diff --no-renames --raw -z`, parsed as NUL tokens. Any old or new mode outside 000000 / 100644
  FAILs: symlink 120000, gitlink 160000, executable 100755, or a mode flip.

**Tests** (`tests/unit/test_r3_validate_stamps.py`, 63 passed):

- Each refusal fails with its guard disabled. The mutations are `DATA_EXT = ("",)` and `mode_ok = True`.
- Accepts-good: each data extension; a plain add, modify and delete.
- Odd paths, planted index-only: `:x.py`, `results/:x.py`, `results/:x.json`, a space, a tab, a newline,
  `x.json.py`, `x.py.json`.

**Review** (rtl-formal-reviewer, verbatim summary): "No BLOCKING findings. I found no bypass that lets code ride a
data commit." Its non-blocking findings:

1. `split("\0:")` mis-splits a path that begins with ':'. It fails closed or crashes. **Fixed:** NUL-token walk,
   tested.
2. `text=True` decoding can crash on a non-UTF-8 path. Fail-closed. Not changed.
3. `.npz`, `.bin` and `.svg` can carry pickle or script. This is a policy limit of the owner's list, not a guard
   bug. Not changed.
4. Deleting a previously executable file under `results/` is a false reject. Conservative. Not changed.
5. Test gaps: odd paths and double extensions. **Added.**

## H2: Effect-ladder verdict check

See `docs/prereg_r3_effect_ladder_DRAFT.md` §3b.

- **The criteria are set and runnable with the block as the unit.** P(ON PASS | -164) = 1.000,
  P(ON PASS | 0) = 0.000 and P(OFF PASS | null) = 1.000.
- **With the minute as the unit, 30 pairs cannot reach the bounds.** That needs 72 on-minutes and 368 off-minutes.
- Window ALARM probabilities are a binomial MODEL of block hits: a 64-op ring cannot hold a 16-block window.
- The verdict check cannot pass at the registered d_min of -3, because the detector's minimum detectable shift is
  8.75.

## H3: Temp-step OC

The OC was NOT coded before this batch. It is coded now; see `docs/prereg_r3_temp_step_DRAFT.md` §4b.

- C1 has power 0.445 at k = 0.42 with ±1.5 °C steps. **Fix: ±2.0 °C, power 0.965.**
- C2a, the owner's k_up vs k_dn check, PASSES both planted hysteresis forms 100 % of the time. It cannot fail, so it
  is a defect. **PROPOSED replacement: C2b (approach direction).**

Test names and results: 8 passed in `tests/unit/test_r3_prereg_oc.py` at 83ef04d.

- `test_self_check`
- `test_exact_bounds_and_minute_n`
- `test_h2_verdict_check_fails_on_weak_on_and_noisy_off`
- `test_h2_vectorised_hits_match_judge`
- `test_h3_clean_k_and_lag_recovered`
- `test_h3_offset_hysteresis_fails_the_proposed_check_and_passes_the_owner_check`
- `test_h3_k_bar_fails_when_noise_is_too_large`
- `test_h3_heldout_fails_on_a_ratchet`

## H4: hw_sysmon resolution (MEASURED-HW leg 1, 32,158 readouts)

| °C | n | °C | n | °C | n | °C | n |
|---|---|---|---|---|---|---|---|
| 34.7 | 3 | 35.3 | 134 | 35.9 | 1552 | 36.5 | 4754 |
| 34.8 | 12 | 35.4 | 192 | 36.1 | 3164 | 36.7 | 4677 |
| 34.9 | 26 | 35.6 | 220 | 36.2 | 5895 | 36.8 | 1635 |
| 35.1 | 73 | 35.7 | 441 | 36.3 | 4758 | 36.9 | 168 |
| 35.2 | 115 | 35.8 | 916 | 36.4 | 3417 | 37.0 | 6 |

- 20 distinct values. 15 spacings are 0.1 °C and 4 are 0.2 °C. 35.0, 35.5, 36.0 and 36.6 never occur.
- The reachable set of the 7-series XADC 12-bit transfer, (code × 503.975 / 4096) - 273.15 rounded to 0.1, is
  **exactly** these 20 values. The 10-bit transfer (0.49 °C LSB) would give only 5 values.
- **Effective resolution: 1 LSB = 0.1230 °C.**
- The 0.1 °C logging does not hide the hardware LSB: it is finer, and the code is recoverable exactly. It does make
  the bins non-uniform (0.1 / 0.2).
- Readout-to-readout difference SD is 0.20 °C, so the per-readout noise is ≈ 0.14 °C (≈ 1.2 LSB).
- **Effect on the H3 k CI:** negligible. The quantisation is in the OC, and the errors-in-variables attenuation on
  minute means is about 1e-4.

## H5, H6

- `docs/r3_rebuild_scope_DRAFT.md` (DESIGNED-ONLY): ≈ 950 LUTs added, ≈ 21,900 / 24,450; the re-verification list;
  ≈ 52 board hours.
- `docs/r3_board_session_preflight.md`: the pre-flight checklist.

## Validator output, verbatim (before this docs commit, HEAD 9f93187)

```
$ python -m vlsi.r3.host.validate_stamps results/r3/83ef04d_20261103T134339Z_prereg_oc.json
FAIL results\r3\83ef04d_20261103T134339Z_prereg_oc.json 83ef04d922 0b2e67a1b68b77de git_sha 83ef04d922 != HEAD 9f93187ea1
VALIDATOR FAIL
$ validate_stamps (strict) planted_stale.json   [git_sha set to 78d8764]
FAIL ...planted_stale.json 78d87644a9 0b2e67a1b68b77de git_sha 78d87644a9 != HEAD 9f93187ea1
VALIDATOR FAIL
$ validate_stamps --data-commits-ok planted_stale.json
FAIL ...planted_stale.json 78d87644a9 0b2e67a1b68b77de git_sha 78d87644a9 is stale: 5 non-data paths changed since
VALIDATOR FAIL
$ validate_stamps --data-commits-ok results/r3/83ef04d_20261103T134339Z_prereg_oc.json
PASS results\r3\83ef04d_20261103T134339Z_prereg_oc.json 83ef04d922 0b2e67a1b68b77de
VALIDATOR PASS
```

The strict FAIL at 9f93187 is expected: strict passes only at the code commit, before the data commit. The
relaxed run after this docs commit is pasted in the session report and in the next stage doc.

## Not decided

- Registration.
- C2a vs C2b.
- The ±2.0 °C steps.
- The block vs minute unit for H2.
- Whether to rebuild.

---

# J batch (2026-11-03): owner decisions D1-D4, harness, registration (no board)

The owner decided D1-D4 on 2026-11-03. They are recorded append-only in `config/r3_amendments.json` as
RC-R3-10-note-2-D1, EL-D2, RC-R3-11 and SESSION-D4, and committed with the registration.

- **D1.** `.jsonl` is in the data-extension list.
- **D2.** The verdict check is minute-unit and on-side only, at 72 pairs, with NOT-EVALUABLE below the MDS of 8.75.
  The off-side criterion moves to the 24 h benign gate.
- **D3.** TEMP_SPAN is 4 °C. RC-R3-11 replaces the hysteresis rule.
- **D4.** The session starts only after a clean 2026-11-04 09:00 PKI run. This is a hard STOP pre-flight item.

## Commits

| commit | content |
|---|---|
| 019098c | code: `prereg_oc_r3.py` (EL-D2, RC-R3-11), `r3_session.py` harness, and both test files. Suite 1854 passed, 16 skipped |
| e820823 | data only: `results/r3/019098c_20261103T154237Z_prereg_oc.json`, nonce 3b78a3c36a03c3a6 |
| (this) | docs: effect-ladder §3b, temp-step §4b, session plan, pre-flight, this section |
| (next) | registration: the three drafts renamed, plus `config/r3_amendments.json` |

## OC (019098c, nonce 3b78a3c36a03c3a6)

The OC tables are in `docs/prereg_r3_effect_ladder_DRAFT.md` §3b and `docs/prereg_r3_temp_step_DRAFT.md` §4b.
Summary:

- **Effect ladder, verdict check:** PASS 1.000 at d ≤ -12. It is NOT-EVALUABLE at 0 and at -3. At -8.75 the
  split is PASS / FAIL / NOT-EVALUABLE 0.253 / 0.233 / 0.513.
- **Effect ladder, primary:** P(PASS) = 1.000 at -3 and 0.000 at 0.
- **Temp step C2 (RC-R3-11):** the null passes at 0.985-1.000; the ratchet at 0.015; the offset at 0.000. The
  retired rule passes both hystereses at 1.00.
- **C1** at k = 0.42 is 0.945.

## Session plan (J2)

- 15 blocks. Total 13.85 h (12.85 h powered); **14.35 h if the cooldown runs to its 1 h cap: FLAG, over 14 h.**
- 72 seeded pairs.
- Start ≥ 2026-11-04, after the PKI run: PKI check 09:15, power-off 09:45, programming 10:45, end ≈ 23:36
  (00:06 at the cap).

## Harness review (J4, reviewer agent, read-only)

Blocking findings, all fixed with regression tests before 019098c:

1. No guard ran at checkpoint time. An ALARM after the last readout of a block went unseen. Fixed:
   `test_alarm_only_at_checkpoint_time_is_a_stop`.
2. `head_check.ok` was ignored, so a moved HEAD ended with `end`. Fixed: it is a STOP with no `end` record
   (`test_head_moved_at_the_end_is_a_stop_not_an_end`).
3. The OC `readout_hits` used `np.add.reduceat`, which gave phantom hits on readouts with no complete block. Fixed
   with a cumsum difference (`test_readout_with_no_complete_block_has_zero_hits`).

Non-blocking findings fixed:

- 4: 2000 bootstrap draws for the approach CI.
- 6: dirty registered docs are refused.
- 10: the cycle-counter offset at programming is not a reprogram (`test_cycle_counter_offset_at_programming_is_not_a_reprogram`).
- 11: temperatures are carried across blocks.

Non-blocking findings open at 019098c (5, 7, 8, 9, 12 closed by C-27, see the batch L section below):

- 5: the lag fallback applies only to C2. Its sign is not directly tested; only the lag-3 null exercises it (0.985).
- 7: a resumed block replays from the plateau start, so the analysis must use the last attempt of each block.
- 8: bytes after the last checkpoint are unhashed. A torn trailing line means no resume. A crash before `programmed`
  leaves no STOP record.
- 9: there is no single-instance lock. Two harnesses on one board are excluded only by the pre-flight.
- 11 (part): blocks are under 1 h, and a burst can straddle a half-boundary.
- 12: the guard-off mutation switches off the whole guard function, not each rule.
- 13: no error was found in the minute check.

## Not decided

- Board session go: not authorised by this batch.
- Whether a rebuild follows.

## Batch L (C-27, issue #52): re-registration of Sessions A and B

c8e4ec5 is VOID (`REG-VOID-c8e4ec5`): its quoted OC result fails `--data-commits-ok` ("019098c97b is stale: 9 non-data
paths changed since") because the registration commit changed `config/r3_amendments.json` and tool files, which
`validate_stamps.after_stamp_ok` does not accept after a stamp. New chain, in this order:

| commit | content |
|---|---|
| e420671 | code + config: RC-R3-12, SESSION-K1, REG-VOID, Session A/B plans, findings 5/7/8/9/12, tests |
| next | data alone: `results/r3/e420671_20261203T195854Z_prereg_oc.json` (nonce bc0e3a4d749a8960) |
| next | docs: the three `_v2_DRAFT.md` files, pre-flight, this section, `current_state.md` |
| (owner) | registration: docs-only rename of the three drafts to `_v2.md`; not made by the builder |

Findings closed: 5 (lag sign tested directly), 7 (`final_attempt`), 8 (torn tail tolerated, STOP on failed programming and on
resume with no `programmed` record), 9 (OS-held lock), 12 (per-rule mutation switches). A reviewer finding in this batch: a
second resume at a later block reused `attempt = 1`; fixed (attempt is session-wide) with `test_two_crashes_in_different_blocks_get_distinct_attempts`.
Also fixed: three `test_r3_session` resume tests picked the `.sha256.jsonl` manifest as the raw file (glob order).
Open: finding 11 (a burst can straddle a half-boundary) stays with C-12 (#33).
OC: C1 (RC-R3-12) runnable (k 0: 0.98, k 0.42: 0.99, noise x2: 0.00); k 2.24 with a 3-min lag passes C1 only 0.785. The ladder
OC is identical to the voided one (K3).

## C-12 (issue #33): finding 11 (RC-R3-14, RC-R3-14-note-1)

Code c3aff0d and, after the review of PR #77, 4dc1083, before any Session B data. Evidence (SW-MEASURED replay, stamped,
raw logs hashed): `results/c12/4dc1083_20261206T170614Z_review_fix.json`. Nothing registered changed: thresholds, criteria, plan, seed, the registered
docs, the analysis code and the OC are untouched; both plan SHA-256s are unchanged (A `4d335fc0…`, B `ac33c956…`).

- Before: the harness chose the phase at a readout's start, so the last readout of a pair half ran past the half
  boundary. Replay of the recorded leg 1 readouts at scale 0.1 (SW-MEASURED replay, never evidence): 144 of 144
  boundaries straddled.
- After: a readout in a pair half starts only if it ends inside it, using the longest readout so far in the run as its
  length. Otherwise the harness waits, workload off, for the boundary (`r3_session._fits_half`). Same replay: 0
  straddles, and every one of the 144 halves still gets at least 10 readouts
  (`test_no_session_b_readout_straddles_a_half_boundary`). Rule switched off: the straddles return
  (`test_with_the_half_rule_off_readouts_straddle`). Session A has no pair phases, so its readouts are identical with
  the rule on and off (`test_the_half_rule_leaves_session_a_unchanged`).
- What that does NOT guarantee (review of PR #77, finding 1): the wait is a prediction from the longest earlier readout.
  A readout slower than every earlier one is admitted and can still end past its half (reads of 2.0, 2.0, 3.5 s in a
  6 s half: the third starts at 4.0 s and ends at 7.5 s). It was recorded as an ordinary readout of the old half;
  reproduced as a failing test before the fix.
- Fix (RC-R3-14-note-1): a pair-half readout whose actual end is past its half is tagged `overran_half` in the raw (kept,
  never dropped), and `r3_session.valid_readouts(recs)` is `final_attempt` without them. The C-11 analysis must read the
  raw through it. So the straddle is PREVENTED when the readout is no longer than the longest earlier one, and TAGGED and
  EXCLUDED when it is not; it is not eliminated. An overrun is not a STOP. A half can end up with fewer valid readouts;
  a pair whose half has none is not a complete pair. Both registered outcomes of the ladder pre-reg
  (`docs/prereg_r3_effect_ladder_v2.md`) then apply unchanged: fewer than 72 complete pairs is INCONCLUSIVE for the
  primary estimate, and fewer than 72 complete on-minutes is FAIL for the secondary verdict check. Handoff to C-11 (#32):
  the Session B analysis must read the raw through `valid_readouts()` and keep both rules. How many overruns a board
  session produces is unknown until Session B runs.
- Test change: `test_session_b_replay_stim_follows_the_pair_half` now runs at scale 0.02. At the suite's 0.004 a half
  is 0.24 s, shorter than one 0.41 s replay readout, so with the rule on no readout fits.
- Finding 13 needed no change. No harness review finding is left unaddressed; finding 11 is handled as above.
- Owner approval of RC-R3-14 and RC-R3-14-note-1 is NOT recorded here.

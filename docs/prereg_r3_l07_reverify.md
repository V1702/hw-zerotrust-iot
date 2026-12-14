# Pre-registration: L-07 (#8) on-board re-verification of the rebuilt bitstream

**Status: REGISTERED 2026-12-14** by owner ruling (all recommended), issue C-40 (#109) for #8. Plan: `docs/L07_ONBOARD_REVERIFY_PLAN.md`. Drafted under C-09 (#30): `docs/C09_R3_REVERIFY_PREREG_PLAN.md`. Where the text below says PROPOSED or "awaits the owner", the rulings here decide. Only this L-07 pre-registration is registered; the L-08 and L-09 drafts stay DRAFT.

## Owner rulings (2026-12-14, before any board data)

1. The criteria below are approved, with two reference-ring cycles (+4 h, D-7).
2. Check E stimulus: **waster on** (`stim_req` = 1, the only setting the chip has). d = -12 counts is the OC's example of an eligible effect, not a board setting. The waster's effect on b0_diff on this bitstream is unmeasured; the reference ring may cancel much of it.
3. Check E floor 10.25 (blk 0) / 4.25 (blk 3); NOT-EVALUABLE = STOP, no rerun on this bitstream.
4. The floor is re-derived on the L-07 calibration before any check E data. The registered floor stays in force; if the re-derived floor is higher, STOP check E before judged data. No config edit.
5. Check E pre-check: 10 minutes, not judged; |mean effect| must be at least floor + 2 counts (margin not derived). If short, halt before the judged minutes and ask the owner (not an automatic STOP).
6. Settle skip 12 minutes per plateau, registered with the thermal time constant unmeasured.
7. D-12 approved: NOT_REPRODUCED -> PASS; COMMON, CM_SPECIFIC -> FAIL; VOID, INCONCLUSIVE -> INCONCLUSIVE.
8. D-13 pin location: `docs/prereg_r3_l07_amendment_harness_pin.md`.
9. D-11 and D-14 stay open (L-09, L-08). L-07 still records the calibration centre and the benign minute flags.
10. Day boundaries: B1..B6 as in the plan, each a registered session boundary. Each day: re-enrol, program prod once, reload the committed calibration bound to that programming's nonce without re-measuring it. Only B1 judges enrolment. Reprogrammings that a segment registers (enrolment, the PUF, recalibration and check D boots) are not a STOP.
11. Check C and D calibrations follow their configs as written (committed and registered in `config/boards.yaml` before any evaluation op); the OC is restamped afterwards.

**Board smoke test (ruled 2026-12-14, allowed once before the harness pin):** about 30 minutes, only to show the harness talks to the board, programs it, writes records with the right fields, and stops and resumes. No judged data: no verdicts, no comparison of readings with thresholds, no change to any rule, threshold or config because of what it shows. Output goes outside `results/`, is labelled SMOKE - NOT EVIDENCE and is never reused. A bug it finds is fixed through its own issue, review and merge, then restamp and pin.

## Corrections before data (2026-12-14, after registration; no board data exists)

Found while building the harness (C-40): the freeze ring holds raw B0, while the rebuilt detector judges b0_diff. The owner replied "procced and do what is best for the project" to these four recommendations; they apply from here.

12. **Reading b0_diff** (calibration, ref_cancellation `y`, check C/D, check E pre-check): a probe CALIB (median 0, threshold above the b0_diff range, `con_q` = 0), so the ring's deviation word is b0_diff (RTL-SIM: `vlsi/r3/tb/test_l07_readout.py`; unmeasured on the board). Phase A stays on raw B0, uncalibrated, as registered. Under the probe the output is open and the detector cannot alarm: it never overlaps fail_closed or check E's judged minutes, and the "calibrated or output open = STOP" guard does not apply while it is loaded. blk_sel locks at a programming's first CALIB, so the probe carries that programming's blk_sel.
13. **Check E "on-die == replay"**: a block is up to 88 ops and the ring holds 64, so replay is of the chip's decision from the event ring's logged S, V and hit sequence. It checks the decision logic, not the sensor sums.
14. **Harness pin for B1 alone**, with a second pin before B2.
15. **Board smoke**: each pinned harness stage may have its own smoke before its pin, within the same limits.

## Registration header (filled at registration)

| Field | Value |
|---|---|
| Date registered | 2026-12-14 |
| Criteria frozen at | the commit that gives this file its registered name (`git log --diff-filter=A -- docs/prereg_r3_l07_reverify.md`) |
| Analysis code | `vlsi/r3/host/reverify_l07.py`, `oc_common.py`, `check_e_oc.py`, `prereg_oc_reverify.py` at `91c6e12` (full SHA in the OC result) |
| OC result | `results/r3/91c6e12_20261214T142851Z_reverify_oc.json`, batch_nonce `c3e22a250bb68d7f`, n_sim 10000, seed 20261207 |
| Config | `config/r3_reverify_l07.json`, `r3_cm_check_c_v2.json`, `r3_cm_check_d_v2.json` (sha256 in the OC result) |
| Board harness SHA | PENDING, pinned by the amendment in "Registration sequence" before the first data |
| Bitstreams (L-06 batch 4, b685634) | prod `90aae4d388bdf94a74f020ad53a829c7c29cbd5316b004e05a4c6d5c1fe59c4a`; enrol `5f547b33789fca19ec3f7592f3f29e91725bef12617f7b1f021353b335dffe4f`; keyleak is a mutation control, never judged here |
| Board | serial 210292B578F2A |
| Board time | about 32 h (28 h in the first draft, +4 h for the second reference-ring cycle, D-7) |

## Evidence tier (read this first)

Every probability below is **SW-SYNTHETIC**: planted effects on MEASURED-HW noise from the **old** bitstream 6698a72d (leg 1 and check D). The new bitstream's noise is unmeasured until L-07, so these figures bound the *gate design*, not the new hardware. `b0_diff` noise is scaled by sqrt(2) (conservative; no reference-ring noise is measured). L-04 raw (Session A STOPPED at block 5) and L-05 raw (owner exception OE-1) are committed but unanalysed, so they are not used. Deterministic gates carry no probability: each has planted-bad fixtures that must FAIL and a good fixture that must PASS.

## Criteria and OC

RUNNABLE (RC-R3-1) means P(PASS | registered minimum effect) >= 0.90 and P(PASS | null) <= 0.05 at >= 10,000 simulations.

| Check | Criterion | P(PASS \| min effect) | P(PASS \| null) | Runnable | Tier |
|---|---|---|---|---|---|
| ring_lock | exactly the 17 registered ring keys (0..15 and `u_ref`); every record names real LUTs and pins (non-empty strings); totals 51 LUTs, 68 pins, 13 fixed routes; both exports equal | fixtures: good PASS, 7 bad FAIL (moved, missing, extra, empty records, short LUT count, rogue key, `None` entries) | n/a | yes | SW-SYNTHETIC |
| puf_enrol | enrolled, helper written, key non-zero (enrol bitstream) | fixtures: good PASS, 3 bad FAIL | n/a | yes | SW-SYNTHETIC |
| puf_reliability | 20 boots, CP95 rule; detects a per-boot fail rate >= 0.139 (not a reliability figure) | 0.9802 | 0.0490 | yes | SW-SYNTHETIC |
| calibration | blk_sel 0 and 3, >= 32768 ops, mean tol 0.5, CI half-width <= 0.15, abs bound 0.6 | 1.0 | 0.0 (offset 0.6: 0.1011) | yes | SW-SYNTHETIC |
| phase_a | regime classification from `config/r3_regime_char.json#decision` | fixtures: good PASS, 4 bad FAIL | n/a | yes (mapping is D-12) | SW-SYNTHETIC |
| fail_closed | uncal refused, no C_on, unlocked calib refused | fixtures: good PASS, 3 bad FAIL | n/a | yes | SW-SYNTHETIC |
| recal_programming | 24 programmings, one rule broken at a time | fixtures: good PASS, 3 bad FAIL | n/a | yes | SW-SYNTHETIC |
| nonce_distinct | 24 programmings all distinct and non-zero | fixtures: good PASS, 4 bad FAIL | n/a | yes | SW-SYNTHETIC |
| xadc_vs_sysmon | \|bias\| <= 1.0 degC, >= 200 pairs | 1.0 | 0.0 (bias 1.5 degC) | yes | SW-SYNTHETIC |
| ref_cancellation (D-7) | **two** registered 8-plateau cycles (16 plateaus, 8 h); every plateau keeps >= 10 settled readings at its registered warm/base/cool level; the judge skips the first 12 minutes of each 30-minute plateau and ignores any mask in the record (PROPOSED; assumes a thermal time constant of about 5 min, unmeasured); at most 9 of 480 slots missing; a readout that never changes FAILs; k_hw <= 0.1, k upper <= 0.21 | **0.9875** (x sqrt(2) noise; 1.0 at x 1; 0.2 degC sensor noise on T) | 0.0 at k=0.42; 0.0364 at k=0.21 (0.0413 at x 1) | **yes** | SW-SYNTHETIC |
| check_c (v2) | registered `power_check` on the 6698a72d stand-in calibration | 1.0 | 0.0 | yes | SW-SYNTHETIC |
| check_d (v2) | same | 0.997 | 0.0 | yes | SW-SYNTHETIC |
| check_e | 72 on-die ALARM minutes (CP95 lower 0.95), on-die == replay on every minute, eligible effect at or above the floor (blk 0 10.25, blk 3 4.25; PROPOSED); non-boolean records FAIL | blk 0 **1.0**, blk 3 **1.0** at the eligible effect d = -12 | 0.0 at both (d = 0 is NOT-EVALUABLE) | **yes** | SW-SYNTHETIC |

**ref_cancellation.** The first draft (one cycle) gave 0.228 at k=0 and was not runnable. Two cycles meet both bars at the conservative sqrt(2) noise; the schedule coverage is now part of the judge (a trace that is full rank but lacks the registered plateaus returns INCONCLUSIVE). Added board time: +4 h.

**check_e.** The OC replays the registered rule offline at both rebuilt block sizes on a SYNTHETIC CONTIGUOUS op stream (`vlsi/r3/host/check_e_oc.py`, software only): the measured snapshots are ~1.3e7 cycles apart and hold 61 ops, so they cannot be joined into 88-op blocks. The stream keeps the measured op counts and op types and draws independent noise from the calibrated variance (no autocorrelation is claimed). Parity: `test_replay_matches_the_rebuilt_detector_reference_block_for_block` runs 900 streams (2 block sizes x 3 effects x 150) and compares, against `r3_ref.DetectorRef`, the per-block hit sequence AND the minute ALARM outcome: 0 disagreements. Two scales: the physical effect d is in b0 counts; the detector responds in noise-normalised units. The rebuilt path judges b0_diff (sqrt(2) x one ring's noise, calibrated on itself), so the detector sees d / sqrt(2) while the judged pair differences carry d. The stimulus is the eligible effect d = -12 counts, above both eligibility floors below (10.25 blk 0, 4.25 blk 3) in physical counts; its detector response is -8.49. At d = -12, 10000 sims per bar: P(PASS) 1.0 and null 0.0 at both block sizes and both scales. Rungs below the floor, including the old MDS rungs (d = -8.75 and -3.3 counts), return NOT-EVALUABLE with probability 1.0. A stimulus exactly at the floor is eligible only about half the time (P(PASS) about 0.5, P(FAIL) 0.0), because eligibility is judged on the observed effect. The on-die == replay equality is deterministic and has no offline OC; the on-die verdict path is untested until L-07. **Owner:** confirm d = -12 counts is the registered stimulus for check E.

**check_e eligibility floor (PROPOSED, replaces the one-ring MDS as the NOT-EVALUABLE line).** The registered MDS (8.75 / 3.3) was set for one ring's noise. Replaying the rule at x sqrt(2) over a 0.25-count grid (4 synthetic streams x 60 runs per point), no run alarmed on all 72 minutes up to 9.25 counts (blk 0) and 3.5 counts (blk 3) (OC result, `check_e.floor_derivation`), so a FAIL there would be a property of the noise, not of the chip. Floors 10.25 and 4.25 are the first grid points at which every run of every stream alarmed. The OC now also requires P(FAIL | effect at the floor) <= 0.05, and a planted defect (threshold x 3) FAILs at d = -12. The floor comes from stand-in noise: re-derive it on the L-07 calibration, before any check E data, and record it by amendment. Procedure (PROPOSED): `check_e_oc.floor_sweep` on the L-07 calibration; the floor is the first point of its 0.25-count grid at which every run of every stream alarms on all 72 minutes; if the grid has no such point, STOP. The call that feeds it L-07 data is harness work. NOT-EVALUABLE means check E is not met: STOP, no rerun on that bitstream (PROPOSED). The harness should confirm, before the judged 72 minutes, that the stimulus reaches the floor plus a margin (separate pre-check window, not judged; PROPOSED).

Limits stated in the result file: nonce_distinct cannot show more than about 7 bits of entropy from 24 reads and claims no entropy figure; phase_a classifies on point estimates; checks C/D `harness` is PENDING-L-07 and their OC is the old harness's own `power_check` on a stand-in calibration.

## Record contract (what the harness writes; the judges refuse anything else)

| Records | Fields and types |
|---|---|
| puf_reliability (one per boot) | `boot` int, unique; `bitstream_sha256` (prod); `key_is_zero` int 0/1; `ack_mac_ok` bool |
| puf_enrol | `bitstream_sha256` (enrol); `enrolled`, `helper_written`, `key_nonzero` bool |
| fail_closed | `rule` str; `bitstream_sha256` (prod); `ack`, `state` str; `ack_mac_ok` bool; `out_open`, `ct_released_delta`, `cm_bit`, `calibrated`, `pn_lock`, `ops` int |
| recal_programming / nonce_distinct (one per programming) | `programming` int, unique; `bitstream_sha256` (prod); `out_open_before_calib`, `pn_lock` int; `stale_calib_refused`, `fresh_calib_trusted` bool; `pnonce` int |
| ref_cancellation (arrays) | `m`: the scheduled slot index, 0 = first plateau start, one row per one-minute slot, at most 9 of 480 missing; `t_min`: reading time on the same origin, within 0.5 min of the slot centre; `T`: per-minute mean XADC degC; `y`: b0_diff |
| calibration (per blk_sel) | `ops`: array of per-op values, all finite, not all equal; `centre`: float |
| check_e | `on_die`, `replay`: lists of booleans, one per judged minute, equal length, at least 72; `primary_mean`: observed effect, counts; `blk_sel`: int 0 or 3 |
| check_c, check_d | the v2 harness is not built; its record format is that of the old harness's judge |
| phase_a | built by `phase_a_record()` from `regime_char.analyze` output |
| ring_lock | `rings_from_lock_tcl(r3_ro_loop.tcl)` against `rings_from_export(r3_<variant>_ring_loops.txt, fixed_nets(...))` |
| xadc_vs_sysmon | (xadc_c, sysmon_c, XADC sample counter int); a sensor that never changes fails |

Flags are booleans and counts or register bits are integers; neither stands in for the other. The judges for ring_lock, calibration, phase_a, ref_cancellation, xadc_vs_sysmon and check_e cannot see the bitstream: the harness calls `require_bitstream` on those.

## Corrections before registration (2026-12-14, after a pre-use test of the judges)

No data existed, so these are edits to the draft, not amendments. The judge trusted the record's settle mask (a hand-picked mask turned FAIL into PASS); benign timing could return INCONCLUSIVE; type slips gave false FAILs; copied records, frozen temperature sensors and a ring-lock record without registered counts could PASS; phase A could crash on a malformed record; a dead (never changing) calibration or reference readout could PASS; a wandering base temperature could PASS the plateau-level check; the first fix's slope-based settle rule returned INCONCLUSIVE on ordinary sensor noise and was replaced by the fixed skip before registration; check E could FAIL a working detector between the one-ring MDS and the floor above; r3 configs checked out as CRLF here, so their SHA-256 did not match the recorded one.

The staged, resumable on-board plan is `docs/L07_ONBOARD_REVERIFY_PLAN.md`.

**Harness work still open (#8):** the check D harness (`cm_check_d.py`) has the 6698a72d calibration path hard-coded and both check C and D harnesses load the v1 configs; a v2 harness is needed.

## Registration sequence (D-13, approved)

Issue #30 closes on a docs-only registration commit; #8 depends on #30, and the harness SHA exists only after the harness is built.

1. **Registration commit (docs only).** Registers these criteria against the analysis code and OC stamp above. #30 closes on it. No board data is collected.
2. **Harness build (no board data).** The L-07 harness is built and merged under #8 pre-work. This changes code paths, so the OC stamp at `91c6e12` becomes stale under the validator.
3. **OC restamp.** The runner is rerun at the harness commit (it is seeded; the entries must be identical in every field except `git_sha` and `batch_nonce`), and the earlier result is retired with a `superseded` record, as for `19fc056` -> `5aa6b89` in `results/retired/`. Restamp environment: the one that made this result (Windows, Python 3.13.14, numpy 2.4.2, scipy 1.17.1); another environment can move the last float digits.
4. **Harness-pin amendment (docs only).** The harness SHA and the restamped OC nonce are recorded in `docs/prereg_r3_l07_amendment_harness_pin.md`. **Owner confirmation needed:** the D-13 ruling names `config/r3_amendments.json`, but a config path counts as code under RC-R3-10 and would stale the stamp again, so the pin goes in a docs Markdown file (alternative: the JSON amendment is committed BEFORE the OC restamp, so the restamp covers it). Reason for the docs location: a `docs/**/*.md` path counts as data under RC-R3-10, while a config path counts as code and would stale the stamp again. The first board data is collected only after this commit.

## NOT done / NOT checked

No board, Vivado or sim run; no MEASURED-HW figure for the new bitstream; nonce entropy beyond about 7 bits; the board harnesses; the on-die == replay equality at block sizes 0 and 3.

## Owner actions

0. Approve or amend the check E floor, its NOT-EVALUABLE action and the stimulus pre-check.
1. Approve or amend the criteria above and D-12 (Phase A verdict mapping: NOT_REPRODUCED -> PASS; COMMON and CM_SPECIFIC -> FAIL; VOID and INCONCLUSIVE -> INCONCLUSIVE).
2. Accept the two-cycle schedule and +4 h of board time (D-7).
3. Docs-only registration commit, then the sequence above.

# DRAFT pre-registration: L-07 (#8) on-board re-verification of the rebuilt bitstream

**Status: DRAFT, NOT REGISTERED.** Nothing here binds until the owner approves it and a docs-only registration commit follows. Issue: C-09 (#30). Plan: `docs/C09_R3_REVERIFY_PREREG_PLAN.md`. Owner rulings applied: D-7 (two cycles), D-13 (registration sequence), check E software OC (PR #106 threads).

## Registration header (filled at registration)

| Field | Value |
|---|---|
| Date registered | PENDING (owner) |
| Criteria frozen at | PENDING (registration commit) |
| Analysis code | `vlsi/r3/host/reverify_l07.py`, `oc_common.py`, `check_e_oc.py`, `prereg_oc_reverify.py` at `fd1b68a` (full SHA in the OC result) |
| OC result | `results/r3/fd1b68a_20261214T072134Z_reverify_oc.json`, batch_nonce `7be7175a0e0a0799`, n_sim 10000, seed 20261207 |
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
| ref_cancellation (D-7) | **two** registered 8-plateau cycles (16 plateaus, 8 h); every plateau keeps >= 10 settled readings at its registered warm/base/cool level; k_hw <= 0.1, k upper <= 0.21 | **0.9855** (x sqrt(2) noise; 1.0 at x 1) | 0.0 at k=0.42; 0.025 at k=0.21 (0.0247 at x 1) | **yes** | SW-SYNTHETIC |
| check_c (v2) | registered `power_check` on the 6698a72d stand-in calibration | 1.0 | 0.0 | yes | SW-SYNTHETIC |
| check_d (v2) | same | 0.997 | 0.0 | yes | SW-SYNTHETIC |
| check_e | 72 on-die ALARM minutes (CP95 lower 0.95), on-die == replay on every minute, eligible effect (MDS: blk 0 8.75, blk 3 3.3); non-boolean records FAIL | blk 0 **1.0**, blk 3 **1.0** at the eligible effect d = -12 | 0.0 at both (d = 0 is NOT-EVALUABLE) | **yes** | SW-SYNTHETIC |

**ref_cancellation.** The first draft (one cycle) gave 0.228 at k=0 and was not runnable. Two cycles meet both bars at the conservative sqrt(2) noise; the schedule coverage is now part of the judge (a trace that is full rank but lacks the registered plateaus returns INCONCLUSIVE). Added board time: +4 h.

**check_e.** The OC replays the registered rule offline at both rebuilt block sizes on a SYNTHETIC CONTIGUOUS op stream (`vlsi/r3/host/check_e_oc.py`, software only): the measured snapshots are ~1.3e7 cycles apart and hold 61 ops, so they cannot be joined into 88-op blocks. The stream keeps the measured op counts and op types and draws independent noise from the calibrated variance (no autocorrelation is claimed). Parity: `test_replay_matches_the_rebuilt_detector_reference_block_for_block` runs 900 streams (2 block sizes x 3 effects x 150) and compares, against `r3_ref.DetectorRef`, the per-block hit sequence AND the minute ALARM outcome: 0 disagreements. Two scales: the physical effect d is in b0 counts; the detector responds in noise-normalised units. The rebuilt path judges b0_diff (sqrt(2) x one ring's noise, calibrated on itself), so the detector sees d / sqrt(2) while the judged pair differences carry d. The stimulus is the eligible effect d = -12 counts, above both registered MDS (8.75 blk 0, 3.3 blk 3) in physical counts; its detector response is -8.49. At d = -12, 10000 sims per bar: P(PASS) 1.0 and null 0.0 at both block sizes and both scales. The MDS rung (d = -8.75 and -3.3 counts, no bar, 2000 sims) is reported as it came out: x1 0.506 (blk 0), 0.488 (blk 3); at x sqrt(2) 0.0 for both, because the detector's response there is -6.19 and -2.33, too weak for every one of the 72 minutes to ALARM. So eligibility in physical counts (|d| >= MDS) does not by itself make a run PASS at the differential noise: only a stimulus clearly above the MDS does. The on-die == replay equality is deterministic and has no offline OC; the on-die verdict path is untested until L-07. **Owner:** confirm d = -12 counts is the registered stimulus for check E.

Limits stated in the result file: nonce_distinct cannot show more than about 7 bits of entropy from 24 reads and claims no entropy figure; phase_a classifies on point estimates; checks C/D `harness` is PENDING-L-07 and their OC is the old harness's own `power_check` on a stand-in calibration.

## Registration sequence (D-13, approved)

Issue #30 closes on a docs-only registration commit; #8 depends on #30, and the harness SHA exists only after the harness is built.

1. **Registration commit (docs only).** Registers these criteria against the analysis code and OC stamp above. #30 closes on it. No board data is collected.
2. **Harness build (no board data).** The L-07 harness is built and merged under #8 pre-work. This changes code paths, so the OC stamp at `fd1b68a` becomes stale under the validator.
3. **OC restamp.** The runner is rerun at the harness commit (it is seeded; the entries must be identical in every field except `git_sha` and `batch_nonce`), and the earlier result is retired with a `superseded` record, as for `19fc056` -> `5aa6b89` in `results/retired/`.
4. **Harness-pin amendment (docs only).** The harness SHA and the restamped OC nonce are recorded in `docs/prereg_r3_l07_amendment_harness_pin.md`. **Owner confirmation needed:** the D-13 ruling names `config/r3_amendments.json`, but a config path counts as code under RC-R3-10 and would stale the stamp again, so the pin goes in a docs Markdown file (alternative: the JSON amendment is committed BEFORE the OC restamp, so the restamp covers it). Reason for the docs location: a `docs/**/*.md` path counts as data under RC-R3-10, while a config path counts as code and would stale the stamp again. The first board data is collected only after this commit.

## NOT done / NOT checked

No board, Vivado or sim run; no MEASURED-HW figure for the new bitstream; nonce entropy beyond about 7 bits; the board harnesses; the on-die == replay equality at block sizes 0 and 3.

## Owner actions

1. Approve or amend the criteria above and D-12 (Phase A verdict mapping: NOT_REPRODUCED -> PASS; COMMON and CM_SPECIFIC -> FAIL; VOID and INCONCLUSIVE -> INCONCLUSIVE).
2. Accept the two-cycle schedule and +4 h of board time (D-7).
3. Docs-only registration commit, then the sequence above.

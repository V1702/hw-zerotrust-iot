# DRAFT pre-registration: L-07 (#8) on-board re-verification of the rebuilt bitstream

**Status: DRAFT, NOT REGISTERED.** Nothing here binds until the owner approves D-1..D-14 and a docs-only registration commit follows. Issue: C-09 (#30). Plan: `docs/C09_R3_REVERIFY_PREREG_PLAN.md`.

## Registration header (filled at registration)

| Field | Value |
|---|---|
| Date registered | PENDING (owner) |
| Criteria frozen at | PENDING (registration commit) |
| Analysis code | `vlsi/r3/host/reverify_l07.py`, `oc_common.py`, `prereg_oc_reverify.py` at `31758bc` (the review-fix commit; full SHA in the OC result) |
| OC result | `results/r3/31758bc_20261213T164053Z_reverify_oc.json`, batch_nonce `3d373e744d032d94`, n_sim 10000, seed 20261207 |
| Config | `config/r3_reverify_l07.json`, `r3_cm_check_c_v2.json`, `r3_cm_check_d_v2.json` (sha256 in the OC result) |
| Board harness SHA | PENDING (see Registration sequence, D-13) |
| Bitstreams (L-06 batch 4, b685634) | prod `90aae4d388bdf94a74f020ad53a829c7c29cbd5316b004e05a4c6d5c1fe59c4a`; enrol `5f547b33789fca19ec3f7592f3f29e91725bef12617f7b1f021353b335dffe4f`; keyleak is a mutation control, never judged here |
| Board | serial 210292B578F2A |
| Board time | about 28 h |

## Evidence tier (read this first)

Every probability below is **SW-SYNTHETIC**: planted effects on MEASURED-HW noise from the **old** bitstream 6698a72d (leg 1 and check D). The new bitstream's noise is unmeasured until L-07, so these figures bound the *gate design*, not the new hardware. `b0_diff` noise is scaled by sqrt(2) (conservative; no reference-ring noise is measured). L-04 raw (Session A STOPPED at block 5) and L-05 raw (owner exception OE-1) are committed but unanalysed, so they are not used. Deterministic gates carry no probability: each has a planted-bad fixture that must FAIL and a good fixture that must PASS.

## Criteria and OC

RUNNABLE (RC-R3-1) means P(PASS | registered minimum effect) >= 0.90 and P(PASS | null) <= 0.05 at >= 10,000 simulations.

| Check | Criterion | P(PASS \| min effect) | P(PASS \| null) | Runnable | Tier |
|---|---|---|---|---|---|
| ring_lock | 17 rings (16 + `u_ref`), 51 loop LUTs, 68 pins, 13 fixed routes | fixtures: good PASS, 5 bad FAIL (moved, missing, extra, empty records, short LUT count) | n/a | yes | SW-SYNTHETIC |
| puf_enrol | enrolled, helper written, key non-zero (enrol bitstream) | fixtures: good PASS, 3 bad FAIL | n/a | yes | SW-SYNTHETIC |
| puf_reliability | 20 boots, CP95 rule; detects a per-boot fail rate >= 0.139 (not a reliability figure) | 0.9802 | 0.0490 | yes | SW-SYNTHETIC |
| calibration | blk_sel 0 and 3, >= 32768 ops, mean tol 0.5, CI half-width <= 0.15, abs bound 0.6 | 1.0 | 0.0 (offset 0.6: 0.1011) | yes | SW-SYNTHETIC |
| phase_a | regime classification from `config/r3_regime_char.json#decision` | fixtures: good PASS, 4 bad FAIL | n/a | yes (mapping is D-12) | SW-SYNTHETIC |
| fail_closed | uncal refused, no C_on, unlocked calib refused | fixtures: good PASS, 3 bad FAIL | n/a | yes | SW-SYNTHETIC |
| recal_programming | 24 programmings, one rule broken at a time | fixtures: good PASS, 3 bad FAIL | n/a | yes | SW-SYNTHETIC |
| nonce_distinct | 24 programmings all distinct and non-zero | fixtures: good PASS, 4 bad FAIL | n/a | yes | SW-SYNTHETIC |
| xadc_vs_sysmon | |bias| <= 1.0 degC, >= 200 pairs | 1.0 | 0.0 (bias 1.5 degC) | yes | SW-SYNTHETIC |
| **ref_cancellation** | k_hw <= 0.1, k upper <= 0.21 (k_phase_a 0.42) | **0.228** (k=0) | 0.0 (k=0.21: 0.0336; k=0.42: 0.0) | **NO** | SW-SYNTHETIC |
| check_c (v2) | registered `power_check` on the 6698a72d stand-in calibration | 1.0 | 0.0 | yes | SW-SYNTHETIC |
| check_d (v2) | same | 0.997 | 0.0 | yes | SW-SYNTHETIC |
| **check_e** | 72 min, 72/72 on-die ALARM (CP95 lower 0.95), on-die == replay on every minute, eligible effect (MDS: blk 0 8.75, blk 3 3.3); malformed (non-boolean) records FAIL | fixtures: good PASS, 4 bad FAIL; OC of the full rule: blk 0 **0.253** at d=-8.75 (OLD detector, effect ladder), blk 3 **no OC** | 0.0 (d=0 is NOT-EVALUABLE) | **NO** | SW-SYNTHETIC |

Limits stated in the result file: nonce_distinct cannot show more than about 7 bits of entropy from 24 reads and claims no entropy figure; check_e's on-die verdict path is untested until L-07; phase_a classifies on point estimates; checks C/D `harness` is PENDING-L-07 and their OC is the old harness's own `power_check` on a stand-in calibration.

## NOT RUNNABLE at the proposed values

**ref_cancellation (D-7).** P(PASS | k=0) = 0.228 against a bar of 0.90, so a perfect reference ring would still fail the gate about 77% of the time. Cause is probably the conservative sqrt(2) noise scaling (an earlier registered C1 on unscaled leg-1 noise had median k_hw 0.0776, p_k_pass 0.98); that is an inference, not a measurement. No threshold was changed. **Owner ruling needed:** accept an unscaled-noise OC, change the registered bound, or add plateaus/time.

**check_e (review finding).** No committed OC covers the proposed rule at both rebuilt block sizes: the only evidence is the OLD detector's effect ladder (blk 0, P(PASS) 0.253 at the 8.75 MDS, 1.0 at d=-12), and nothing exists for blk 3. The result file records this as `runnable: false` and `all_runnable: false`. **Owner ruling needed:** a detector OC at both block sizes on the rebuilt design (needs L-07 data or a re-synthesis go), or register check E with its limits stated and no probability claim.

## Registration sequence (D-13, PROPOSED)

Issue #30 closes on a docs-only registration commit, but its header needs the L-07 harness SHA, and #8 depends on #30. Proposed order: (1) the L-07 harness is built as a no-board-data change under #8 pre-work, reviewed and merged, and its SHA pinned; (2) the owner approves D-1..D-13; (3) the docs-only registration commit fills the header (harness SHA, criteria-frozen commit, OC path and nonce) and closes #30; (4) only then does board data collection start. The harness never runs before step 3. Needs owner approval.

## Status rules

FAIL and INCONCLUSIVE both mean STOP, with no retry on that bitstream. Nothing from the old bitstream is carried over.

## Owner decisions (all PROPOSED)

D-1..D-11 are listed in `docs/C09_R3_REVERIFY_PREREG_PLAN.md`; the ones that matter here: D-7 (ref_cancellation bound, NOT RUNNABLE above), check E OC (NOT RUNNABLE above), D-13 (registration sequence). **D-12 (new):** Phase A verdict mapping: NOT_REPRODUCED -> PASS; COMMON and CM_SPECIFIC -> FAIL; VOID and INCONCLUSIVE -> INCONCLUSIVE. The registered regime-char config has no PASS/FAIL.

## Owner actions

1. Approve or amend D-1..D-13.
2. Rule on ref_cancellation (D-7) and on check E's missing OC.
3. Supply or accept the PENDING fields (harness SHA per D-13, v2 `harness`, `smoke.b0_range` for L-08).
4. Then the docs-only registration commit (DRAFT -> REGISTERED).

## NOT done / NOT checked

No board, Vivado or sim run; no MEASURED-HW figure for the new bitstream; nonce entropy beyond about 7 bits; the board harnesses.

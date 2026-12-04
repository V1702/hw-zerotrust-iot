# Pre-registration: R3 effect-size ladder, Session B (v2, REGISTERED, NOT RUN)

> **REGISTERED 2026-12-04 (batch L, C-27).** Owner approval 2026-12-04, PR #56 owner decisions comment (https://github.com/V1702/hw-zerotrust-iot/pull/56#issuecomment-7400551866),
> conditional on the fix list, this docs-only commit validating, and reviewer re-review. A6 (CI green) waived by the owner
> for C-27 only; compensating control: reviewer re-ran the R3 tests (68 passed) and the stamp validator. Session window:
> Session A on any day 2026-12-05..2026-12-13; Session B on a later calendar day, no later than 2026-12-20; missing the
> window means an amendment, not a void. Criteria below are frozen by this registration commit. Supersedes the VOID
> registration c8e4ec5 (`REG-VOID-c8e4ec5`,
> `config/r3_amendments.json`). Analysis code: `vlsi/r3/host/prereg_oc_r3.py` at e420671. OC result:
> `results/r3/e420671_20261203T195854Z_prereg_oc.json`, nonce bc0e3a4d749a8960 (data commit follows e420671). Session
> harness: `vlsi/r3/host/r3_session.py` at e420671. Amendments: SESSION-K1. One run per session on 6698a72d; a
> STOP, FAIL or INCONCLUSIVE outcome is final, and a new attempt needs a new registration.

Any result is labelled EXPLORATORY characterisation, MEASURED-HW, loaded dev host. It never PASSes or FAILs as a gate;
the acceptance criteria below only decide whether a measurement is valid.

**Purpose.** Replace the assumed effect sizes (13, 2-4, 3 counts) with measured ones before a calibration route is
chosen. Today the only measured attack-like shift is Phase A's -164.2 counts. The check B positive control was never
run.

## 1. Stimulus inventory on 6698a72d (F2: RTL and docs read, no board)

The prod bitstream 6698a72d was built from 4f26323 (`vlsi/r3/build/r3_prod.bit.provenance.json`). The RTL below is
the current tree. `git diff 4f26323 9f39004 -- vlsi/r3/rtl` is empty, so the line numbers below hold for the prod
bitstream.

| stimulus | where | control | amplitude |
|---|---|---|---|
| Co-tenant power waster: N = 800 free-running 3-stage ROs, each toggling a flop | `vlsi/r3/rtl/waster_r3.sv:10-31`; instance `r3_core.sv:271` (`N_WASTE` = 800, `r3_core.sv:35`; `r3_top.sv:67` does not override it) | `stim_req` = bit 1 of register 0x0030 (`r3_core.sv:513`); `stim_on = stim_req && !quiet` (`r3_core.sv:267`), forced off in PUF_READ (`fsm_r3.sv:29`); host `set_workload(on, stim)` (`vlsi/r3/host/r3_hw.py:212-213`) | **Binary, on or off.** N is a synthesis parameter, so there is no runtime step. The onset is timestamped (`stim_ts`, `r3_core.sv:281`, read at 0x0034/0x0084) |
| AES workload with LFSR plaintext | `r3_core.sv:221,225` | `wl_en` = bit 0 of 0x0030 | On or off. This is the monitored workload itself, not an attack |
| Host-chosen plaintext, one op per `go_pulse` | `r3_core.sv:225` (`pt_host`, written at 0x0070-0x007C, `r3_core.sv:509-510`); `go_pulse` at 0x0080 (`r3_core.sv:520`) | Host writes, one op per write | Data-dependent, so it could in principle be graded by plaintext Hamming weight (0-128). The effect is unknown and may be zero. Ops are host-paced, far below the 84,700 ops/s CM-on rate |
| Phase A positive control (the -164.2 measurement) | `config/r3_regime_char.json:77-79`; `vlsi/r3/host/regime_char.py:530` | The same waster: one block of cell D with `set_workload(True, stim=True)` | The same binary waster |
| Check B positive control | `vlsi/r3/host/cm_check_b.py:74-94` | The same waster | Never run |

**No stimulus on 6698a72d can produce a graded per-op effect.** The waster is the only attack-like source, and it has
one level. Graded options:

- (i) Host time-duty of `stim_req`. This gives a mix of full-on and off blocks, not a smaller per-block shift. Each
  block is about 0.13 ms (11 ops at 11.8 µs), far shorter than any host write cycle.
- (ii) Plaintext Hamming weight. This is a data-dependent effect, not a supply attack, and its size is unknown.
- (iii) A waster with selectable banks or a runtime N. This needs re-synthesis and is out of scope.

## 2. Scope (revised 2026-11-03, G4)

**Scope: the waster on/off positive control in CM on, nothing else.**

- L0: `wl_en` = 1, `stim_req` = 0.
- L1: `wl_en` = 1, `stim_req` = 1.
- The board stays uncalibrated (QUARANTINED) with the output closed, as in Phase A.
- The earlier L2 (host-switched mixtures) and L3 (plaintext Hamming weight) levels are out of scope. They are
  deferred to a separate draft and are not part of this registration.

## 3. Design, acceptance criteria and stop rules (fixed before data)

- **Design.** 72 pairs (EL-D2: scaled from 30 so that the minute-unit verdict check in §3b can pass). Each pair is 1 min of L0 and 1 min of L1, in random order within the pair (seed 20261103,
  fixed now). Readouts use the leg 1 config (`config/r3_drift_legs_v3.json` `readout`).
- **On-die temperature at every readout.** Die temperature and VCCINT come from Vivado `hw_sysmon` over JTAG
  (`vlsi/r3/host/regime_char.py:226-285`, `drift_char.py:50-63`). They are read after each burst with the workload
  off, at the same cadence in both halves. The bitstream has no RTL XADC path; see stage 1d G3.
- **Primary estimate.** The mean of the 72 per-pair differences, on minus off, of block-mean B0, in counts. The CI is
  95 %, from t over pairs and from a pair bootstrap (4000 resamples, seed 20261103). The wider of the two is used.
- **Registered minimum effect.** d_min = -3.0 counts, the Phase A positive-control floor
  (`config/r3_regime_char.json:79`), signed like Phase A's -164.2.
- **PASS** (the positive control is seen): the CI upper bound is ≤ -1.5 counts (d_min / 2) **and** the half-width is
  ≤ 0.5 counts.
- **FAIL** (the positive control is not seen): the half-width is ≤ 0.5 and the CI upper bound is > -1.5. Every
  detection claim that rests on this stimulus is then void.
- **INCONCLUSIVE:** the half-width is > 0.5 counts, or fewer than 72 complete pairs.
- **STOP** (recorded, no retry): any guard in §5 trips. The pairs completed before the stop are reported. With fewer
  than 72, the result is INCONCLUSIVE.
- **Temperature confound (reported, not a verdict):**
  - the mean on-minus-off die temperature per pair, with its CI;
  - the regression of the pair difference on the pair ΔT.

  If |mean ΔT| > 0.3 °C, the shift is reported with the confound flagged. Leg 1's k_T of 0.42-2.24 counts/°C gives
  ≤ 0.7 counts at 0.3 °C.
- **No retry on this bitstream.** One run per registration on 6698a72d. A STOP, FAIL or INCONCLUSIVE outcome is
  final for it. A new attempt needs a new registration.
- **Operating characteristic (coded: `vlsi/r3/host/calib_route_stage1d.py`, G4; SW-SYNTHETIC steps on MEASURED-HW
  leg 1 readouts, 2000 simulations).**
  - The design is runnable iff P(PASS | d = -3) ≥ 0.95 and P(PASS | d = 0) ≤ 0.05. Measured values: 1.000 and 0.000.
  - At d = -1.5, P(PASS) = 0.024.
  - The median half-width is 0.13 counts. Coverage is 0.95 at d = -3.
  - Mutation: with the pairing removed, the half-width is 0.26, twice as wide.
  - The unit test `tests/unit/test_r3_calib_route_stage1d.py` fails on a design whose noise is too large.
  - Limit: leg 1 had no waster, so heating within the on minute is not modelled. The temperature confound report
    covers it on hardware.

  - **72-pair primary OC (EL-D2 rerun, `results/r3/019098c_20261103T154237Z_prereg_oc.json`, nonce
    3b78a3c36a03c3a6, 300 simulations):** P(PASS | d = -3) = 1.000 and P(PASS | d = 0) = 0.000. The median
    half-width is 0.083 counts. The primary check is unchanged; only its pair count scales with D2.

## 3b. Verdict check, minute unit (EL-D2, owner 2026-11-03; supersedes the H2 block-unit draft)

This check asks whether the stimulus would raise the detector's verdict. It is separate from the primary check,
which only asks whether the stimulus shifts B0.

- **Unit.** One on-minute, the L1 half of a pair. Only the on side is evaluated.
- **A minute reaches ALARM** if some readout in it has ≥ 4 threshold hits among its contiguous 11-op blocks.
  - The threshold is the registered detector threshold, ≈ 9.13 counts.
  - The blocks are readout-aligned. Each readout ring holds 64 ops, which is about 5 complete blocks.
  - This condition is sufficient for the on-die 4-of-16 rule.
- **PASS.** The exact Clopper-Pearson lower 95 % bound on the fraction of on-minutes that reach ALARM is ≥ 0.95,
  over n = 72 on-minutes.
  - The zero-miss n is 59. 72 is the larger figure, and it is used.
  - cp(72/72) lower = 0.95005; 71/72 fails.
- **FAIL.** The bound is < 0.95, or there are fewer than 72 complete on-minutes.
- **NOT-EVALUABLE.** |primary mean| < MDS = 8.75 counts.
  - Below the detector's minimum detectable shift, a miss says nothing about the stimulus.
  - So at the Phase A floor of -3 counts the verdict check is NOT-EVALUABLE by design.
- **Off side removed (D2).** The false-ALARM ≤ 1 % criterion on off-minutes is not tested here. It moves to the R3
  24 h benign gate, for two reasons:
  - 72 off-minutes cannot show ≤ 1 %; 299 minutes with zero alarms would be needed.
  - The benign gate is the registered home of the false-alarm rate.
- **Tier.** MEASURED-HW raw, offline rule replay. The on-die verdict path (the RTL 4-of-16 counter, ALARM, margin_q)
  is untested until check E. The board stays uncalibrated, so it cannot raise ALARM in this session, and any on-die
  ALARM is a STOP.

**Operating characteristic** (`vlsi/r3/host/prereg_oc_r3.py` `ladder_oc`, code at 019098c; result
`results/r3/019098c_20261103T154237Z_prereg_oc.json`, nonce 3b78a3c36a03c3a6). The OC uses SW-SYNTHETIC planted
shifts on MEASURED-HW leg 1 readouts: 72 seeded pairs, 300 simulations per d.

| planted d (counts) | primary P(PASS) | verdict PASS | verdict FAIL | verdict NOT-EVALUABLE | median on-minutes alarmed |
|---|---|---|---|---|---|
| 0 | 0.000 | 0.000 | 0.000 | 1.000 | 0 |
| -3 (Phase A floor) | 1.000 | 0.000 | 0.000 | 1.000 | 0 |
| -8.75 (MDS) | 1.000 | 0.253 | 0.233 | 0.513 | 71 |
| -12 | 1.000 | 1.000 | 0.000 | 0.000 | 72 |
| -164 (Phase A measured) | 1.000 | 1.000 | 0.000 | 0.000 | 72 |

- Runnable: true. The criterion is that the verdict PASSes at d ≤ -12 and is never PASS at d = 0.
- At d = -8.75 the outcome is mixed by construction: the mean straddles the MDS edge.
- The null pair ΔT has a median |mean| of 0.003-0.004 °C.
- Limit: leg 1 had no waster, so heating within the on-minute is not modelled.

**Tests** (`tests/unit/test_r3_prereg_oc.py`), each of which can fail:

- one miss in 72 FAILs, and all 72 PASS;
- the raw-fraction mutation passes 71/72, so the test catches it;
- an MDS mutation makes d = -3 evaluable;
- a short run FAILs;
- the replay matches `judge`;
- real pairs at -3 are NOT-EVALUABLE and at -164 PASS;
- a readout with no complete block has zero hits.

## 4. Run counts and board hours

| item | hours |
|---|---|
| measured power-off before programming | ≥ 1.0 (unpowered) |
| hold-off after programming | 0.5 |
| 72 pairs × 2 min | 2.4 |
| transitions, checkpoints (estimate) | 0.25 |
| **total, standalone** | **≈ 4.15 (3.15 powered)** |

This is Session B (`docs/r3_board_session_plan_v2.md`), run standalone on a separate day from Session A (SESSION-K1).

## 5. Guards (STOP, record, no retry)

- Any calibrated state or output open → STOP. Uncalibrated, the stimulus cannot raise ALARM, so an ALARM or margin_q
  means the board is not in the expected state.
- Die temperature outside 30-50 °C, or a sysmon read failing on 3 consecutive readouts → STOP.
- RC-R3-8 host pre-flight; stamped raw with its sha256 in the manifest; batch nonce; append-only.
- BTNU only, never CPU-RESET. Never reprogram mid-run.

## 6. Not decided here

- Any gate threshold or detection claim beyond the positive control itself.
- Which calibration route is chosen.
- Whether a re-synthesised graded waster (option iii) is wanted.
- The deferred L2 and L3 levels.

**Status: v2. Criteria identical to the voided registration (K3). Registered 2026-12-04, not run.**

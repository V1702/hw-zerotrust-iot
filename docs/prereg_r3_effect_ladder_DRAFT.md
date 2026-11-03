# DRAFT pre-registration: R3 effect-size ladder (NOT REGISTERED, NOT RUN)

**Status: DRAFT for the reviewer. It is not a pre-registration until the reviewer approves it and it is committed
under a non-DRAFT name. This file authorises no board time and sets no gate thresholds.**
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

## 2. Scope (revised 2026-11-03, G4; still DRAFT)

**Scope: the waster on/off positive control in CM on, nothing else.**

- L0: `wl_en` = 1, `stim_req` = 0.
- L1: `wl_en` = 1, `stim_req` = 1.
- The board stays uncalibrated (QUARANTINED) with the output closed, as in Phase A.
- The earlier L2 (host-switched mixtures) and L3 (plaintext Hamming weight) levels are out of scope. They are
  deferred to a separate draft and are not part of this registration.

## 3. Design, acceptance criteria and stop rules (fixed before data)

- **Design.** 30 pairs. Each pair is 1 min of L0 and 1 min of L1, in random order within the pair (seed 20261103,
  fixed now). Readouts use the leg 1 config (`config/r3_drift_legs_v3.json` `readout`).
- **On-die temperature at every readout.** Die temperature and VCCINT come from Vivado `hw_sysmon` over JTAG
  (`vlsi/r3/host/regime_char.py:226-285`, `drift_char.py:50-63`). They are read after each burst with the workload
  off, at the same cadence in both halves. The bitstream has no RTL XADC path; see stage 1d G3.
- **Primary estimate.** The mean of the 30 per-pair differences, on minus off, of block-mean B0, in counts. The CI is
  95 %, from t over pairs and from a pair bootstrap (4000 resamples, seed 20261103). The wider of the two is used.
- **Registered minimum effect.** d_min = -3.0 counts, the Phase A positive-control floor
  (`config/r3_regime_char.json:79`), signed like Phase A's -164.2.
- **PASS** (the positive control is seen): the CI upper bound is ≤ -1.5 counts (d_min / 2) **and** the half-width is
  ≤ 0.5 counts.
- **FAIL** (the positive control is not seen): the half-width is ≤ 0.5 and the CI upper bound is > -1.5. Every
  detection claim that rests on this stimulus is then void.
- **INCONCLUSIVE:** the half-width is > 0.5 counts, or fewer than 30 complete pairs.
- **STOP** (recorded, no retry): any guard in §5 trips. The pairs completed before the stop are reported. With fewer
  than 30, the result is INCONCLUSIVE.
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

## 3b. Secondary check: detector verdicts during the same pairs (added 2026-11-03, H2; DRAFT, REGISTRATION-READY)

The primary mean-shift check in §3 is unchanged. This check uses the same 30 pairs and adds no board time.

**What can be measured on 6698a72d.**

- The board stays uncalibrated with the output closed (§2, §5). The on-die detector therefore raises no verdicts,
  and an on-die ALARM or margin_q is still a STOP.
- The verdicts are replayed offline instead. Each readout's ring holds 64 ops, of which about 61 are kept after
  `drop_last` 2. That is 5 complete 11-op blocks per readout.
- One ALARM window is 16 blocks (176 ops), so **no readout holds a whole window**.
- Each kept block is judged by the detector's rung-1 rule (`calib_route_stage1.judge`, the prod calibration
  constants, threshold ≈ 9.13 counts at 11 ops) against a fixed centre.
- **Centre:** the op mean of the last 10 min of the hold-off, before the first pair. It is never the pair's own off
  minute.
- **Window verdicts are a MODEL step.** P(ALARM) = P(Bin(16, p) ≥ 4) and P(margin) = P(1 ≤ Bin(16, p) ≤ 3), where
  p is the block hit rate. This assumes independent blocks within a 2 ms window.

**Statistics.**

- Per waster-on minute and per waster-off minute: block hits / blocks; the mapped window ALARM and margin_q
  probabilities.
- Over all on minutes and over all off minutes, pooled: the exact 95 % (Clopper-Pearson) interval of p, mapped
  through the monotone binomial tail.

**Criteria (fixed now):**

- **ON PASS:** the lower 95 % bound of the waster-on window ALARM probability is ≥ 0.95.
- **OFF PASS:** the upper 95 % bound of the waster-off false window ALARM probability is ≤ 0.01. The off-window
  margin_q upper bound is reported, not judged.
- **INCONCLUSIVE:** fewer than 30 complete pairs, or any §5 STOP.
- The verdict check is reported next to the primary result. It does not change it.

**Can 30 pairs reach the bounds?**

- **With the block as the unit: yes.** 30 pairs give about 680 blocks per minute, about 20,000 blocks per side. OC
  below.
- **With the minute as the unit** (one Bernoulli trial per minute, robust to within-minute dependence): no. The
  zero-failure exact n is **72 on-minutes** for the 0.95 lower bound and **368 off-minutes** for the 0.01 upper
  bound, against 30 of each.
- The registered unit is therefore the block, and its independence is stated as an assumption. If the owner wants
  the minute unit, the design needs **368 pairs (≈ 12.3 h)**, set by the off bound. That replaces the 1.0 h in §4.

**Operating characteristic** (coded: `vlsi/r3/host/prereg_oc_r3.py`; result
`results/r3/83ef04d_20261103T134339Z_prereg_oc.json`, nonce 0b2e67a1b68b77de; SW-SYNTHETIC planted steps on
MEASURED-HW leg 1 readouts, 300 simulations per d):

| planted d (counts) | P(ON PASS) | P(OFF PASS) | median ON ALARM lower bound | median OFF ALARM upper bound |
|---|---|---|---|---|
| 0 | 0.000 | 1.000 | 0.0 | 2.0e-12 |
| -3.0 (registered d_min) | 0.000 | 1.000 | 1.4e-12 | 1.9e-12 |
| -8.75 (MDS) | 0.373 | 1.000 | 0.901 | 2.0e-12 |
| -12 | 1.000 | 1.000 | 1.000 | 1.9e-12 |
| -164 (Phase A) | 1.000 | 1.000 | 1.000 | 1.9e-12 |

- **Runnable** (P(ON PASS | -164) ≥ 0.95, P(ON PASS | 0) ≤ 0.05, P(OFF PASS | null) ≥ 0.95): **yes**.
- The off-window margin_q upper bound has median 0.0029.
- The verdict check cannot pass at the registered d_min of -3.0. That is expected: the detector's minimum
  detectable shift is 8.75. It is not a defect in this check, because the check asks whether the detector fires on
  this stimulus, not whether a -3 shift exists.
- Unit tests in `tests/unit/test_r3_prereg_oc.py`:
  - `test_h2_verdict_check_fails_on_weak_on_and_noisy_off`
  - `test_h2_vectorised_hits_match_judge`, which checks the replay against `judge` on real leg 1 blocks
  - `test_exact_bounds_and_minute_n`
- Limits:
  - leg 1 had no waster, so heating within the on minute is not modelled;
  - the replay is the float rung-1 rule, not the bit-exact `r3_ref.DetectorRef`. The harness must use DetectorRef
    and report any disagreement.

**Temperature (recorded, never used in a PASS rule).** The waster heats the die. For every pair the harness logs
and reports the on-minus-off mean die temperature, ΔT, from `hw_sysmon` at every readout. The mean ΔT and its CI
are reported with both checks. ΔT never adjusts, gates or re-scores either PASS rule. In the null OC (leg 1, no
waster) the median |30-pair mean of second-minus-first-minute ΔT| is 0.005 °C.

## 4. Run counts and board hours

| item | hours |
|---|---|
| measured power-off before programming | ≥ 1.0 (unpowered) |
| hold-off after programming | 0.5 |
| 30 pairs × 2 min | 1.0 |
| transitions, checkpoints (estimate) | 0.25 |
| **total, standalone** | **≈ 2.75 (1.75 powered)** |

In the combined session (`docs/r3_board_session_plan_DRAFT.md`) it adds only the 1.0 h of pairs plus the cooldown.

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

**Status: still DRAFT, not registered; REGISTRATION-READY (§3 unchanged, §3b added 2026-11-03). Owner review
pending.**

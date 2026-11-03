# DRAFT pre-registration: R3 temperature-step characterisation (NOT REGISTERED, NOT RUN)

**Status: DRAFT for the reviewer. Not a pre-registration until the reviewer approves it and it is committed under a
non-DRAFT name. No board time is authorised by this file. No gate thresholds are set here.**
Label of any result: EXPLORATORY characterisation, MEASURED-HW, loaded dev host. It never PASSes or FAILs.

## 1. Question

Leg 1 (b317d73, exploratory 893def7) fits B0 best as c + A e^(-t/τ) + k·T with k ≈ 2.24 counts/°C
[1.83, 2.70], but T rose monotonically with time (35.6 → 36.7 °C), so k is confounded with time. Phase A
(7ba254d) gives k = +0.42 counts/°C [+0.12, +1.04] over 1.6 °C of block means, which does not overlap leg 1's
CI. The question: **at a fixed time since programming, how much does the CM-on B0 centre move per °C of die
temperature, and is the relation the same going up and coming down?**

## 2. Fixed conditions

- Board: Nexys A7-50T serial 210292B578F2A. Bitstream: prod `vlsi/r3/build/r3_prod.bit`, sha256
  6698a72d47d453beb88803f3a0cd15f495862d8a1f3429dba287170d982e8ad8. Never calibrated (UNCAL → QUARANTINED),
  output closed, same as leg 1.
- Mode: CM on, continuous ops, the leg 1 readout config (`config/r3_drift_legs_v3.json` `readout`, burst 0.25 s,
  drop_last 2).
- Measured power-off of ≥ 60 min before programming, as for leg 1. One programming per run. Never reprogram
  mid-run. BTNU only, never CPU-RESET.
- Hold-off: first step starts at **t = 2.0 h after programming**. Leg 1's settling term is τ ≈ 19 min, so at 2 h
  it is e^(-6.2) ≈ 0.2 % of A (≈ 0.004 counts).
- Sysmon die temperature and VCCINT read with every readout (already logged per readout in leg 1). Phase A found
  that sysmon polling shifts B0 by -0.60 [-0.92, -0.28] counts, so the polling cadence stays exactly the same
  in every step, including the baselines.

## 3. Temperature steps (physical means only)

- Means: a USB fan aimed at the board (on/off, fixed position, logged), and a closed cardboard enclosure
  (fitted/removed). No heat gun, no clock or logic change, no change to the bitstream or op rate.
- Target: at least **3 °C** between the coolest and warmest plateaus (leg 1 spanned 1 °C).
- Schedule (ABA, then reversed so time and temperature are not collinear):
  `base (30 min) → warm (enclosure, 30 min) → base (30 min) → cool (fan, 30 min) → base (30 min) → warm (30 min)
  → cool (30 min) → base (30 min)`. That is 4.0 h of steps after the 2 h hold-off.
- A plateau is counted from the first readout after |dT/dt| < 0.05 °C/min sustained for 2 min; readouts in the
  transition are kept in the raw data but marked `transition` and excluded from the per-plateau means.
- Step order and the change times are logged by the harness, not typed by hand.

## 3b. Withheld-output recal cycles (added 2026-11-03, F7; still DRAFT)

Same session, same programming, same readout and sysmon cadence. The output stays closed and the board stays
uncalibrated throughout. A "recal" here is a host-marked window whose mean B0 is computed offline as the candidate
centre. Nothing is written to the board.

- **Recal at programming.** The first 10 min of readouts after programming are marked `recal_at_programming`. The
  2-, 5- and 10-min means are nested from the same start. These minutes are already inside the 2 h hold-off, so this
  adds 0 board hours. It is the trusted-anchor stand-in that the stage-1c cumulative bound assumes, measured instead
  of taken from leg 1's first 10 min.
- **Recal cycles.** After the last step plateau, at base conditions (no fan, no enclosure), run 3 complete cycles
  for each recal length R ∈ {2, 5, 10} min. One cycle is R min of recal, then 15 min of serving, during which the
  readouts are scored offline against the recal centre. The R order is interleaved (2, 5, 10, 5, 10, 2, 10, 2, 5),
  fixed before the run. Markers are logged by the harness. That is 9 cycles, 51 min of recal plus 135 min of serving,
  ≈ 3.1 h.
- **Analysis (information only).** For each R:
  - the anchor-to-anchor difference minus the drift prediction (σ_anchor out of sample; stage 1b used in-sample
    0.50-0.58);
  - the serving-start and end-of-serving |centre - ±5-min truth|;
  - the offset between the at-programming anchor and the first cycle anchor.

  The guard false-reject count at k = 2 and 3 is reported with its exact 95 % upper bound. With n = 3 per R it
  cannot show ≤ 1 %: that needs 299 cycles with zero rejects (stage 1c F5). These cycles measure σ_anchor; they do
  not establish the false-reject rate.

## 4. Analysis (fixed before data; information only)

1. Per-plateau mean B0 and mean T with moving-block bootstrap CIs (10-min blocks, as in 893def7).
2. **Separation of time from temperature:** fit `B0 = c + b·(t - 2 h) + k·(T - T_ref)` on plateau means and on
   1-minute means (transitions excluded). The ABA + reversed design makes t and T near-orthogonal: report the
   correlation of t and T over the kept readouts (should be |r| < 0.3) and the variance inflation factor.
   k and b are each reported with block-bootstrap 95 % CIs.
3. Hysteresis: k from warming steps vs k from cooling steps; the difference with CI.
4. Lag: the cross-correlation of B0 and T 1-minute means across the steps, lag −10…+10 min. If B0 leads or lags
   T, the sysmon sensor is not the right regressor and the lag is reported.
5. Prediction check: fit k on the first half of the steps, predict the second half; report the RMS prediction
   error of 10-minute means against a fixed-centre prediction and against the leg 1 model (e).
6. Residual Allan deviation after the `b, k` model (as in 893def7, τ 1 readout to 1 h), to see whether the
   2–30 min wander that made the leg 1 noise re-check not runnable is temperature-driven.
7. Delta per hour (registered `delta_table`) per plateau vs T, reported only.
8. The same analysis on VCCINT as a regressor, reported only (leg 1 VCCINT was flat to 0.3 mV).

## 5. Guards (stop, record, no retry within the run)

- Any ALARM, margin_q, output open, or calibrated state → stop (as leg 1 guards).
- Die temperature outside 30–50 °C → stop.
- Host pre-flight as RC-R3-8 (free RAM, no heavy tools), checkpoint and HEAD re-check at the end, stamped raw with
  sha256 in the manifest, batch nonce, append-only.
- The board is not reprogrammed to recover anything; a corrupted readback is recovered as before.

## 6. Board hours

| item | hours |
|---|---|
| measured power-off before programming | ≥ 1.0 |
| hold-off after programming | 2.0 |
| 8 steps × 30 min | 4.0 |
| transition overhead (est. 5 min × 7 changes) | 0.6 |
| recal at programming (inside the hold-off, §3b) | 0 |
| 9 withheld-output recal cycles (§3b) | 3.1 |
| total per run | **≈ 10.7 (9.7 of it powered); F7 delta +3.1 h over the 7.6 h draft** |

One run answers the question for this board. A second run on another day (same schedule) would test
day-to-day repeatability of k and adds another ≈ 10.7 h (≈ 7.6 h without §3b).

## 7. Not decided here

Any gate threshold, any pass bound on k, whether a temperature-compensated centre is adopted, and the k
resolution needed. Those follow `docs/r3_calibration_route_stage1.md` and the reviewer's choice.

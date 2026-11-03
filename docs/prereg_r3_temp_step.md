# Pre-registration: R3 temperature-step characterisation (REGISTERED 2026-11-03, NOT RUN)

> **REGISTERED 2026-11-03. Criteria frozen.** Owner decisions D1-D4 (`config/r3_amendments.json`: RC-R3-10-note-2-D1,
> EL-D2, RC-R3-11, SESSION-D4). Analysis code: `vlsi/r3/host/prereg_oc_r3.py` at 019098c. OC result:
> `results/r3/019098c_20261103T154237Z_prereg_oc.json`, nonce 3b78a3c36a03c3a6 (data commit e820823). Session
> harness: `vlsi/r3/host/r3_session.py` at 019098c. Registration commit: the last commit touching this file (the
> harness refuses any later change). No board time is authorised by registration alone. One run on 6698a72d; a
> STOP, FAIL or INCONCLUSIVE outcome is final, and a new attempt needs a new registration.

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
- Target: at least **4 °C** between the coolest and warmest plateaus, ±2.0 °C about base (leg 1 spanned 1 °C). Revised from 3 °C on 2026-11-03 (§4b defect 1).
- Schedule (ABA, then reversed so time and temperature are not collinear):
  `base (30 min) → warm (enclosure, 30 min) → base (30 min) → cool (fan, 30 min) → base (30 min) → warm (30 min)
  → cool (30 min) → base (30 min)`. That is 4.0 h of steps after the 2 h hold-off.
- A plateau is counted from the first readout after |dT/dt| < 0.05 °C/min sustained for 2 min; readouts in the
  transition are kept in the raw data but marked `transition` and excluded from the per-plateau means.
- Step order and the change times are logged by the harness, not typed by hand.

## 3b. Withheld-output recal cycles (added 2026-11-03, F7)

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

## 4b. Acceptance criteria and their operating characteristic (H3, revised 2026-11-03 for RC-R3-11; REGISTRATION-READY)

The owner set the criteria. RC-R3-11 replaces the hysteresis rule. Each criterion has an OC check, coded in
`vlsi/r3/host/prereg_oc_r3.py` (`temp_step_check`, `plateau_pass`, `temp_oc`; code at 019098c). The result is
`results/r3/019098c_20261103T154237Z_prereg_oc.json` (nonce 3b78a3c36a03c3a6). The H3 result
`results/r3/83ef04d_20261103T134339Z_prereg_oc.json` (nonce 0b2e67a1b68b77de) is kept: it is the retired rule's
OC and the ±1.5 °C table.

The OC simulates the §3 schedule at **±2.0 °C steps (TEMP_SPAN = 4 °C, D3)** on a minute grid. It plants
SW-SYNTHETIC effects on MEASURED-HW leg 1 minute residuals (201 minutes, used circularly; SD 0.41 counts) and models:

- first-order thermal lag, τ = 5 min;
- the §3 plateau-keep rule;
- logged T quantised as the XADC 12-bit code, rounded to 0.1 °C (H4).

200 simulations per case, 200 moving-block bootstrap resamples (10-min blocks), 2000 bootstrap draws for the approach CI.

| # | criterion | rule |
|---|---|---|
| C1 | k identified | the 95 % CI half-width of k from the `c + b·t + k·T` fit is ≤ 25 % of \|k\| |
| C2 (RC-R3-11) | no hysteresis | base plateaus approached from below minus those approached from above, on the fit residuals: the **99 %** CI contains 0 **and** the 95 % CI half-width is ≤ 0.5 counts. If C3 finds \|lag\| ≥ 2 min, C2 is computed on T delayed by that lag (registered now) |
| C2a (retired) | owner's original wording | 95 % CI of k_up - k_dn contains 0 and half-width ≤ 25 % of \|k\|. Reported only; it is not a criterion |
| C3 | lag | the B0-T cross-correlation lag is reported. Not a PASS rule; its OC is recovery within ±1 min |
| C4 | held-out | fit on the first 4 plateaus; every 10-min mean of the last 4 plateaus is predicted within the 2.0 count bias tolerance |

**RC-R3-11** (reviewer design error found before data): the original rule could not fail. It PASSed 100 % under both
planted hystereses, because the time term b absorbs a ratchet, and an offset hysteresis adds the same 2h/|ΔT| to both
step ratios. The replacement uses a 99 % CI. A 95 % containment test would falsely fail the null in 5 % of runs or
more, and at ±2 °C its null pass rate was 0.91-0.925, below 0.95.

**OC at ±2.0 °C (019098c):**

| case | C1 | C2 (RC-R3-11) | C2a retired | C4 | lag ±1 min | median k half-width |
|---|---|---|---|---|---|---|
| k 0.42 (Phase A) | 0.945 | 1.000 | 0.99 | 1.00 | 0.86 | 0.077 |
| k 1.0 | 1.00 | 1.000 | 0.99 | 1.00 | 1.00 | 0.078 |
| k 2.24 (leg 1) | 1.00 | 1.000 | 0.98 | 1.00 | 1.00 | 0.080 |
| k 2.24, lag 3 min | 1.00 | 0.985 | 0.995 | 1.00 | 1.00 | 0.089 |
| ratchet (k_up 2.24, k_dn 1.12) | 1.00 | **0.015** | **1.00** | 0.545 | 1.00 | 0.133 |
| offset hysteresis (k 2.24, ±1 count) | 1.00 | **0.000** | **1.00** | 0.43 | 1.00 | 0.182 |
| k 0 | 0.00 | 1.000 | 0.00 | 1.00 | 0.06 | 0.078 |

- C2 fails both hysteresis forms, at 0.015 and 0.000.
- C2 passes the null at 0.985-1.000, which is ≥ 0.95 including the 3-min lag case.
- The retired C2a passes both hysteresis forms at 1.00. That is why it was retired.
- C1 at k = 0.42 is 0.945 with 200 simulations; an earlier 100-simulation run gave 0.97. The ±2 °C span is the
  owner's choice (D3).
- If the fan and enclosure cannot reach ±2 °C, the plan says so before the run, and C1 at k ≈ 0.4 is then
  under-powered.

**Relative criteria at k ≈ 0.** C1 and C2a are undefined at k = 0 (P = 0). If k's CI contains 0, report "k not
resolved" rather than FAIL. C2 is absolute, so it is defined at k = 0.

**Unit tests** (`tests/unit/test_r3_prereg_oc.py`, 13 passed at 019098c):

- `test_plateau_rule_fails_both_hystereses_and_passes_none`: C2 FAILs the ratchet and the offset; the retired rule
  PASSes both; a `plateau_pass` mutation (always true) is caught.
- `test_plateau_rule_null_pass_rate_at_least_095`: k 0.42, 1, 2.24 and lag 3.
- `test_h3_clean_k_and_lag_recovered`, `test_h3_k_bar_fails_when_noise_is_too_large`, `test_h3_heldout_fails_on_a_ratchet`.
- Not directly tested: the sign of the lag fallback. It is exercised only through the lag-3 null case (0.985).

**Temperature resolution (H4).**

- Sysmon die temperature is the XADC 12-bit code, 0.1230 °C per LSB, logged rounded to 0.1 °C. All 20 values seen
  in leg 1 are exactly the reachable codes. Per-readout noise is ≈ 0.14 °C.
- The 0.1 °C logging does not hide the LSB. The code is recoverable as round((T + 273.15) · 4096 / 503.975).
- The effect on the k CI is negligible: the quantisation is modelled in the OC above, and the minute-mean error
  variance is about 1e-4 °C², against a plateau T variance of about 1 °C².
- The cooldown rule (±0.3 °C = 2.4 LSB; slope < 0.05 °C/min over 10 min, slope SE ≈ 0.0013 °C/min) is resolvable.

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

Any gate threshold, any detection claim (the §4b criteria are measurement-validity rules, not gates), whether a temperature-compensated centre is adopted, and the k
resolution needed. Those follow `docs/r3_calibration_route_stage1.md` and the reviewer's choice.

**Status: REGISTERED 2026-11-03 (criteria frozen). Not run.**

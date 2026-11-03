# R3 calibration route, stage 1 (zero board hours)

**EXPLORATORY - not a gate, not pre-registered.** Offline analysis of committed MEASURED-HW raw data (loaded dev
host); the slow-drag attack is SW-SYNTHETIC. Nothing here is PASS or FAIL. A-R3-7 stays STOPPED, leg 1 stays
INCONCLUSIVE (b317d73). No board was touched.

- Script `vlsi/r3/host/calib_route_stage1.py` at 0938451. Result
  `results/r3/0938451_20261103T074420Z_calib_route_stage1.json`, nonce `75301240dce22294`, plus PNGs
  `_recentring`, `_drag`, `_recal` (sha256 in the JSON). Validator strict PASS; a planted stale git_sha FAILs.
- Inputs: leg 1 raw (sha256 checked against the manifest), check D CM-on raw, the check D calibration
  (thr 12, se2_q 322, sr2_q 527), the 893def7 model fits, and the Phase A / STEP A / check C / check D records.
- Block judgement = detector_r3 rung 1 in CM-on (S² var_off > thr² V over 11 ops). Blocks are built from
  captured ops only, so the per-day counts are lower bounds on the chip's.

## 1. The plots

| plot | what it shows | disagrees with a table? |
|---|---|---|
| 893def7 timeseries | B0 climbs slowly with die T, including the dip at about 2.4 h. VCCINT is flat | The 240-min point (1 readout) is at 4625.5 and VCCINT spikes at 4.0 h: an edge artefact. Every residual panel ends on it |
| 893def7 residuals | ±1-count wander at 10-30 min in every model; (e) is the flattest | No |
| 893def7 ADEV | White to about 4 s (slope about -0.33, not -0.5). A plateau of **0.24-0.26 counts from 10 to 400 s** with a bump near 120 s | **Yes**: the doc's "flicker floor about 0.19 counts from 4 s to 7 min" is wrong. 0.19 is only the 1 h value for (a)/(b). (e) is 5 % higher at 1 readout (possibly k × T quantisation) |
| recentring | Capped centres move at most 0.6 counts in 4 h while the ±5-min truth swings ±0.7. The error follows the wander, and the caps lag the hour 3-4 rise | No |
| drag | With a cap, displacement by 4 h is under 2 counts at every ramp. With the cap off it grows linearly, up to 48 counts | No |
| recal | p95 error from 0.3 to 1.7 counts. The single point below 0.25 (120 min / 2 min) is one cycle and is excluded | No |

## 2. Effect sizes and drift against the detection budget

| effect | counts | 95 % CI | source |
|---|---|---|---|
| Phase A positive-control stimulus | -164.2 | none recorded | `results/r3/7ba254d_20261029T115326Z_regime_char.json` |
| Phase A D_on (CM-on, continuous vs single) | +2.15 | [1.94, 2.36] | same |
| Phase A D_off | -0.06 | [-0.23, 0.13] | same |
| Phase A readout perturbation Rd | +0.58 | [0.30, 0.84] | same |
| Phase A temperature coefficient | +0.42 /C | [0.12, 1.04] | same |
| STEP A CM-on minus CM-off (9594f021) | -0.836 | [-1.13, -0.59] | `vlsi/reports/r3_cm_shift_9594f02138ed4b99.json` |
| Check C direct-estimation residual | +0.485 | [0.340, 0.626] | `results/r3/1cdf7cd_20261028T182128Z_check_c.json` |
| Check D delta per E[m] end-point | +0.102 | [0.093, 0.112] | `vlsi/reports/r3_check_d_t_drift_6698a72d47d453be.json` |
| Check D CM-on rate in the first 27 s of a boot | -82 /h | [-118, -44] | same |

No R3 attack beyond the Phase A stimulus has been measured on silicon: the check B positive control was never run.
Phase A's temperature coefficient does not overlap leg 1's (e) value of 2.24 [1.83, 2.70] /C. That is more
evidence that the leg 1 temperature term is confounded with time.

The detector scale: block-mean threshold 9.13 counts; block SD 1.63 from the model, **1.79 measured** on leg 1.
The margin_q budget (check B, 1.69e-10 per window) is used up at a centre bias of **2.65 counts (model σ) or 2.0
(measured σ)**. Under the linear drift model (a) that bias is reached after 9.7 or 7.3 h.

| hours after a centre set at 1 h | drift (a) | drift (e), ΔT 0 / 1 / 3 C | P(block false hit), (a), measured σ | margin_q per window, (a) | P(window ALARM), 13-count attack against the drift |
|---|---|---|---|---|---|
| 0 (bias 0) | 0 | 0 | 3.5e-7 | ~1e-16 | 1.000 |
| 1 | 0.27 [0.15, 0.38] | -0.09 / 2.15 / 6.6 | 4.6e-7 | 4e-16 | 1.000 |
| 4 | 1.09 [0.62, 1.53] | -0.09 / 2.15 / 6.6 | 3.6e-6 | 2e-13 | 1.000 |
| 24 | 6.55 [3.7, 9.2] | -0.09 / 2.15 / 6.6 | 0.075 | 0.32 | 0.020 |

For an attack exactly at the threshold scale (9.13 counts), the window-ALARM probability falls from 0.98 to about
0.6 at 4 h of drift. The -164 stimulus is always caught. Model (e)'s ΔT values are assumed excursions: they have
not been measured beyond 1 C.

**A fixed centre cannot serve the 24 h gate.** It stays inside the margin budget for about 7 to 10 h under (a). A
2 C temperature change under (e) costs about the same. At 24 h it trips margin_q almost at once, and misses
attacks near the threshold scale.

## 3. Verdict-gated benign re-centring (replay)

The centre is updated only from readouts with no block hit and no per-op hit against the current centre. Error is
measured against a truth proxy, the centred rolling mean, at ±5 min and ±30 min.

| leg 1 | p95 error (±30 min) | p95 (±5 min) | ADEV 1 h of y - c | OC worst P(PASS \| 0) / P(PASS \| 0.2), information only |
|---|---|---|---|---|
| fixed | 1.04 | 1.14 | 0.28 | registered 0.4077 |
| step / EWMA, cap 0.25 | 0.85 | 1.03 | 0.25 | 0.411 / 0.316 |
| cap 0.5 | 0.72 | 0.89 | 0.23 | 0.416 / 0.317 |
| cap 1.0 | 0.54 | 0.74 | 0.20 | 0.427 / 0.317 |
| EWMA, cap off (τ 10 min) | 0.31 | 0.43 | 0.075 | not run |

On check D (24 boots, 19 min), every cap gives a p95 of 1.0-1.1, against 1.10 for a fixed centre. The per-boot
offsets from reprogramming (boot SD 0.49) are far faster than any cap. **Every reprogramming needs its own
calibration.** Re-centring at ≤ 1 count/h trims the hour-scale trend but not the 2-30 min wander. It does not
make the in-leg noise re-check runnable (about 0.42 against 0.95).

## 4. Slow drag (SW-SYNTHETIC: ramp added to every op from 1 h)

- **Ramp at or below the cap:** zero extra block hits and zero gated readouts. The verdict gating does not see it.
  With a cap the drag rate is at most the cap, so the time to hide a 13-count attack (need 3.87 counts) is at
  least **15.5 / 7.7 / 3.9 h** for caps 0.25 / 0.5 / 1.0, and 43 / 22 / 11 h for a 20-count attack. A benign
  drift in the same direction shortens this by up to (cap + benign rate).
- **Ramp more than about 2× the cap:** the centre lags, block hits accumulate, and ALARM and margin_q fire within
  the leg.
- **Mutation control, cap off:** a 13-count attack is hidden in 0.24 to 2.1 h (ramps 16 to 2 counts/h), with no
  ALARM and at most 16 hits. **The cap is the only protection.**
- **Cumulative-update budget:** it cannot be set to separate drag from benign drift. Benign drift reaches 6.5
  counts in 24 h under (a), more than the 3.87 counts of drag that hide a 13-count attack.

## 5. Periodic benign re-calibration (output withheld during the recal)

No interval from 5 to 120 min with a recal of 0.5 to 10 min reaches p95 error ≤ 0.25 counts over ≥ 5 cycles, at
either truth proxy. The best is about 0.30-0.38 with a 10-min recal at intervals of 5-45 min (availability 33-82 %).
On drift alone, (a) would allow an interval of 0.92 h [0.65, 1.62]. The binding limit is the 0.25-count wander at
10-400 s. **0.25 counts is the wrong target.** The bias the detector tolerates is about 2 counts, which a recal
every few hours meets easily: the error is under about 1.2 counts everywhere on leg 1.

## 6. Temperature-step characterisation

A draft only, not registered and not run: `docs/prereg_r3_temp_step_DRAFT.md`. About 7.6 board hours per run.

## 7. Route comparison (for the reviewer; none chosen)

| route | what the data says now | what it must prove | needs |
|---|---|---|---|
| Benign re-centring, rate-capped | Tracks the hour trend only; the attacker can drag at the cap rate unseen; no help with per-boot offsets | A cap that is both above benign drift (≥ 0.3-0.4 /h, ~1 under (e) with T swings) **and** slow enough that time-to-blind exceeds a re-attestation interval; a trusted re-anchor to bound cumulative drag | No rebuild; 4-5 h validation leg; red-team sign-off |
| Periodic benign recal (output withheld) | A recal every 2-4 h keeps the bias well under the ~2-count budget; costs availability; recal windows must be trusted benign | Recal immune to an attacker active during the recal (the centre can be poisoned by one recal); availability target | No rebuild; a 24 h schedule run; recal-poisoning analysis |
| Temperature-compensated centre c(T) | Best AIC on leg 1 but k disagrees with Phase A (2.24 vs 0.42 /C); confounded | k identified at a fixed time since programming, no hysteresis or lag, predicts held-out steps | No rebuild; ~7.6 h temperature-step run (draft) |
| Reference / differential ring | Would cancel common-mode T/V drift and possibly part of the wander; untested | Difference signal drift < ~0.1 /h and lower ADEV at 10-3600 s; attack still visible in the difference | **RTL change + re-synthesis (explicit user go)** and re-run of: verify_r3 (formal EQ/PD/P8, sims, CDC 1e6-read bench, post-route), ring-loop lock (LUT/pin/route), LUT budget ≤ 24,450, PUF key reconstruction 20/20 + helper leak check, secret inventory, calibrate_load / fail-closed lines, cm_model (σe, σreal), check D calibration and c_on, Phase A regime cells, check C direct estimation, A-R3-7 legs under a new pre-reg; 4-8 board h after the build |

The routes combine: per-programming calibration is needed in every route (check D), and a capped re-centring is
only safe paired with a trusted periodic re-anchor.

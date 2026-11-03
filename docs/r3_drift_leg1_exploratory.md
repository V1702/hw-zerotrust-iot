# R3 A-R3-7 leg 1: exploratory analysis

**EXPLORATORY - not a gate, not pre-registered.** Tier: MEASURED-HW (analysis), loaded dev host. Nothing here is a
PASS or FAIL, and nothing here changes the registered verdict: **leg 1 stays INCONCLUSIVE (b317d73), A-R3-7 stays
STOPPED and not adopted.**

- Source: `vlsi/reports/r3_drift_leg1_6698a72d47d453be_20261102T150113Z.jsonl`. Its sha256 `1aa050fc...e66d` was
  checked against the manifest before reading.
- Script: `vlsi/r3/host/drift_leg1_explore.py` at 070b92f.
- Output: `results/r3/070b92f_20261103T063850Z_drift_leg1_exploratory.json`, nonce `e6c0258d9e77e450`, plus three
  PNGs (timeseries, residuals, adev) whose sha256 values are in the JSON.

## Correction to the record

The registered in-leg OC's worst model is **mbb_4096, P(PASS | flat) 0.4077** (P(PASS | 0.2) 0.3155). mbb_256 scored
0.6014. The "0.60" in the session brief, and in the A-R3-7-STOPPED record (84b469f), is the mbb_256 value, not the
worst. The verdict is unchanged: both values are under 0.95. This analysis reproduces every per-model value of the
registered OC exactly (ar1 0.9998, mbb_1 1.0, mbb_16 0.9789, mbb_64 0.8373, mbb_256 0.6014, mbb_1024 0.419,
mbb_4096 0.4077, mbb_6096 0.4644).

## 4. Readout vs time (10-min means; die temperature and VCCINT from sysmon)

There are 32158 readouts, one every 0.443 s (median), over 4.0 h. The SD within each bin is about 1.0 count. The
10-minute means span 4622.77 to 4624.50 counts, a range of 1.7 counts. Die temperature rises from 35.6 to 36.7 C.
VCCINT is flat at 1.0025 to 1.0027 V.

| min | n | mean | temp C | VCCINT V |
|---|---|---|---|---|
| 0 | 1405 | 4623.151 | 35.56 | 1.00255 |
| 10 | 1451 | 4623.557 | 36.02 | 1.00257 |
| 20 | 1447 | 4623.593 | 36.12 | 1.00252 |
| 30 | 1441 | 4623.310 | 36.15 | 1.00254 |
| 40 | 1423 | 4623.282 | 36.16 | 1.00258 |
| 50 | 1301 | 4623.415 | 36.22 | 1.00253 |
| 60 | 1401 | 4623.060 | 36.20 | 1.00258 |
| 70 | 1399 | 4622.853 | 36.16 | 1.00258 |
| 80 | 1396 | 4622.770 | 36.18 | 1.00254 |
| 90 | 1394 | 4623.115 | 36.17 | 1.00254 |
| 100 | 1392 | 4623.036 | 36.25 | 1.00255 |
| 110 | 1385 | 4623.669 | 36.47 | 1.00259 |
| 120 | 1356 | 4623.675 | 36.49 | 1.00259 |
| 130 | 1351 | 4623.403 | 36.33 | 1.00256 |
| 140 | 1336 | 4622.895 | 36.32 | 1.00252 |
| 150 | 1332 | 4623.441 | 36.44 | 1.00255 |
| 160 | 1310 | 4623.502 | 36.54 | 1.00254 |
| 170 | 1303 | 4624.207 | 36.65 | 1.00255 |
| 180 | 1296 | 4623.741 | 36.60 | 1.00254 |
| 190 | 1244 | 4623.850 | 36.56 | 1.00260 |
| 200 | 1151 | 4624.074 | 36.69 | 1.00258 |
| 210 | 1204 | 4624.111 | 36.64 | 1.00257 |
| 220 | 1248 | 4624.496 | 36.55 | 1.00267 |
| 230 | 1191 | 4624.170 | 36.59 | 1.00262 |

(The 240-min bin holds 1 readout at the 4.0 h edge.) The hour-2 dip and the hour 3 to 4 rise follow the
temperature trace. The series is not a decay; it climbs slowly.

## 5. Trend models (240 one-minute means; time t in hours since programming; T is die temperature)

CIs are 95 % moving-block bootstrap intervals (10-min blocks, 300 reps). AIC is computed on the 1-minute means.

| model | parameters (95 % CI) | ΔAIC | trend slope at 4 h | time to slope < 0.1 /h (95 % CI) |
|---|---|---|---|---|
| (a) linear | b = +0.273 /h [0.155, 0.383] | 60.2 | +0.273 | never (not decaying) |
| (b) c + A e^(-t/τ) | τ = 200 h (fit bound) [0.94, 200]; A = -55 [-74.5, -1.0] | 62.6 | +0.270 | 202 h [2.5, 263]: unidentified |
| (c) double exp | τ1 6.0 h [1.7, 129], τ2 9.7 h [1.8, 200]; amplitudes ±55..83, CIs span 10^4 | 1.0 | +0.882 | 42 h [7.5, 802]; 29 % of reps never fall below |
| (d) a + k T | k = +1.13 counts/C [0.66, 1.53] | 68.5 | 0 (no time term) | n/a |
| (e) c + A e^(-t/τ) + k T | τ = 19.3 min [12.2, 30.7]; A = +2.12 [1.56, 2.93]; k = +2.24 counts/C [1.83, 2.70] | **0.0** | ~0 | 1.35 h [0.95, 1.87] (with T held fixed) |

Reading the table:
- Models (a), (b) and (d) are clearly worse.
- Model (c) is within 1 AIC of (e), but none of its parameters are identified: two large opposite-sign
  exponentials cancel. Its time-below estimate is not meaningful.
- Model (b) has no decay to fit. Its time constant runs to the 200 h bound, so it is a linear model in disguise.
- Model (e) fits best. It has a small early settling (A = +2.1 counts, τ about 19 min) on top of a temperature term
  of about 2.2 counts/C.
- Caution on (e): temperature and time are confounded. T rose about 1 C over the leg, monotonically apart from the
  hour-2 plateau. The temperature coefficient is not causally established, and its time-below figure holds T fixed,
  so it is not the registered observed slope.
- Residual plot: `..._residuals.png`.

## 6. Noise: Allan deviation of the residuals (τ from 1 readout to 1 h)

The local log-log slope is about -0.5 for white noise, 0 for flicker and +0.5 for a random walk.

| residuals after | 0.44 to 4 s | 4 to 44 s | 44 to 440 s | 440 to 3600 s | ADEV at 1 h |
|---|---|---|---|---|---|
| (a) linear | white (-0.33) | flicker (-0.03) | flicker (-0.09) | flicker (-0.19) | 0.188 |
| (b) exp | white (-0.33) | flicker (-0.03) | flicker (-0.09) | flicker (-0.19) | 0.188 |
| (c) double exp | white (-0.33) | flicker (-0.03) | flicker (-0.11) | white-like (-0.87) | 0.076 |
| (d) temperature | white (-0.34) | flicker (-0.04) | flicker (-0.22) | flicker (-0.04) | 0.174 |
| (e) exp + temperature | white (-0.34) | flicker (-0.04) | white-like (-0.33) | white-like (-0.52) | 0.075 |

- Single readouts are white, with ADEV about 0.9 counts.
- From about 4 s to at least 7 min the noise sits on a flicker floor of about 0.19 counts, and nothing in the time
  models removes it.
- Only the temperature-bearing model (e), and the over-flexible (c), bring the long-τ end back down toward white,
  to 0.075 counts.
- No random-walk region appears within 1 h.
- Caveat: the series is treated as uniform at the median period. Windows with no usable ops are dropped, so the τ
  values are approximate across gaps.

**In-leg OC recomputed on residuals, for information only.** The registered verdict stays INCONCLUSIVE whatever
this shows. Residuals plus the leg mean were run through the registered `noise_segments` and `oc` path, with seed
4242 and 10,000 sims per model.

| noise from | worst P(PASS \| flat) | worst model | P(PASS \| 0.2) | mbb_256 |
|---|---|---|---|---|
| registered re-fit (reproduced) | 0.4077 | mbb_4096 | 0.3155 | 0.6014 |
| residuals after (b) | 0.4074 | mbb_4096 | 0.3156 | 0.6016 |
| residuals after (c) | 0.4087 | mbb_4096 | 0.3165 | 0.5999 |
| residuals after (e) | 0.5695 | mbb_1024 | 0.2118 | 0.6763 |

Unmodelled decay did **not** inflate the noise estimate. Removing an exponential, single or double, changes nothing,
because `noise_segments` already removes a line and a quadratic. Removing the temperature term lifts the worst case
from 0.41 to 0.57, which is still far below 0.95. What drives it is slow wander at block lengths of 256 to 4096
readouts (about 2 to 30 min), with flicker character. Temperature explains part of that wander.

## 7. Delta

The registered `delta_table` was used. The ± figures are the registered 95 % half-widths.

| hour | delta | 95 % CI | n_ops | die temp C |
|---|---|---|---|---|
| 2 | 0.0920 | [0.0879, 0.0962] | 510387 | 36.24 |
| 3 | 0.0897 | [0.0854, 0.0939] | 487268 | 36.46 |
| 4 | 0.0931 | [0.0886, 0.0976] | 447374 | 36.60 |

The spread is 0.0034, matching the registered figure. Delta against die temperature is +0.0017 per C, from 3
points over 0.36 C: descriptive only, and not distinguishable from zero. Delta is stable here. Check D's +0.102 was
a different regime and calibration.

## 8. Early segment vs check D's transient

Check D (`results/r3/b5946b1_*_check_d_t_drift.json`) reported:
- CM-on, over the first 27 s after each boot: -82 counts/h [-118, -44].
- CM-on, across 24 boots: -3.68/h over 19 min.
- CM-off, 1-minute blocks: τ 15 min [8.5, 43]. That fit crossed 6 reprograms, so it is not a warm-up constant.
- No temperature was recorded.

| leg 1 segment | slope /h | naive SE | n |
|---|---|---|---|
| first 60 s (readouts from 19.3 s) | +43 | 30 | 99 readouts |
| first 600 s | -0.91 | 0.61 | 1405 readouts |
| first 20 min (1-min means) | +1.72 | 1.12 | 20 means |
| first 60 min, exp fit | A -0.26 counts, τ 7.2 min, initial slope +2.2 /h | | 60 means |

**Not supported:** a match to check D. Leg 1 shows no -82/h fall in its first minute (its estimate is +43 ± 30, the
opposite sign), and no 15-min decay of any size that matters (amplitude 0.26 counts). The die warmed 35.1 to 36.1 C
over the first 20 min. Leg 1 began after a 76-minute power-off with one programming. Check D reprogrammed every
~55 s, so its "transient" is better read as a per-boot effect of repeated programming, not as warm-up after a cold
start. Not proven either way.

## What is and is not supported

- **Supported:**
  - Over 4 h after a cold start, B0 rises about 0.27 counts/h (CI 0.16 to 0.38).
  - It co-varies with die temperature at about 1.1 counts/C alone, or about 2.2 counts/C with a short settling
    term. The best model by AIC is (e).
  - The noise beyond about 4 s is flicker at about 0.19 counts.
  - The registered noise re-check was not runnable because of slow (2 to 30 min) wander, not unmodelled decay.
  - Delta is stable (spread 0.0034).
- **Not supported:**
  - That the drift is a decay that settles below 0.1/h within any practical hold-off. Models (b) and (c) are
    unidentified, and (e)'s 1.35 h holds T fixed.
  - That temperature causes the drift: it is confounded with time over a 1 C range.
  - That check D's transient appears after a cold start.
  - Any statement about leg 2, CM-off at 4 h, or other boards. One leg, one board.

## Design implications (for the reviewer to choose from; none chosen here)

| option | what the data says | data that would test it | new bitstream? | est. board hours |
|---|---|---|---|---|
| Longer warm-up hold-off | Little to gain. No settling transient larger than about 2 counts after 20 s; the slope at 4 h is still about 0.27/h, set by temperature and wander | Already answered on leg 1 for this board. To replicate, one more cold-start leg of 6 to 8 h | No | 6 to 8 (+1 h power-off) |
| Temperature-compensated centre (c(T) ≈ c0 + k·T, k about 1 to 2.5 counts/C) | Best AIC; lifts the information-only OC worst case 0.41 to 0.57. Confounded with time; T range only 1 C | Thermal steps at a fixed time since programming (fan on/off or enclosure), ≥ 3 °C range, sysmon temperature per readout (already logged). Then fit k on one leg and predict another | No (sysmon already read) | 6 to 10 |
| Reference or differential ring (cancel common-mode temperature and voltage drift) | Would remove the shared temperature term and part of the flicker if it is common-mode; untested | Two rings on one die, CM-on, one 4 h leg: the drift and ADEV of the difference against each ring alone | **Yes**: RTL plus re-synthesis (explicit user go), formal and sims | 4 to 8 after the build |
| Online benign-only re-centring with a bounded rate | The trend to track is about 0.3 counts/h and the flicker floor about 0.19 counts at 10 to 3600 s. A rate cap of about 0.5 counts/h would follow it. Attack interaction not analysed | Offline replay of the re-centring on leg 1 (0 board hours) for the residual slope; then a red-team analysis of how fast an attacker could drag the centre under the cap; then one 4 h validation leg | No | 0 for the replay, 4 to 5 to validate |

The board-hour figures are estimates. They exclude the ≥ 60 min measured power-off before each leg. Any board run
needs a new pre-registration and the reviewer's go.

## Record correction, 2026-11-03 (append-only; the text above is left as written)

**The noise floor is 0.24-0.26 counts at 10-400 s, not "about 0.19 counts from 4 s to 7 min" (lines 94, 159 and
176 above).** 0.19 (0.188 in the table at lines 87-88) is only the 1 h ADEV value of models (a) and (b). Between
10 and 400 s the residual Allan deviation sits on a plateau of 0.24-0.26 counts, with a bump near 120 s.
Evidence: `results/r3/070b92f_20261103T063850Z_drift_leg1_exploratory_adev.png` (committed in 893def7, produced by
`vlsi/r3/host/drift_leg1_explore.py` at 070b92f), read in `docs/r3_calibration_route_stage1.md` §1 (f2d62d9). The
893def7 commit message ("flicker floor ~0.19 counts to 1 h") carries the same error and cannot be changed. No
verdict, threshold or OC value depended on 0.19.

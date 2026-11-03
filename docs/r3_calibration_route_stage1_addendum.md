# R3 calibration route, stage 1 addendum (reviewer follow-up; zero board hours)

**EXPLORATORY - not a gate, not pre-registered.** This is an offline analysis of committed MEASURED-HW raw data from a loaded
dev host. The recal projections are MODEL-PROJECTED, and the poisoning attack is SW-SYNTHETIC. Nothing in this addendum
is a PASS or a FAIL. A-R3-7 stays STOPPED and leg 1 stays INCONCLUSIVE (b317d73). No board was touched.

- The script is `vlsi/r3/host/calib_route_stage1b.py` at b0766cd. It reuses the detector mirror and loaders from
  `calib_route_stage1.py`.
- The result is `results/r3/b0766cd_20261103T084000Z_calib_route_stage1b.json`, nonce `6c081a916d1a5d26`.
- Detection is computed with the attack S on every op and the centre biased by b against it (|S - b|). Each tumbling
  window of 16 blocks is scored on P(≥ 4 hits). That probability is scaled to 1 s and to 1 h at the design CM-on rate,
  84,700 ops/s, which gives 481 windows/s. That rate is an ESTIMATE from `config/r3_cm_check_c.json`.
- The windows are treated as independent. On the real detector, history slides and hits are correlated by the wander,
  so the real detection is lower than these figures.

## 1. Validator (verbatim)

The stage-1 stamp checked on HEAD f2d62d9 fails in both modes:

```
== strict
FAIL results\r3\0938451_20261103T074420Z_calib_route_stage1.json 09384514b9 75301240dce22294 git_sha 09384514b9 != HEAD f2d62d9b9b
VALIDATOR FAIL
== --data-commits-ok
FAIL results\r3\0938451_20261103T074420Z_calib_route_stage1.json 09384514b9 75301240dce22294 git_sha 09384514b9 is stale: 3 non-data paths changed since
VALIDATOR FAIL
```

A copy of the stage-1 stamp with its git_sha replaced by 893def7 (the planted-stale check) also fails:

```
FAIL ...\scratchpad\planted_stale.json 893def74a8 75301240dce22294 git_sha 893def74a8 != HEAD f2d62d9b9b
VALIDATOR FAIL
```

**--data-commits-ok was not used for the 0938451 stamp.**

- f2d62d9's "strict PASS" was run before that commit, while HEAD was still 0938451. Once f2d62d9 landed, the stamp
  became stale even under `--data-commits-ok`.
- The cause is that f2d62d9 bundled three non-data paths (two docs and `current_state.md`) with the data.
- The stamp is internally consistent, since the code at 0938451 produced it. But it can no longer be validated on a
  later HEAD. That is a process defect, recorded here.

The new stamp was validated on its own code commit b0766cd before any later commit:

```
PASS results\r3\b0766cd_20261103T084000Z_calib_route_stage1b.json b0766cdb56 6c081a916d1a5d26
VALIDATOR PASS
FAIL ...\scratchpad\planted_stale_1b.json f2d62d9b9b 6c081a916d1a5d26 git_sha f2d62d9b9b != HEAD b0766cdb56
VALIDATOR FAIL
```

## 2. The three committed stage-1 plots

| plot | axes and units | what it shows | anomalies |
|---|---|---|---|
| `_recentring` | Top: centre in counts against time since programming (h, 0-4). Bottom: centre minus the ±5-min truth, in counts, with a green band at ±0.25 | The truth swings 4622.7-4624.5. The fixed centre sits at 4623.15, and the capped centres rise only 0.2/0.4/0.6 counts by 4 h. The error tracks the wander, ±0.5 for the first 2.5 h, then falls to -1.0 to -1.4 at 3-4 h | The fixed centre (first-10-min mean) starts 0.12 above the truth at t = 0. The truth edges are one-sided (reviewer finding 2). Every cap is indistinguishable from the fixed centre until about 2.5 h |
| `_drag` | Maximum centre displacement after attack start, in counts (labelled "by 4 h"), against attacker ramp (counts/h, log scale, 0.25-16). Red dotted lines at 3.87 and 10.87, which are 13 and 20 minus thr_b | Cap off: displacement grows linearly, to 48 counts at 16/h. Capped: at most about 1.8 counts, peaking near a 2/h ramp and falling at faster ramps | The fall at fast ramps comes from verdict gating freezing the updates (hits), not from the cap. The red lines are the 50 % hit point (reviewer finding 1), corrected in §4. The displacement includes benign re-centring |
| `_recal` | p95 of the absolute centre error against the ±30-min truth, in counts, against serving interval (min, 5-120). One line per recal length (0.5-10 min); red line at 0.25 | Values range 0.22-1.68 and are non-monotonic. The 10-min recal is lowest (0.30-0.68) | The spikes (0.5-min recal at 90 min: 1.68) are small-sample effects, since n_cycles falls to 1-3 at 60-120 min and the plot does not mark n. The point below 0.25 (120 min / 2 min) is a single cycle. The truth edges and the recal-truth overlap bias it (reviewer findings 2 and 4) |

## 3. Attack effect sizes: reconciliation

| effect | counts | measured or assumed | source |
|---|---|---|---|
| Phase A co-tenant stimulus (positive control) | -164.2 | **MEASURED** on silicon. The only measured attack-like shift | `results/r3/7ba254d_20261029T115326Z_regime_char.json` `result.positive_control.shift`. Its validity floor of ≥ 3 counts/op is set at `config/r3_regime_char.json:79` |
| Checks B / C / D positive control | same stimulus; no count design value | The check B PC was **never run** (`vlsi/reports/r3_cm_check_b_5dc0b8f937c7f1de.json`: "not run (the harness runs it only after the benign phase)"). C and D were stopped before their PC | `vlsi/r3/host/cm_check_b.py:74-94`, `cm_check_c.py:359` |
| "13-count" attack | 13 | **ASSUMED**. It is rule v2's CM-OFF per-op minimum detectable shift (ALARM within 48 ops in ≥ 95 % of 64-op blocks), not a measured attack and not a CM-on block value | `vlsi/reports/r3_rule_v2_calibration_6698a72d47d453be_check_d.json` `fit.detection_power.alarm.min_shift_lsb`; definition at `config/r3_detector_rule.json:54`; used at `calib_route_stage1.py:48` |
| Check C no-c_on stand-in shift | -0.983 | ASSUMED stand-in (model) | `config/r3_cm_check_c.json:59` |
| Check C sensitivity shifts | 0.334, 0.15 | ASSUMED (worst bin, CI half-width) | `config/r3_cm_check_c.json:62-63` |
| Phase A materiality | 3.0 /op | ASSUMED decision bar | `config/r3_regime_char.json:96` |
| Handoff "2-4 counts" | 2-4 | **ASSUMED. Not found anywhere in the repo**, so it lives only in the reviewer's handoff | none |
| Benign shifts (D_on +2.15, STEP A -0.836, check C +0.485, ...) | see stage 1 §2 | MEASURED, benign | stage 1 doc §2 |

### Fixed-centre budget at effects 2 / 3 / 4 / 13 counts

Measured block SD is 1.79 and thr_b is 9.13. The centre is set at 1 h. The table gives P(ALARM) per window, then
P(ALARM within 1 s).

| h | model, bias | benign margin_q per window | S = 2 | S = 3 | S = 4 | S = 13 |
|---|---|---|---|---|---|---|
| 0 | none, 0 | ~1e-16 | 3e-15 / 1e-12 | 2e-11 / 8e-9 | 3e-8 / 1.7e-5 | 1 / 1 |
| 1 | (a) 0.27 | 4e-16 | 2e-16 / 9e-14 | 2e-12 / 8e-10 | 5e-9 / 2e-6 | 1 / 1 |
| 4 | (a) 1.09 | 2e-13 | 4e-20 / 2e-17 | 1e-15 / 5e-13 | 8e-12 / 4e-9 | 1 / 1 |
| 8 | (a) 2.18 | 6e-10 (**over the 1.69e-10 budget**) | ~0 | ~0 | 4e-16 / 2e-13 | 1 / 1 |
| 24 | (a) 6.55 | 0.32 | 1e-6 / 6e-4 | 1e-9 / 6e-7 | 4e-13 / 2e-10 | 0.020 / 1.000 |
| 1-24 | (e) ΔT 0 (bias -0.09) | 2e-16 | 1e-15 | 8e-12 | 2e-8 / 9e-6 | 1 / 1 |
| 1-24 | (e) ΔT 1 °C (2.15) | 5e-10 (over budget) | ~0 | ~0 | 6e-16 | 1 / 1 |
| 1-24 | (e) ΔT 3 °C (6.63) | 0.35 | 2e-6 / 1e-3 | 2e-9 / 1e-6 | 7e-13 / 4e-10 | 0.014 / 0.999 |

The model σ (1.63) gives the same picture, with slightly lower S = 2-4 rates. In the JSON, (e) is time-flat after 1 h,
so its rows depend only on ΔT.

**Attacks of 2, 3 and 4 counts are not detected by this detector at any bias, even with a perfect centre.**

- The per-window ALARM probability is at most 3e-8.
- A 4-count attack at zero bias is caught within 1 h with probability 0.06. With 0.02 counts of bias against it, the
  attack is hidden.
- The handoff's 2-4 count attacks are therefore outside the detector's reach. This is a design limit of thr_b = 9.13
  over an 11-op block, not a drift problem. No calibration route fixes it.

## 4. Bias tolerance derived from the detector (replaces the asserted "~2 counts")

| block SD, thr_b | (i) bias at which margin_q uses the 1.69e-10/window budget | (ii) S = 13: bias where detection < 0.95, one window / 1 s | S = 13: bias where P(ALARM in 1 h) < 0.05 (hidden) | S = 2 / 3 / 4 |
|---|---|---|---|---|
| 1.63, 9.0 | 2.51 | 4.34 / 6.71 | 8.69 | below 0.95 at zero bias |
| 1.63, 9.13 | **2.64** | 4.22 / 6.58 | 8.56 | same |
| 1.79, 9.0 | 1.88 | 4.38 / 6.97 | 9.15 | same; S = 4 hidden from bias 0.15 |
| 1.79, 9.13 | **2.00** | 4.25 / 6.85 | 9.02 | same; S = 4 hidden from bias 0.02 |

**The binding tolerance is (i): 2.0 counts (measured σ) to 2.64 (model σ), from false margin_q, not from missed
attacks.** For the 13-count attack, detection is lost only above about 4.2 counts of bias.

**Corrected slow drag (replaces stage 1's 15.5 / 7.7 / 3.9 h):** these are the times, at caps 0.25 / 0.5 / 1.0 counts/h
and ignoring benign drift, to displace the centre enough to hide a 13-count attack.

| criterion | displacement needed | hours at caps 0.25 / 0.5 / 1.0 |
|---|---|---|
| Per-second detection falls below 0.95 | 6.85 | 27.4 / 13.7 / 6.8 |
| Hidden: P(ALARM in 1 h) < 0.05 | 9.02 | 36.1 / 18.0 / 9.0 |

Stage 1's "need = S - thr_b" was the 50 % hit point, so its times were too short. In that sense they were conservative
for the defender; the reviewer read the direction the other way, and the arithmetic above shows they were short.
Correlated hits would lower the real displacement needed.

## 5. Periodic recal (leg 1 measured; ±5-min truth, full windows only)

- "Bias" means |centre - truth|.
- "Over 2.0" is the fraction of serving time where the bias exceeds the 2.0 tolerance.
- Projected rows (MODEL-PROJECTED) use the measured serving-start error plus the linear drift (a), at the point slope
  and at the CI-upper slope. **They leave out the wander**, and the measured rows show the projection is about
  0.4-0.6 counts low.

| interval | recal | availability | n independent | measured: p95 bias before recal / max / over 2.0 | projected (a): p95 before recal / over 2.0 | projected (a) CI-hi: p95 / max / over 2.0 / over 2.64 |
|---|---|---|---|---|---|---|
| 0.5 h | 2 / 5 / 10 min | 93.8 / 85.7 / 75 % | 5 / 5 / 4 | 1.20 / 1.72 / 0; 1.03 / 1.74 / 0; 1.00 / 1.50 / 0 | 0.43-0.54 / 0 | 0.48-0.59 / ≤ 0.84 / 0 / 0 |
| 1 h | 2 / 5 / 10 | 96.8 / 92.3 / 85.7 | 2 | 1.21 / 1.98 / 0; 1.07 / 1.77 / 0; 0.84 / 1.50 / 0 | 0.56-0.67 / 0 | 0.67-0.78 / ≤ 1.03 / 0 / 0 |
| 2 h | 2 / 5 / 10 | 98.4 / 96.0 / 92.3 | 1 | 1.38 / 1.83 / 0; 1.45 / 1.66 / 0; 1.34 / 1.54 / 0 | 0.84-0.95 / 0 | 1.06-1.17 / ≤ 1.42 / 0 / 0 |
| 3 h | 2 / 5 / 10 | 98.9 / 97.3 / 94.7 | 0 (does not fit) | none | 1.11-1.22 / 0 | 1.44-1.55 / ≤ 1.80 / 0 / 0 |
| 4 h | 2 / 5 / 10 | 99.2 / 98.0 / 96.0 | 0 | none | 1.38-1.49 / 0 | 1.82-1.93 / ≤ 2.18 / ≤ 0.002 / 0 |
| 6 h | 2 / 5 / 10 | 99.4 / 98.6 / 97.3 | 0 | none | 1.93-2.04 / ≤ 0.005 | 2.59-2.70 / ≤ 2.95 / 0.14 / ≤ 0.004 |
| 8 h | 2 / 5 / 10 | 99.6 / 99.0 / 98.0 | 0 | none | 2.47-2.58 / 0.10 | 3.36-3.47 / ≤ 3.72 / 0.35 / 0.15 |

**Check D.** 24 boots, median capture 26.6 s per boot. A 2-10 min recal does not fit inside one boot.

- The SD of the boot means is 0.49.
- A centre carried from the first boot gives |offset| p95 1.34, max 1.37.
- No boot is over 2.0.
- Per-programming recal still needs to be shown on a boot long enough to hold a recal window.

**Reading.** On leg 1, no measured cell (0.5-2 h) ever exceeds the 2.0 tolerance. The p95 bias before recal is 1.0-1.45.

- Projected from the drift alone, intervals up to 4 h stay under 2.0 at the CI-upper slope.
- If the wander missing from the projection (+0.4-0.6) is added, about 3 h is the longest interval that stays clear.
- 6-8 h intervals exceed the tolerance for 10-35 % of the time at the CI-upper slope.
- Availability at a 2-3 h interval with a 5-min recal is 96-97 %.
- This rests on one 4 h leg: n independent ≤ 5, and nothing is measured beyond 2 h.

## 6. Truth-centre sensitivity

Replay p95 |centre - truth|, scored on the centre each readout is judged against (pre-update, reviewer finding 3),
with full windows only:

| centre law | ±5-min mean | ±30-min mean | centred 30-min median | fitted (e) | spread |
|---|---|---|---|---|---|
| fixed | 0.99 | 0.92 | 0.75 | 1.24 | 0.49 |
| step cap 0.25 | 0.88 | 0.79 | 0.66 | 1.11 | 0.45 |
| step cap 0.5 | 0.80 | 0.70 | 0.59 | 1.02 | 0.43 |
| step cap 1.0 | 0.68 | 0.56 | 0.49 | 0.98 | 0.49 |
| EWMA, cap off | 0.46 | 0.33 | 0.33 | 0.84 | 0.51 |

For recal p95 bias, the spread across the four truths is 0.33-0.56 counts per cell. Taking 0.5 h / 5 min as an example:
0.93, 0.65, 0.75 and 1.12 for the four truths.

- **The ranking of the routes is the same under every truth.** The absolute values move by about ±0.25.
- Model (e) gives the largest errors, because it is a smooth 4 h fit that leaves the ±1-count wander in the error
  (RMS against the readouts is 1.07).
- No conclusion here depends on the truth definition. Even the worst-case truth keeps every measured recal cell under
  the 2.0 tolerance.

## 7. Recal poisoning (SW-SYNTHETIC)

**Guard.**

- Accept c_new if |c_new - c_pred| ≤ k·σ_anchor, where c_pred is the previous anchor plus the slope of (a) times the
  elapsed time.
- If not, retry once on the next R minutes. If both fail, raise ALARM; the simulation then resyncs to the true mean.
- The attacker adds the offset to both tries of one cycle.
- σ_anchor is in-sample, at 0.50-0.58 counts.

Poison results are accepted / rejected (ALARM) counts, summed over the four configurations (interval 0.5 or 1 h, recal
5 or 10 min). Benign false rejects and accepts-good are over n = 3-6 cycles.

| guard | benign false reject (1st try) / false ALARM / accepts-good | poison 1 | 2 | 4 | 13 | max undetected poison per recal | hours to hide a 13-count attack by repeated poisoning |
|---|---|---|---|---|---|---|---|
| k = 2 | 0-0.33 / 0 / 1.0 | 11 / 2 | 2 / 11 | 0 / 13 | **0 / 13** | 1.0-1.2 | 3.5-8.2 |
| k = 3 | 0 / 0 / 1.0 | 13 / 0 | 8 / 5 | 0 / 13 | 0 / 13 | 1.5-1.7 | 2.3-5.8 |
| k = 4 | 0 / 0 / 1.0 | 13 / 0 | 10 / 3 | 0 / 13 | 0 / 13 | 2.0-2.3 | 1.8-4.7 |
| **guard off (mutation)** | 0 / 0 / 1.0 | 13 / 0 | 13 / 0 | 13 / 0 | **13 / 0** | unbounded | 1 recal |

- **The guard rejects every poison of 4 or more counts.** That includes the 13-count poison, at every k; the k = 2
  case is asserted as the negative control.
- **With the guard off, every poison is accepted.**
- A 1-2 count poison mostly passes.
- **Repeated sub-threshold poisoning compounds.** At one recal per 0.5 h, an attacker staying under k·σ reaches the
  6.85-count displacement in 1.8-4.7 h. That is faster than the slow drag under a 0.25-0.5 /h cap.
- The guard therefore bounds one recal's poison but not a sequence of them. It needs a trusted anchor that cannot be
  poisoned (for example a recal at programming, or a cumulative-displacement bound against model (a)), and the
  cumulative bound meets the same benign-drift overlap as the drag.
- The benign rates rest on n ≤ 6 cycles with an in-sample σ, so a benign false-reject rate of 0 is not established.

## 8. Record correction

Appended (not edited) to `docs/r3_drift_leg1_exploratory.md`: the noise floor is 0.24-0.26 counts at 10-400 s, not
0.19.

## 9. Code review of `calib_route_stage1.py` (rtl-formal-reviewer, verbatim summary)

1. **(high)** Lines 363-366: time-to-blind uses need = S - thr_b, the 50 % hit point. Corrected in §4; the reviewer
   said the stage-1 times were optimistic for the attacker, but the recomputed times are longer, so they were short.
2. **(high)** Lines 137-141: truth() is one-sided at both ends. The ±30-min truth is biased in the first and last 30
   min, so the stage-1 recal tables are pessimistic early. Fixed here: full windows only.
3. **(med-high)** Lines 158-160 and 175-183: the error is scored after the update, against a truth containing the
   same readout, which flatters loose caps and cap-off. Fixed here: pre-update centre.
4. **(med)** Lines 240-241: the recal readouts overlap the truth window of the first serving points, and the cycle
   phase is fixed at 10 min. Here: sliding starts, full windows; the overlap remains for ±30 min.
5. **(med-high)** Lines 82-100 and 168: the window and margin state is never reset between check D boots, so
   alarm_at / margin_q_at in the check D rows are not trustworthy. n_block_hits is fine.
6. **(low-med)** Line 338: the first gap over 10 s is assumed to be the start of boot 2.
7. **(med)** budget(): thr_b from mean V (Jensen); the centre is set at 1 h while the replay sets it at 10 min;
   P(margin_q) ≈ w³ assumes independence (likely biased low under flicker); the brentq bracket could fail if σ is
   large.
8. **(med)** The stamp checks only `vlsi/r3/host/`. Its other inputs (EXPLORE_JSON, the regime_char / check_c /
   cm_shift / check_d reports, CAL_PATH) are neither hash-checked nor verified as committed. CD.RAW is hashed but not
   compared with the manifest. PNGs are written before the JSON. default=float can emit NaN.
9. **(low-med)** det_consts drops the RTL's `se2_q or 1` / thr > 0xFFFF handling. c_on is unused: the "fixed centre"
   is the first-10-min mean, not the calibration's c_on. check_d_t_drift reads a different key path.
10. **(med)** The slow drag never injects S during the replay. max_displacement and cum_budget_trip_h include benign
    re-centring.

**What changes in the stage-1 doc:**

- The drag times: §4 here supersedes them.
- The recal "no setting reaches 0.25": still true, but the 0.25 target is now replaced by the derived 2.0.
- The check D alarm_at / margin_q_at values: not trustworthy.
- The stage-1 numbers stand as stamped. They are superseded here, not edited.

The new script went through the same reviewer: 7 findings. The fixes are listed in commit b0766cd, and the one left
open is e0 pooling in the projections, noted in the JSON.

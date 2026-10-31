# A-R3-7 pre-registration: drift legs on prod 6698a72d

Status: REGISTERED before any leg data. No leg has run and the board has not been programmed for this check.
Leg 1 waits for reviewer approval. Parameters: `config/r3_drift_legs.json`. Harness: `vlsi/r3/host/drift_legs.py`.
Rule and search: `vlsi/r3/host/drift_oc.py`. Date 2026-10-31, branch phase-r3-fixes.

Tiers: legs MEASURED-HW, loaded dev host. Search: analysis of check D MEASURED-HW data, loaded dev host,
simulated and extrapolated. Mutation controls: SW-SYNTHETIC, noise resampled from check D residuals.

## 1. Reviewer correction RC-R3-1

The drift power check stopped the run at step 3. The rule it applied is withdrawn as a reviewer design error
(the proxy was too strict). The old rule, as written in the protocol and in `drift_char.py`:

> "95% half-width <= 0.05 counts/h"

> "CI wholly inside +-0.2"

The acceptance criterion **|final-window slope| <= 0.1 counts/h is unchanged**. The replacement is an
operating-characteristic (OC) rule:

> A gate is RUNNABLE iff P(PASS | true slope 0) >= 0.90 AND P(PASS | |true slope| = 0.2) <= 0.05, by >= 10,000
> simulations. PASS = |OLS slope over the final window| <= 0.1 counts/h.

The noise model is fitted to check D data. It is AR(1) plus a moving-block bootstrap at each block length, and
the worst case over all of them decides. The withdrawn rule's outputs stay in the results as committed.

## 2. CM-off search (decided before this registration)

Source: `results/r3/*_drift_oc_search.json`, seed 4242, 10,000 simulations per noise model, 0.401 s readout
period. All options, worst case over the noise models:

| Option | Rule | Window | Leg | P(PASS, true 0) | P(PASS, true 0.2) | Statistic SD | RUNNABLE |
|---|---|---|---|---|---|---|---|
| (i) | slope | 60 min | 4 h | 0.7481 | 0.1299 | 0.0871 | no |
| (i) | slope | 60 min | 5 h | 0.7481 | 0.1299 | 0.0871 | no |
| (i) | slope | 90 min | 4 h | 0.9672 | 0.0178 | 0.0474 | **yes, chosen** |
| (i) | slope | 90 min | 5 h | 0.9672 | 0.0178 | 0.0474 | yes |
| (i) | slope | 120 min | 4 h | 0.9988 | 0.0010 | 0.0308 | yes |
| (i) | slope | 120 min | 5 h | 0.9988 | 0.0010 | 0.0308 | yes |
| (ii) | level, final 60 vs preceding 60 | 60 min | 4 h | 0.9946 | 0.0029 | 0.0358 | yes |
| (ii) | level, final 60 vs preceding 60 | 60 min | 5 h | 0.9946 | 0.0029 | 0.0358 | yes |

Leg length does not change the noise statistic, so each pair has one simulation. It only changes how far a
residual transient has decayed (section 7).

CM-off worst noise model at every window: moving blocks of 256 readouts (about 110 s).

Option (iii), readout changes. None is eligible:

| Change | Why it might cut correlated noise | Result |
|---|---|---|
| Faster cadence, 0.107 s, 60 min | More readouts average the white part only | P 0.7396 / 0.1315, not RUNNABLE. Also breaks the identical cadence the two legs must share |
| Longer or repeated bursts | Averages within-readout noise only; the excess over white is correlated over 7-100 s, across readouts | Not evaluated: check D has only 20 ms CM-off bursts |
| Regress on die temperature | Removes the slow noise if it is thermal | Not evaluated: check D logged no sysmon in that session. It would also change what the acceptance slope measures |

**Choice rule, fixed in code before the search ran** (`CHOICE_ORDER`, committed in 61d0f37 before the result
existed): the first RUNNABLE entry, with the least departure from the acceptance criterion first, then the
shorter leg. That gives **slope over the final 90 min, 4 h leg**, exactly this one option.

Disclosed: before running the search I had worked out by scaling that 90 min should land near a half-width of
0.093, inside the OC limit of about 0.119, and the order was written knowing that. Measured: 1.96 x 0.0474 =
0.093. Check D's CM-off data had already been seen, so this choice is not blind to it. It is blind to all leg
data.

CM-on stays at the 60 min rule: P 0.9964 / 0.0019, statistic SD 0.0338, RUNNABLE, on 27 s of contiguous data per
boot (section 7, flag 1).

## 3. The legs

| | Leg 1 | Leg 2 |
|---|---|---|
| Bitstream | 6698a72d (sha256 in config), programmed fresh | the same |
| Power off first | >= 60 min, USB cable pulled, measured | the same |
| State | QUARANTINED, never calibrated | UNCAL, never calibrated |
| CM | on | off |
| Duration | 4.0 h fixed, no extension | 4.0 h fixed, no extension |
| Acceptance | \|OLS slope, final 60 min\| <= 0.1 counts/h | \|OLS slope, final 90 min\| <= 0.1 counts/h |
| DELTA STABLE | required | not estimable: CM-off has T = 0 at every op |
| Start temperature | recorded | within +-2 C of leg 1's start, else STOP |

fsm_r3 has no QUARANTINED to UNCAL path, which is why there are two legs. Both legs share the readout: 0.25 s
continuous-ops burst, 64-record freeze ring, kept ops 1..61, sysmon after each burst. Period about 0.401 s; the
analysis uses the measured median. Host load is the same procedure on both legs and is reported only.

Power off is measured, not attested: `power_off LEG` refuses while the board is enumerated, polls until it comes
back, and writes the absent time. The host-link chip is bus powered, so the slide switch alone does not count.
The leg refuses a mark under 3600 s or more than 1800 s old.

## 4. Verdict of a leg

Evaluated in this order. All of it is computed by `analyze_records`, which also runs the mutation controls.

1. **FAIL (guards).** Any of: closed-output assertion failed at any readout (output-open or wrong state, CM or
   calibrated flag, read from FSM status at every readout, which stops the leg at once); ALARM, margin or
   released counter moved between checkpoints; no end record; an hour under 0.9 coverage (data lost); last
   readout not at the fixed duration; bad-op fraction over 0.001; on CM-on, T derivation under check D's
   thresholds; a crash that loses data.
2. **INCONCLUSIVE (in-leg noise re-check).** After the leg, noise is refitted from the leg's own residuals and
   the OC rule of section 1 is recomputed, 10,000 simulations, worst case, same seed rule. If it no longer holds
   the verdict is INCONCLUSIVE, not PASS, **whatever the slope is**, and the run stops. Residuals: the final
   window less only its own line, so a real final trend is not counted as noise; and from hour 1 to the window's
   start less ONE quadratic, so hour-scale wander stays in. Blocks: 1, 16, 64, 256, 1024, 4096 readouts and half
   the window.
3. **PASS** iff the acceptance slope holds and, on leg 1, DELTA STABLE holds.
4. **FAIL** otherwise.

**DELTA STABLE (leg 1).** Per-hour delta in hours 2, 3, 4, from ops within their own ring window so window-mean
noise does not enter. Stable iff every hourly 95% CI holds the leg's pooled delta AND max - min <= 0.03.
Justification of 0.03 from the power check: hourly half-width 0.0040 and detectable change 0.0082 per unit
E[m|T], so 0.03 is about 3.7 times what the leg can resolve (sampling only, extrapolated).

**Run outcome.** Both legs PASS: proceed to the STEP 3 proposal. Anything else: NOT SETTLED, STOP, report, no
A-R3-7 claim. Leg 2 refuses to start unless it is given leg 1's PASS under this same config. No retries on this
bitstream: a leg with a raw record cannot be started again.

Check E thresholds are not drafted until both verdicts exist.

## 5. Records and crashes

The legs run detached with 1 h checkpoints. Every record is appended as it is taken. `resume` continues after a
host crash without reprogramming, and only if the board is the same boot (cycle counter against wall time, within
10 s), the state is unchanged, and HEAD is the commit the leg started on. The gap stays in the record and coverage
judges it: a crash that loses data is a leg FAIL and is reported. Raw enrolment counts stay in the ignored
`vlsi/reports/r3_drift_raw/`.

Reported after the legs: per-hour table (slope, CI, delta, CI, temperature, VCCINT, coverage), both verdicts,
closed-output assertion failures, validator output. Reported only, never gating: tau per leg from time since
programming, slope against die temperature, host load.

## 6. Mutation controls

`python -m vlsi.r3.host.drift_legs mutations`, through the real `analyze_records`, committed before the board is
programmed:

| Case | Leg | Required |
|---|---|---|
| Flat | 1, 2 | PASS |
| Planted drift +0.3 and -0.3 counts/h | 1 | FAIL |
| Planted drift +0.3 counts/h | 2 | FAIL |
| Planted delta step 0.06 at hour 3 | 1 | FAIL |
| 2x the modelled noise | 1, 2 | INCONCLUSIVE |
| Slow wander, SD 0.4 counts, 30 min correlation time | 1, 2 | INCONCLUSIVE |
| One open sample, one wrong-state sample, no end record, ALARM counter moved, released counter moved, half an hour of data lost | 2 | FAIL |

## 7. Flags for the reviewer

1. **Leg 1 may well end INCONCLUSIVE.** CM-on's 0.9964 rests on 27 s of contiguous data per boot. If CM-on carries
   CM-off's measured noise excess, which that data cannot show, the normal approximation gives P 0.740 / 0.130 at
   60 min, the same size as CM-off's 60 min failure. The in-leg re-check would then return INCONCLUSIVE and stop
   the run. The search was asked for CM-off only, so CM-on stays at 60 min.
2. **Noise slower than the spans shown stays unobserved.** Every search probability is optimistic about it. The
   re-check sees hour-scale noise inside a leg, but not noise slower than a leg.
3. **The acceptance window differs between the legs** (60 vs 90 min). The slope statistics are not directly
   comparable and CM-off's averages over an older part of the transient.
4. **Delta unit.** The protocol says 0.03 counts/T. The code applies 0.03 per unit E[m|T], which is stricter: 0.03
   per T is 0.048 per E[m] at the measured ratio.
5. **"All CIs overlap the pooled delta" is read literally:** each hourly CI must hold the pooled point value. On a
   truly stable leg that alone fails about 5% of the time, outside the OC figures above. The file
   `*_drift_mutations.json` carries the simulated rate.
6. **CM-off residual spacing.** The search decimates check D's 0.107 s windows by 4, so 0.428 s, and treats them
   as 0.401 s, shortening noise time scales by about 6%.
7. **The UNCAL ring burst is first exercised in leg 2.** Synthetic controls do not test the board path. A host-link
   or capture fault there is a leg FAIL.
8. **No in-leg temperature gate.** Only the start temperature is registered. Temperature is logged and reported.
9. **Residual transient (reported, never gates).** If check D's fitted decay were still running, P(PASS) for the
   chosen option would be 0.965 at tau 15 min and 0.916 at tau 43 min (the CI's upper end). That tau crosses
   reprograms, so it is not a warm-up constant. A true transient failing the slope is a correct FAIL.
10. **The operator is needed twice:** the USB cable must be pulled for at least 60 min before each leg.
11. **Each mutation case is one seeded realisation.** The rate of a false INCONCLUSIVE on a truly flat leg is not
    estimated. The flat CM-off control's refit gave P 0.9565, so the margin over 0.90 is not large.
12. **A dry run came first.** The controls ran once on this config before this registration, to check the harness,
    and all came out as required. Nothing was changed after it. The stamped run at the registration commit is the
    result.

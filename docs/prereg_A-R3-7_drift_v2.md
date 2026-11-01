# A-R3-7 pre-registration v2: drift legs on prod 6698a72d

Status: REGISTERED before any leg data. No leg has run and the board has not been programmed for this check.
Leg 1 waits for reviewer approval. Date 2026-10-31, branch phase-r3-fixes.

This supersedes `docs/prereg_A-R3-7_drift.md` (bcba304), which stays as written. Sections 1-2 of v1 (RC-R3-1 and the
CM-off search) stand and are not repeated. Every change is logged in `config/r3_amendments.json` as RC-R3-2 and
A-R3-7-v2.

Parameters: `config/r3_drift_legs_v2.json`. Harness: `vlsi/r3/host/drift_legs.py`. Joint OC:
`vlsi/r3/host/drift_joint.py`. Results: the `*_drift_joint_oc.json` and `*_drift_mutations.json` stamped at the commit
that adds this file.

Tiers: legs and smoke MEASURED-HW, loaded dev host. Joint OC: analysis of check D MEASURED-HW data, loaded dev host,
simulated and extrapolated to a leg. Mutation controls: SW-SYNTHETIC, noise resampled from check D residuals, and a stub
board for the live guard.

## 1. What changed from v1

| | v1 | v2 |
|---|---|---|
| Delta bound wording | 0.03, flagged as a unit question | **RC-R3-2, clarification:** 0.03 counts per unit E[m\|T]. The reviewer's "counts/T" wording was wrong. Number unchanged, code unchanged |
| Leg 1 final window | 60 min | **90 min**, as leg 2. Duration fixed at 4.0 h on both |
| CM-on OC | CM-on noise only | Under both CM-on and CM-off noise models, the worst model decides |
| Gate | OC of the slope rule alone | **Joint OC of the full leg verdict** (section 3) |
| CM-off STABLE | "not estimable" | **NOT-APPLICABLE**, reported so, never PASS. A-R3-7 may claim delta stability for CM-on only |
| Before leg 2 | nothing | **CM-off ring-burst smoke** (section 4) |

Reason for the window: CM-on noise is known only from 27 s spans. Under the CM-off noise model CM-on at 60 min gives
about 0.74 / 0.13, which is not RUNNABLE.

## 2. The legs and the order of a run

| | Leg 1 | Leg 2 |
|---|---|---|
| Bitstream | 6698a72d (sha256 in config), programmed fresh | the same |
| Power off first | >= 60 min, USB cable pulled, measured | the same, begun after the smoke ends |
| State | QUARANTINED, never calibrated | UNCAL, never calibrated |
| CM | on | off |
| Duration | 4.0 h fixed, no extension | 4.0 h fixed, no extension |
| Acceptance | \|OLS slope, final 90 min\| <= 0.1 counts/h | \|OLS slope, final 90 min\| <= 0.1 counts/h |
| DELTA STABLE | required | NOT-APPLICABLE: T = 0 at every op, delta undefined |
| Start temperature | recorded | within +-2 C of leg 1's start, else STOP |

Order: power off, leg 1 PASS, smoke PASS, power off >= 60 min, leg 2. The readout is v1's for both legs.

Leg verdict order, unchanged from v1 section 4: guards FAIL, then in-leg noise re-check INCONCLUSIVE, then PASS iff
the acceptance slope holds and, on leg 1, DELTA STABLE holds, else FAIL. Both legs PASS: proceed to the STEP 3 proposal.
Anything else: NOT SETTLED, STOP, report, no A-R3-7 claim. No retries on this bitstream. Check E thresholds are not
drafted until both verdicts exist.

## 3. Joint OC

Per leg and per noise model, >= 10,000 runs of the full leg verdict with seeds never used before: SETTLES AND, for
CM-on, STABLE AND in-leg noise re-check not INCONCLUSIVE.

> RUNNABLE iff P(leg PASS | flat, stable) >= 0.90 AND P(leg PASS | slope 0.2) <= 0.05, worst noise model.

False-FAIL and false-INCONCLUSIVE rates are reported separately.

**The delta rule, fixed now, before data.** The rule stays "every hourly CI holds the pooled delta AND max - min <=
0.03" unless that pushes the joint OC below 0.90. Then, and only then, it is replaced by one test: **max - min of hourly
delta, hours 2-4, <= 0.03 per unit E[m|T]**, with its own OC: a stable leg passes >= 0.95, a 0.06 step fails >= 0.95.
The config registers `ci_and_spread`, the choice the dry run in flag 2 points at. The joint run is RUNNABLE only if it
picks the rule the config runs. If it picks the other, the config is amended and the OC re-stamped before any leg. If
neither is RUNNABLE: STOP, report.

**Method.** One simulated run gives flat and +-0.2 together: a true slope is additive in the statistic and leaves the
re-check residuals unchanged, since the window line and the pre-span quadratic absorb it. Nesting 10,000 re-check
simulations in 10,000 runs is infeasible, so each run's re-check uses `fast_oc`: exact AR(1) variance, exact mean and
variance plus a normal limit for stitches of >= 50 blocks, 10,000 stitched draws for longer blocks. It is validated in
the same stamped run against the real `analyze_records` on the same synthetic legs, including cases near the bar (1.15x
and 1.3x noise). Any case differing by more than 0.02 in either probability makes the run not RUNNABLE.

Hourly delta: check D CM-on windows drawn with replacement into hours (8977 windows per hour, 3 hours), through
`delta_table`'s formula. A 0.06 step is planted on top for the replacement's own OC.

## 4. CM-off ring-burst smoke

Pre-registered. **Not a drift gate**, and says nothing about drift. After leg 1's PASS, before leg 2's power-off:
program, UNCAL, run the leg-2 readout for 5 min (`drift_legs smoke LEG1_RESULT`).

Required: every sample in the right state, output closed, every kept op within 4591..4651, no ALARM, margin or released
counter movement, no bad ops, at least two checkpoints, an end record, the full 300 s, at least 673 readouts.

- **FAIL = stop, no leg 2.** Leg 2 refuses unless every smoke result under this config is PASS.
- A crashed smoke is a FAIL, not resumed. A second smoke is refused.
- Then power off >= 60 min, which resets the warm-up. Leg 2 refuses a power-off that began before the smoke ended.

Count range basis: check D CM-off, 2,045,635 ops, range 4611..4631, median 4621, SD 2.20. The range is median +-30, the
margin being for drift between sessions. Readout floor: 90% of 300 s at the 0.401 s CM-on cadence. UNCAL cadence on this
readout is not measured; check D's 0.107 s at 20 ms bursts implies about 0.34 s (estimate). Slower than 0.446 s fails the
smoke, by design.

**Mutation run, committed before the board is programmed.** "Guard disabled -> FAIL" is read as a software control. The
RTL guard is not disabled on the board. The real `leg_loop` runs against a stub board with one open sample, then the real
`analyze_smoke`:

| Control | Required |
|---|---|
| Stub, no open sample | loop reaches its end, no stop |
| Live guard on, one open sample | loop stops at that sample, FAIL |
| Live guard disabled, one open sample | loop runs past it, FAIL from the record |
| One synthetic violation each: flag off, open sample, wrong state, counts out of range, ALARM moved, released moved, no end, stopped early | FAIL |
| Clean synthetic 5 min | PASS |

## 5. Leg mutation controls

As v1 section 6, through the real `analyze_records`, with one change: 2x noise on leg 1 now plants 2x the CM-off model.
At 90 min, 2x CM-on's own noise (statistic SD about 0.037) stays inside the OC, so that control can no longer return
INCONCLUSIVE; a flat CM-on leg at CM-off noise is added and must PASS. The result file records `delta_stable` for every case; a unit
test requires NOT-APPLICABLE on a passing CM-off leg.

## 6. Limitations

1. **Noise slower than about 4 h is unobservable here.** The 24 h gate covers it.
2. **Every OC is optimistic about noise above 27 s (CM-on) and 600 s (CM-off):** it is in no model. The in-leg re-check
   sees hour-scale noise inside a leg, not noise slower than a leg.
3. **`--data-commits-ok` is an intermediate-only amendment of the stamp validator.** Phase close runs strict.
4. **Hour-to-hour delta change is modelled as sampling only.** Check D's Cochran p of 0.36 over 24 boots is weak
   evidence of no scatter. A real scatter would make the delta rule's stable-pass figures optimistic.
5. **The joint OC simulates noise, not faults.** `analyze_records`' data-quality FAILs (coverage, last readout, bad ops,
   T anchor) and its guards are not simulated, so false-FAIL excludes them.
6. **`fast_oc` is an approximation.** It decides only the in-leg re-check inside the joint run; the real leg always uses
   the real 10,000-simulation OC. The validation is its evidence.
7. **The smoke's result is bound to the config sha, not to leg 1's nonce.** Leg 1 has one raw record and no retry, so
   there is only one to bind to.

## 7. Flags for the reviewer

1. **The operator is needed for each power-off:** the USB cable is pulled for at least 60 min before leg 1, and again
   after the smoke, before leg 2.
2. **Dry runs came first, disclosed.** Before this registration the joint simulator ran at 500 runs per model, then at
   10,000 on the two worst models, seed 4242. Worst model, CM-off noise, moving blocks of 256 readouts: leg 1 CI rule
   0.9297 / 0.0193, false-INCONCLUSIVE 0.0034, false-FAIL 0.0669; max-min rule 0.9587 / 0.0201; leg 2 0.9624 / 0.0191.
   Single slope rule at 90 min: CM-on noise 1.0 / 0.0 (rounded), CM-off noise 0.9634 / 0.0196. Those runs are why the
   config registers `ci_and_spread`. They are not the result. The stamped run uses seed 7171, so it is out of sample of
   them.
3. **The 0.02 validation tolerance was set after seeing the dry validation** (largest difference 0.0121, on 10 cases). It
   is below the 0.03 margin of the dry joint OC over 0.90.
4. **The reviewer agent's findings** on this harness are recorded in the A-R3-7-v2 amendment entry: fixed before this
   commit, or recorded here as limitations 4, 5 and 7.
5. **False-FAIL on a flat CM-on leg is about 6.7% (dry),** chiefly the slope's own noise tail plus about 3% from the CI
   rule. That is inside the registered bar and it is a real cost: leg 1 has no retry.
6. v1 flags 6-9 still apply: CM-off residual spacing (0.428 s treated as 0.401 s), no in-leg temperature gate, residual
   transient reported only. The UNCAL ring burst is now first exercised in the smoke, not in leg 2.

## 8. Amendment after the first stamped controls (A-R3-7-v2a), before any leg data

The stamped batch at 6fea3a0 (committed as it came, d21ed90) had the joint OC RUNNABLE and **mutation `all_ok` false**.
Two flat controls wanted PASS and got FAIL:

| Control | Got | Cause |
|---|---|---|
| `flat_cm_on_at_cm_off_noise` | FAIL | Settles (0.037) but DELTA STABLE false: a CI missed the pooled delta, spread 0.007 |
| `flat_cm_off` | FAIL | Statistic 0.139, over the 0.1 bound |

Both are outcomes the joint OC prices: false-FAIL 7.1% and 3.6% on that noise model. A single seeded draw cannot be
required to PASS when the rule fails that often, which v1 flag 11 had already noted. Both in one run is unlikely if those
rates are right, about 0.3%, so reseeding would hide the question. The control now measures it.

**The change, fixed before the rate was seen:** each flat control is 500 fresh-seed legs through the real
`analyze_records` with its real 10,000-simulation re-check. Required: PASS rate >= 0.90, the registered bar; no guard
reason on any leg; `delta_stable` NOT-APPLICABLE on every CM-off leg and never on CM-on. PASS, INCONCLUSIVE and FAIL rates
are reported, and they are a check on the joint OC, which uses `fast_oc`, on the real path. If a rate misses, that is a
finding, reported, not a re-run.

No threshold, window, rule or noise model changed. The other seeded controls now draw from a different point in the
stream. Guard controls also now require a guard reason, so a flat leg's own chance FAIL cannot satisfy them. Reviewer
may reject this change; the 6fea3a0 batch stays in the record. The result of record is the batch stamped at the commit
that adds this section.

rtl-formal-reviewer on this change: no blocking finding, recorded not fixed. (a) Removing the flat cases shifts the shared
stream, so the remaining single-draw controls see new noise and the two INCONCLUSIVE ones could flip by chance. (b) A
guard control accepts any guard reason, not the planted one; the flat-rate control's zero-guard-reason check across 1,500
legs is the evidence that a clean synthetic leg carries none. (c) Every leg's re-check shares the fixed seed, which
correlates Monte Carlo error in the runnable threshold across legs without biasing the rate.

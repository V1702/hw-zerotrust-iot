# A-R3-7 pre-registration v3: drift legs on prod 6698a72d

Status: REGISTERED before any leg data. No leg has run and the board has not been programmed for this check. Leg 1
waits for reviewer approval. Date 2026-11-01, branch phase-r3-fixes.

This supersedes `docs/prereg_A-R3-7_drift_v2.md`, which stays as written. Everything in v2 not changed here stands: the
legs and order of a run (section 2), the joint OC method (section 3), the smoke (section 4), the leg controls (section 5).
The change is logged as RC-R3-3 in `config/r3_amendments.json`.

Parameters: `config/r3_drift_legs_v3.json`. Harness: `vlsi/r3/host/drift_legs.py`. Joint OC: `vlsi/r3/host/drift_joint.py`.
Results: the `*_drift_joint_oc.json` and `*_drift_mutations.json` stamped at the commit that adds this file.

Tiers: legs and smoke MEASURED-HW, loaded dev host. Joint OC: analysis of check D MEASURED-HW data, loaded dev host,
simulated and extrapolated to a leg. Mutation controls: SW-SYNTHETIC, noise resampled from check D residuals, and a stub
board for the live guard.

## 1. RC-R3-3: the delta rule

Reviewer ruling 2026-11-01, option C.

- **Old rule:** every hourly delta CI holds the pooled delta AND max - min <= 0.03.
- **New rule, SPREAD ONLY:** max - min of hourly delta, hours 2-4, <= 0.03 per unit E[m|T]. CM-on only. CM-off STABLE stays
  NOT-APPLICABLE. The hourly CIs are still computed and reported; they decide nothing.

**Why.** The CI test is a multiple-comparison test: its false-fail rate rises with every hour tested. Dry sweep, 90 min
window (`vlsi/reports/r3_drift_length_sweep_dry.json`, committed 4bcda91; analysis of check D MEASURED-HW data, loaded dev
host; simulated; 2,000 runs per model, not stamped):

| Leg length | 4 h | 5 h | 6 h | 8 h | 12 h |
|---|---|---|---|---|---|
| Hourly CI miss, leg 1, `off:mbb_256` | 2.65% | 5.55% | 8.8% | 15.4% | 27.65% |
| Slope SD (not leg-length dependent) | 0.046 | 0.048 | 0.047 | 0.047 | 0.047 |

**The v2 clause this overrides.** v2 section 3 reads: "The rule stays "every hourly CI holds the pooled delta AND max - min
<= 0.03" unless that pushes the joint OC below 0.90. Then, and only then, it is replaced by one test". The joint OC was not
below 0.90 (stamped 0.9252), so the clause did not trigger. It is overridden pre-data, by the reviewer, for that defect in
the test, not for a missed target.

**Disclosure.** The order of events is on the record. The reviewer's 0.95 condition came first; 0.9252 missed it; the sweep
done to meet it exposed the defect; the spread-only figure at 0.95 (stamped 0.9586 / 0.0192 at 918e72e, a batch run under
the v2 rule that reported this rule alongside) was seen before this ruling. Reader may weigh that.

Unchanged: window 90 min on both legs, legs fixed at 4.0 h, in-leg noise re-check and its pre-span, every noise model, the
0.1 counts/h acceptance, the 0.03 bound.

## 2. The bar

> RUNNABLE iff joint P(leg PASS | flat, stable) >= 0.95 AND P(leg PASS | slope 0.2) <= 0.05, worst noise model, on both legs,
> >= 10,000 runs per cell. Spread test alone: P(pass | stable) >= 0.95 AND P(fail | 0.06 step at hour 3) >= 0.95.

**If ANY figure misses: STOP and report. No further window or rule change.** The fallback in v2 section 3 is gone.

- False-FAIL and false-INCONCLUSIVE are reported split, per leg and noise model.
- **The in-leg re-check keeps its own RC-R3-1 bar (0.90 / 0.05):** it is part of the verdict the joint OC simulates, and
  raising it would change the rule. Only the joint bar is 0.95.
- **"Step at hour 3" is tested both ways:** from 3 h since programming, and from 2 h (the table's "hour 3"). Both must fail.
- **Seed 7373, never used before** (not 4242 or 9001, dry; not 7171, the v2 batches). Set in the code, recorded in the result.
- **Determinism is shown, not asserted:** the operator runs the joint OC twice at one commit, with `ZT_BATCH_NONCE` set to
  one value and `OPENBLAS_NUM_THREADS=1`, and the two files must be byte-identical. A chunk is seeded alone and summed in job
  order; the body holds no clock; `oc_sha256` covers the body. Same host only: cross-host bytes are not claimed.
- **RUNNABLE also needs >= 10,000 runs and a non-empty `fast_oc` validation,** enforced in the run.

## 3. Mutation controls

All of them, at v3 settings, as one stamped batch. If one no longer behaves as required: STOP, report, no retune.

| Control | Required |
|---|---|
| Drift +-0.3 on CM-on, 0.3 on CM-off | FAIL, not SETTLES, no guard reason |
| Delta step 0.06 from 3 h, from 2 h (new) | FAIL, DELTA STABLE FAIL, no guard reason |
| 2x CM-off noise on CM-on, on CM-off | INCONCLUSIVE |
| Slow wander on CM-on, on CM-off | INCONCLUSIVE |
| Guards: output open, wrong state, no end, ALARM moved, released moved, data lost | FAIL **for the planted reason** |
| Smoke guards, each as above, plus cadence 0.501 s (new) | FAIL **for the planted reason** |
| Smoke clean | PASS, no fail reasons |
| Live guard, stub board: clean, on, disabled | end; stops at the sample; runs past it, FAIL |
| Flat CM-on, CM-on at CM-off noise, CM-off: 500 fresh-seed legs each | PASS rate **not significantly under 0.95** (Wilson 95% upper bound >= 0.95, so at least 466 of 500), no guard reason |

The new step control is last in the seeded list, so the first eight cases see the noise they saw at 918e72e. The guard and
smoke cases that follow it draw new noise.

**The flat-control bar, set before any v3 rate was seen, is the author's choice and the reviewer may reject it.** It moved
to 0.95 with the ruling (was 0.90), tested as "not significantly under". A point bar of 0.95 is not used: at the stamped
worst figures of 0.9586 and 0.9604, 500 legs have a standard error of about 0.009, so one batch in about four (17% and 12%)
would miss by chance with the joint OC exactly right. That is the defect ruled on in A-R3-7-v2a: a control requiring an
outcome its own OC prices as failing by chance. The test still catches a true 0.90 about 99% of the time. Point rates are
reported, with a flag if under 0.95. A control that misses is a STOP and a report, not a re-run.

## 4. The CM-off smoke

As v2 section 4, with the UNCAL cadence now measured on the board. The result reports `cadence_s_median`, and a median
readout period over 0.446 s (300 s / 673 readouts) fails the smoke by its own rule: STOP and report. A control plants 0.501 s
with every other guard clean, so the cadence alone must fail it.

## 5. Limitations

1. **Noise slower than about 4 h is unobservable here.** The 24 h gate covers it.
2. **Every OC is optimistic about noise above 27 s (CM-on) and 600 s (CM-off):** it is in no model. The in-leg re-check sees
   hour-scale noise inside a leg, not noise slower than a leg.
3. **Hour-to-hour delta change is modelled as sampling only.** The spread test's P(pass | stable) and P(fail | step) rest on
   that: hours are drawn from pooled check D windows. Check D's Cochran p of 0.36 over 24 boots is weak evidence of no
   scatter. A real scatter would make the stable-pass figure optimistic, and it now matters more: spread is the only test.
4. **SPREAD ONLY gives up the CI test's sensitivity to changes under 0.03 per unit E[m|T].** A real change smaller than the
   bound passes, by design. The sampling half-width (about 0.004) is far below it, so the bound, not noise, sets the limit.
5. **The joint OC simulates noise, not faults.** Data-quality FAILs (coverage, last readout, bad ops, T anchor) and guards are
   not simulated, so false-FAIL excludes them.
6. **`fast_oc` is an approximation.** It decides only the in-leg re-check inside the joint run; the real leg uses the real
   10,000-simulation OC. The validation, tolerance 0.02, is its evidence.
7. **The OC assumes a 0.401 s cadence on both legs.** UNCAL's is unmeasured until the smoke. Between 0.401 and 0.446 s the smoke
   passes with leg 2's OC slightly optimistic; the smoke reports the figure. Leg analysis uses the measured period.
8. **The smoke's result is bound to the config sha, not to leg 1's nonce.** Leg 1 has one raw record and no retry.
9. **Every leg's in-leg re-check shares one fixed seed,** which correlates Monte Carlo error across the flat-rate legs
   without biasing the rate.
10. **`--data-commits-ok` is an intermediate-only amendment of the stamp validator.** Phase close runs strict.
11. **False-FAIL costs a whole run.** Leg 1 has no retry; about 4% of truly flat legs fail on the worst noise model.
12. **Nothing in the leg path requires a RUNNABLE joint OC file.** Starting a leg after a STOP is prevented by process and
    review, not by code.
13. **`delta_table` still accepts `ci_and_spread`.** An unknown rule takes the stricter CI path; `decide` refuses any config
    not on `spread_only`.
14. **The operator is needed for each power-off:** the USB cable is pulled for at least 60 min before leg 1, and again after
    the smoke, before leg 2.

## 6. Reviewer findings on this harness

rtl-formal-reviewer, on the final tree: no blocking finding. FIXED: the determinism recipe was not specified (nonce, threads);
RUNNABLE did not check the run count or an empty validation; statistical controls could be satisfied on top of a guard FAIL;
a test sat on the float edge of the cadence limit. FIXED BY CHOICE: a 0.95 point bar on 500 legs would stop about 27% of
batches by chance, section 3. RECORDED: limitations 12 and 13; the parent's reported single-rule OC runs under whatever BLAS
threading the parent loaded unless the operator sets it, which the recipe does.

## 7. Amendments after the v3 batch, before any leg or smoke data

Sections 1-6 stand as written. Logged in `config/r3_amendments.json`.

**RC-R3-4.** The reviewer accepted the flat-control Wilson bar. The bar of record stays the 10,000-run joint OC.

**RC-R3-5, raw data at phase close.** A raw file cannot be re-acquired, so it cannot be stamped at the closing HEAD.
(a) Each raw smoke and leg file keeps its acquisition SHA + nonce; its sha256 goes to the append-only
`results/r3/drift_raw_manifest.jsonl`, committed data-only with the raw file and its result. (b) At phase close,
`drift_legs close_verify` re-runs every analysis from the raw files at the closing HEAD and `validate_stamps --close` requires
a strict stamp and every raw re-analysed once, on the recorded bytes, to the recorded verdict. (c) A hash mismatch or a missing
raw FAILs (`validate_stamps --manifest`, `--close`), as do a second nonce or a non-data commit across the acquisition, a
rewritten manifest history, and an uncommitted manifest at close. Close compares verdicts, not every number.

Enforced at the run, because a raw file cannot be redone: a run refuses an unset `ZT_BATCH_NONCE` or one other than the
acquisition's; leg 1 and leg 2 refuse unless the manifest, the raws and the results before them are committed. Rows must follow
smoke, leg 1, leg 2, each after a PASS; at close they must be complete or stopped at a non-PASS; a raw on disk with no row FAILs.
Limits: `--close` re-hashes the raws but trusts the verdicts in the file `close_verify` wrote, so a hand-written file with the
right hashes and verdicts passes; `resume` does not check a crashed raw for edits made before its row exists; `DATA_PATHS` is a
prefix match, so code under `results/` or `vlsi/reports/` would count as data.

**RC-R3-6, run order.** Smoke (5 min, CM-off UNCAL). FAIL: STOP. PASS: USB pull >= 60 min, leg 1 (4.0 h, CM-on QUARANTINED),
USB pull >= 60 min, leg 2 (4.0 h, CM-off UNCAL). This reverses the registered leg 1, smoke, leg 2 of v2 section 2 and limitation
14. Any FAIL or INCONCLUSIVE: STOP, no retry. No commit from the smoke to the end of leg 2 except data-only, which
`validate_stamps --manifest` checks. One `ZT_BATCH_NONCE` for the whole acquisition.

**`verdict_reason` is reported, not decided:** `analyze_records` states why, and `drift_legs spread_query` shows on the
delta-step controls that the spread alone fails them: with the bound lifted, the same records PASS.

**RC-R3-7, resumable batch, before any leg or smoke data.** The flat controls and the joint OC save each finished job to a
gitignored file keyed on HEAD, nonce and job list, and a re-run of that batch resumes after the last saved job. No threshold,
window, rule, seed or noise model changed: the batch must still reproduce `oc_sha256` ca3bbddb and the 78a564c mutation payload.
The leg SHA moves from 1756c20 to the commit that adds this.

**RC-R3-8, fail-closed stamping, before any leg or smoke data.** The 78677f7 batch reproduced 78a564c except one wall-clock
field, which the reviewer accepted. A git call had returned an empty `git_sha` under low memory. Now every git helper
raises on failure and a stamp is 40 hex or nothing is written. A leg's SHA and nonce are resolved once before any raw file
or programming, with no git call during the leg, and HEAD is re-checked at its end (moved or unreadable: FAIL). The
live-guard control runs on a simulated clock, so the mutation payload is deterministic. The void file and its cause are in
`results/r3/void/void_log.jsonl`, and the validator FAILs it. A host pre-flight (free RAM >= 4 GB, no EDA or other repo job,
Docker idle) refuses before the raw file exists and is logged in it. On review, the stamps of cm_check_c, regime_char and
core/result_store also fail closed, and the validator raises on a malformed HEAD or a missing void log. No threshold, window,
rule, seed or noise model changed.

**RC-R3-9 (2026-11-02, reviewer ruling, issued in review as "RC-R3-6").** The payload-equality rule wrongly
covered a wall-clock field: the readout count in smoke_live_guard_disabled_fails (measured 160, 169, 161, 164 in
the committed mutation files, void 154; 168 and 173, quoted from an earlier builder report, are in no result file
and are unsupported). Verdict, planted reason and ok were identical in every run. Superseded by RC-R3-8's
deterministic live-guard stub; equality is now the full payload minus git_sha and batch_nonce only. Appended notes,
with no committed entry edited: RC-R3-1 retired both the 95% half-width <= 0.05 counts/h power rule and "CI wholly
inside +-0.2", with |slope| <= 0.1 counts/h unchanged; RC-R3-6 is cross-referenced to RC-R3-9; RC-R3-7 is classified
as procedure only.

RC-R3-8 also locks each checkpoint key (PID + start time): a second run refuses, and a stale lock is reported, never
broken automatically.

**Split legs (RC-R3-8, user addendum 2026-11-02, before any leg data).** Leg 2 may run in a new session after a host
shutdown. Its power-off then starts at the later of the operator's reported USB pull time and leg 1's last contact
(its end_wall). Both are required, else STOP. It ends when the USB is measured re-enumerating, and the unchanged
60 min / 30 min / after-leg-1 gate applies. After leg 1, its raw and the manifest are committed data-only, and
LEG1_DONE.md records the leg SHA, the data commit, start/end times, the start die temperature and the verdict.
No code is committed between the leg SHA and the end of leg 2.

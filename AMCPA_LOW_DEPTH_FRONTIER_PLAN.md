# AM-CPA low-depth detection frontier — measurement plan

> **Opened 2026-08-01** on user go. Backlog item: `FUTURE_WORK.md` §3.2 item 1 (also §2.1).
> Pulled out of order by the standing permission in §3's own preamble: this experiment is
> pure evaluation, needs no new weights, and can run at any point without disturbing the
> §4 → rest-of-§2 → §3 order. §4 T1–T6 remain untouched and unstarted.
>
> **Scope: ONE backlog item. Measurement only. No training, no new weights, no promotion.**

---

## 0. What this is and is not

`FUTURE_WORK.md` §2.1 records that v6 is blind to AM-CPA below modulation depth 0.18 and
that **neither red-team battery tests that region** — `amplitude_modulated_glitch` runs well
above it. `V6_AUX_GATE_LEDGER.md` §1 lists bars at d0.18 / d0.10 / d0.05 only. So the
project's own headline capability limit is currently an **anecdote at three points**, not a
curve.

This plan converts it into a measured frontier with confidence intervals.

**It is NOT** a fix, a retrain, a promotion, or a bar amendment. It changes no eval
generator, no metric definition, and no gate (invariant 9). It produces one new read-only
script, one JSON report, and figures/numbers for the write-up.

**Every cohort in this plan is SYNTHETIC** (`models/robustness/amcpa_family.gen_amcpa`),
same-generator against a detector trained on a deliberately disjoint parameterisation
(`models.training_v2.data.fam_amcpa`). Same-generator numbers are optimistic and every
reported figure must say so (invariant 11).

---

## 1. The four questions, and why each is worth the run

| # | Question | Why it is not already answered |
|---|---|---|
| Q1 | What is the **per-trace** detection rate as a continuous function of depth from 0.20 down to 0.01? | Measured at 0.18 / 0.10 / 0.05 only. The shape between and below them — cliff vs. slow roll-off — is unknown, and it determines whether a retrain has anything to aim at. |
| Q2 | What is the frontier at the **deployed decision level**, `ZT_WINDOW_ALERT=10:3`? | **Every AM-CPA number in this project is single-trace.** The live system has voted 3-of-10 since 2026-07-26. An attacker runs a campaign, not one trace. §4 Step 0 measured a rate collapsing ~10x under this consensus (0.0776 → 0.0067); the same lever should *raise* detection here. Nobody has measured it. |
| Q3 | What fraction of detections are **routed to UNKNOWN** vs absorbed into an adjacent known class, as a function of depth? | §3.2 item 3 records UNKNOWN routing at 46.67% for novel voltage glitches. For AM-CPA §4 Step 0 measured `unknown_rate == attack_pred` at d0.10 — i.e. 100% routing there. Whether that holds as depth falls is unmeasured, and it is the open-set claim. |
| Q4 | Is low-depth AM-CPA a **useful attack at all**? A leakage-effect-size proxy vs depth. | Nothing in the repo bounds the blind spot by attacker cost. If the attack needs implausibly many traces below some depth, the honest claim becomes "blind where the attack is impractical" rather than "blind" — materially stronger, and it needs no model at all. |

Q2 is the one most likely to change what we believe. Q4 is the one most likely to change how
the limitation is written up.

---

## 2. Design

### 2.1 Cohorts

- **Depth grid:** `0.20, 0.18, 0.16, 0.14, 0.12, 0.10, 0.09, 0.08, 0.07, 0.06, 0.05, 0.04,
  0.03, 0.02, 0.01`. Dense below 0.10 because that is the unmeasured region; 0.18/0.10/0.05
  retained so the curve is anchored to the published gate points.
- **B = 2048 per depth** (ledger P3 rules out small cohorts for tail rates; 2048 gives a
  Clopper–Pearson half-width of ~±0.02 at p≈0.5 and much tighter in the tails).
- **Benign control at B = 8192**, the `depth=0.0` degenerate case, which consumes the same
  RNG draws — this is the FP axis the whole frontier must be read against.
- **Models: v6 (primary) and v5 (contrast).** v5's published low-depth numbers are 0.0 at
  0.10 and 0.05; the contrast curve is what v6's aux gate actually bought, and it is a
  figure the write-up needs.

### 2.2 Metrics, per depth per model

1. `flag_rate` = P(argmax ≠ NO_ATTACK), **with a Clopper–Pearson 95% interval**.
2. `unknown_rate` = P(argmax == UNKNOWN) and the **routing share** = unknown / flagged (Q3).
3. **Window-consensus detection at 10:3** (Q2). Traces within a cohort are i.i.d., which is
   exactly what a sustained same-depth campaign presents to the deployed consensus.
   Estimated over **64 random permutations** of the cohort, reported as mean ± spread, so
   the number is not an artefact of one arbitrary trace ordering.
4. **Confident-miss rate** = P(argmax == NO_ATTACK **and** p1 ≥ 0.5) — the failure mode no
   confidence threshold can filter (`FUTURE_WORK.md` §4.2, which already cites AM-CPA d0.05
   as the population that proves the caveat). Extending it across depth quantifies it.
5. `dominant` predicted class and full breakdown.
6. **Derived: `d50`** — the depth at which detection crosses 0.50, by linear interpolation
   on the measured curve, reported at **both** trace level and 10:3 window level. This is
   the single number that replaces "blind below 0.18".

### 2.3 The benign FP that every detection number is read against

The window consensus raises detection *and* FP. Both are reported at trace and window level
from the same B=8192 benign control. **A window-level detection figure quoted without its
window-level FP is inadmissible** — that is the mistake §4.3's confidence-band bullet
caught, and it applies identically here.

### 2.4 Q4 — the attacker-cost proxy (clearly labelled)

`gen_amcpa` modulates a period-64 carrier (rfft bin 31 at n=2000) with 16 Hamming-weight
symbols of 125 samples each, putting sidebands at ±2000/125 = **±16 bins** (bins 15 and 47).
That structure is observable **without touching the generator** and without knowing the
envelope:

- Measure sideband band-power (bins 15, 47) per trace, per depth cohort.
- Welch t-statistic of that statistic, depth cohort vs. the depth-0 benign control.
- Since |t| grows as √n, extrapolate the **traces-to-effect** n\* at which |t| = 4.5 (the
  TVLA convention already used in this project's Phase V8.4 silicon work).

**This is a leakage-effect-size proxy, NOT a key-recovery success rate.** `gen_amcpa` has no
plaintext or key, so no real CPA can be run against it. The report must state this in those
words. It is a lower bound on attacker cost in the most favourable case (attacker knows the
exact carrier and symbol rate).

---

## 3. Gates — what makes this run acceptable

| G | Gate |
|---|---|
| F-1 | Five frozen artefacts md5-identical **before and after**: v1 `9a2f8f4b…`, v5 `ed267812…`, v5 tflite `faf9e423…`, v6 `9379447d…`, v6 tflite `764bee4e…`. Plus `git status` clean of unintended files. |
| F-2 | **No file under `models/robustness/amcpa_family.py`, any eval generator, any `verify_*.py`, any gate definition, or any bar is modified.** `git diff --stat` must show only the new script + docs. |
| F-3 | **Path validation.** The new script must reproduce a published number on the existing path before any new number is believed: v6 at d0.10 must land within CI of the documented 0.9531/0.965, and v6 at d0.18 at ~1.0. If it does not, stop — the harness is wrong, not the model. |
| F-4 | Every rate carries a Clopper–Pearson 95% interval. No point estimate is reported bare (ledger P3). |
| F-5 | Every cohort labelled **SYNTHETIC** in the report JSON and in every sentence of the write-up (invariant 11). |
| F-6 | No training entry point is invoked. In particular `train_model_v5.py --stage calib|adv` is never run (invariant 10) — this script only reads `.h5` files. |
| F-7 | Nothing promoted. No env var set. No `setx`. Terminal state is "measured, not promoted" (batched-deployment policy). |

## 4. Stuck protocol

- **If the run exceeds ~90 min wall clock:** drop the v5 contrast sweep to the anchor depths
  only (0.18/0.10/0.05/0.0) and keep the full grid for v6. The v6 curve is the deliverable;
  v5 is the figure.
- **If F-3 fails:** stop and report the discrepancy with actual output. Do not tune the
  harness to match. A path that cannot reproduce a published number cannot produce a new one.
- **If the curve is flat at ~0 across the whole sub-0.10 grid:** that is a valid, publishable
  result — "the floor is sharp at d≈X" — not a failed experiment. Report it and let Q4 decide
  whether it matters.
- **If TF import + backgrounding hangs** (documented failure in this repo, see
  `eval_amcpa_gate.py` docstring): run the script by path in the foreground with stderr
  redirected to a **file**, never `2>$null` (ledger §4 trap).

## 5. Deliverables

1. `models/robustness/amcpa_low_depth_frontier.py` — read-only, one new file.
2. `models/robustness/reports/amcpa_low_depth_frontier.json` — full curve + CIs + provenance.
3. Updates to `current_state.md` (terse), `vlsi/ENG_NOTES.md` (detail), and `FUTURE_WORK.md`
   §2.1/§3.2 replacing "blind below 0.18, untested" with the measured frontier.
4. A recommendation on whether the §3.1 stronger-head retrain now has a target worth aiming
   at, and what its bars should be — **as a recommendation, not an amendment.** Bars change
   only on explicit user acceptance, labelled as an amendment (invariant 9).

## 6. What this explicitly does not settle

- Real silicon. All of it is synthetic; the six real captures contain no AM-CPA.
- Whether the frontier can be moved. That is the §3.1 retrain, a separate item.
- Any other novel vector. `stochastic_markov_glitch` at 0.8567 is untouched by this work.

# `stochastic_markov_glitch` — RESULT: the worst number in the project was measured at the wrong rung

> **Executed 2026-08-01** per `MARKOV_CONFIDENT_MISS_PLAN.md` (phase 2A). `FUTURE_WORK.md`
> §3.2 item 2. **READ-ONLY: no training, no new weights, no generator/metric/bar touched,
> nothing promoted.** Five frozen artefacts md5-identical before and after —
> v1 `9a2f8f4b…`, v5 `ed267812…`, v5 tflite `faf9e423…`, v6 `9379447d…`,
> v6 tflite `764bee4e…`. `ZT_TRIAGE_BAND` was **not** set on this host and not set by the
> script. LOCAL ONLY, no push.
>
> Script `models/robustness/markov_confident_miss.py` · family
> `models/robustness/markov_family.py` · report
> `models/robustness/reports/markov_confident_miss.json` · runtime **88 s**.
>
> **ALL COHORTS ARE SYNTHETIC.** The six real Nexys A7-50T captures contain no Markov glitch.
> Same-generator numbers are optimistic relative to silicon.

---

## 1. Headline

The published figure — open-set recall **0.8567**, **7.33%** missed confidently — is an
**argmax** rate measured at **n=300** on a system that has not decided by argmax since
`ZT_WINDOW_ALERT=10:3` was armed on 2026-07-26. Measured across the four decision rungs the
system actually has, at the published severity (B=4096, Clopper–Pearson):

| rung | rule | markov detection | benign FP |
|---|---|---|---|
| R1 | `argmax ≠ NO_ATTACK` — **what 0.8567 measured** | **0.8506** [0.8393, 0.8614] | 0.01343 |
| R2 | R1 **and** `confidence ≥ 0.5` — `inference_engine.py:191`, **deployed per trace** | **0.6562** [0.6415, 0.6708] | 0.01343 |
| R3 | R2 under **10:3 consensus** — **deployed since 2026-07-26** | **0.9959** sliding / 0.9951 tumbling | **0.00061** |
| R4 | R3 + `ZT_TRIAGE_BAND=0.0:0.20` (built, **unset**) | 0.9009 not-allowed per trace | 0.01392 |

**Two corrections, and they point in opposite directions. Both are reported.**

1. **In the system's favour:** at the deployed decision level the detection rate is **0.9959**,
   not 0.8567, and the benign false-positive rate *falls* from 1.34% per trace to **0.061%**
   per window. Only **0.41%** of windows fail to fire.
2. **Against it:** the deployed *per-trace* rate is **0.6562**, materially **worse** than the
   published 0.8567. The gap is bucket 3 below — **19.4%** of the cohort is predicted as an
   attack and then discarded by the confidence threshold. The headline overstates the fielded
   per-trace system by ~20 points.

**And the confident-miss number itself was an under-powered draw:**

> **4.61%** [3.99, 5.30] at B=4096, versus the published **7.33%** (22/300). The published
> value lies **outside** the measured 95% interval. Ledger P3 — "declaring a tail rate from
> 400 traces is under-powered" — has now materialised on the project's headline worst number.

Correct statement of the limit:

> v6 detects `stochastic_markov_glitch` at 0.8506 by argmax, **0.6562 under the deployed
> confidence rule**, and **0.9959 under the deployed 10:3 window consensus**, at benign FP
> 1.34% per trace and **0.061% per window**. Detection falls to 50% at level scale 0.65 per
> trace and **0.22 under consensus**. Confident misses are **4.61%**, not 7.33%. (SYNTHETIC.)

---

## 2. Gates — every one passed before any new number was believed

| gate | what it checks | result |
|---|---|---|
| **M0** | five frozen md5s, clean tree, 609 passed | PASS, before and after |
| **M1** | `gen_markov(scale=1.0)` **bit-identical** to `gen_stochastic_markov_glitch` | **PASS** — `array_equal` true, `max_abs_diff` **0.0** |
| **M2a** | exact reproduction of the published red-team cohort (same seed, n=300) | **PASS** — recall **0.8567**, confident-miss **0.0733**, to the published digit |
| **M2b/M3** | anchor cohort vs `triage_queue_rate_probe.json` at B=2048 | **PASS** — R1 0.8506 CI contains 0.8584; sub-threshold 0.19434 CI contains 0.20312; R2 0.65625 CI contains 0.65527 |
| extra | benign control (`scale=0.0`) is byte-identical to canonical `gen_normal` | **true** |

M2a is the strongest of these: the new harness reproduces the published headline **exactly**,
so every number that follows is a measurement of the same object, not of a new one.

---

## 3. The five-bucket decomposition at the published severity (B=4096)

| bucket | rate | 95% CI | what it is |
|---|---|---|---|
| detected → known class | **0.65210** | [0.63729, 0.66670] | blocked today |
| detected → UNKNOWN | 0.00415 | [0.00242, 0.00664] | open-set route fires |
| **sub-threshold attack** | **0.19434** | [0.18232, 0.20679] | **predicted attack, then discarded by `:191`** |
| missed, unconfident | 0.10327 | [0.09412, 0.11300] | a band reaches these |
| **missed, confident** | **0.04614** | [0.03992, 0.05302] | **the real defect** |

Buckets sum to 1.00000 exactly. Class breakdown: `SPA` 2901 · `NO_ATTACK` 612 · `FAULT` 482 ·
`DPA` 54 · `UNKNOWN` 46 · `TIMING` 1.

**Why the deployed per-trace rate is stuck at ~0.66:** the prediction mass is *spread* across
`SPA`/`FAULT`/`DPA`, so top-1 confidence frequently sits below 0.5 even when the model is
correct that something is wrong. This is a confidence-calibration effect, not blindness.

---

## 4. The severity frontier (SYNTHETIC; `scale` multiplies the Markov level vector)

| scale | R1 argmax | R2 deployed | R3 sliding | R3 tumbling | R4 not-allowed | confident miss | UNKNOWN |
|---|---|---|---|---|---|---|---|
| 1.50 | 0.8408 | 0.6963 | 0.9951 | 1.0000 | 0.8740 | 0.0962 | 0.0019 |
| 1.25 | 0.8560 | 0.6738 | 0.9985 | 1.0000 | 0.8867 | 0.0644 | 0.0049 |
| **1.00** | **0.8506** | **0.6562** | **0.9959** | 0.9951 | 0.9009 | **0.0461** | 0.0112 |
| 0.80 | 0.8223 | 0.6025 | 0.9815 | 0.9853 | 0.8970 | 0.0478 | 0.0361 |
| 0.60 | 0.7334 | 0.4668 | 0.9258 | 0.9314 | 0.8984 | 0.0415 | 0.1255 |
| 0.50 | 0.6870 | 0.4209 | 0.8730 | 0.8971 | 0.8848 | 0.0493 | 0.2427 |
| 0.40 | 0.6279 | 0.4683 | 0.9126 | 0.9216 | 0.8579 | 0.1079 | 0.4028 |
| 0.30 | 0.5478 | 0.4448 | 0.8935 | 0.8922 | 0.7114 | 0.3164 | 0.5088 |
| 0.20 | 0.2544 | 0.2329 | 0.4106 | 0.4167 | 0.3247 | 0.7241 | 0.2500 |
| 0.10 | 0.0474 | 0.0454 | 0.0068 | 0.0098 | 0.0527 | 0.9492 | 0.0459 |

Crossings: **s50** R1 0.284 · R2 0.649 · R3 0.219 — **s90** R3 0.551 · R2 **never reached**.

Three structural findings that are not visible at a single point:

1. **R2 never reaches 0.90 anywhere on the grid**, not even at `scale=1.50` where the attack is
   half again as loud as published (R2 = 0.6963, R1 saturating at ~0.85). **Making the attack
   louder does not fix the deployed per-trace rate.** The binding constraint is the confidence
   threshold and the class spread, not attack strength. Window consensus, not signal strength,
   is what closes this family.
2. **UNKNOWN routing is strongly non-monotone in severity** — 0.0019 at `s=1.5`, 0.0112 at the
   published point, rising to **0.5088 at `s=0.30`**, then collapsing to 0.0459 at `s=0.10`.
   The aux gate covers a *mid-faint* band of this family that it was never trained for, and is
   inert at the published severity.
3. **There is a detection trough at `s≈0.5`, and it is a mechanism handover.** R2 dips
   0.4668 → **0.4209** → 0.4683 as scale falls 0.60 → 0.50 → 0.40, against a monotonically
   falling R1. The 8-class CNN's response is fading while the aux/UNKNOWN gate's is rising
   (UNKNOWN 0.1255 → 0.2427 → 0.4028), and the two do not overlap cleanly. The dip is ~2σ at
   n=2048 — modest, mechanism-attributed, and reported rather than smoothed.

---

## 5. M5 — where the residual confident misses actually live

The v6 aux gate is `sigmoid(50·(logit − τ))`, so the gate value `a` saturates to {0,1} and its
percentiles are uninformative. The measured quantity is the **pre-activation
`z = 50·(logit − τ)`**: sign is the routing decision, magnitude is distance to threshold in
gate units (`z/50` = the raw logit margin). Layer `clock_phase_aux`, read-only functional view.

| population | z p5 | z p50 | z p95 | z max | fraction above threshold |
|---|---|---|---|---|---|
| benign control (n=2048) | −288 | **−172** | −48 | **+62** | 1.8% |
| markov, detected (n=3484) | −1997 | −1581 | −1189 | — | 0.000 |
| **markov, confident misses (n=189)** | **−2334** | **−1789** | **−1134** | **−1068** | **0.000** |

**Every confident miss sits at least 1068 gate units below threshold — while typical benign
traffic sits 172 below and the loudest benign trace is 62 *above*.** In raw logit margin that
is ≈ −21 for the closest markov miss versus ≈ −3.4 for median benign.

**Stated as the plan requires — a hypothesis with its evidence, not a declared root cause:**
the aux gate has no opinion whatsoever about this family at the published severity. Markov
traces are *further* from the aux boundary than benign traffic is, by an order of magnitude.
Detection at `scale=1.0` comes essentially entirely from the frozen v5 8-class CNN head.

**The operational consequence is the valuable part: §3.1's aux-head retrain cannot fix
markov.** The strongest open lead in the project — tail-weighted distillation from the tree
score into a wider graftable head, `V6_ACCURACY_PARITY_RESULT.md` §3 — moves the aux gate's
ROC. Nothing on that axis reaches a population sitting 1000+ gate units inside the negative
region. Merging §3.2-2 into §3.1 would have spent a retrain on the wrong mechanism.

Caveat, recorded so it is not over-read: this attribution holds at `scale ≈ 1.0`. At `s=0.3`
the aux gate carries **51%** of routing on this same family, so the statement is about the
published operating point, not about the family everywhere.

---

## 6. Verdict against the plan's pre-registered decision table

The table in `MARKOV_CONFIDENT_MISS_PLAN.md` §3 was written before any of these numbers
existed. Applying it honestly:

| criterion | measured | met? |
|---|---|---|
| R3 detection ≥ 0.98 | **0.9959** | ✅ |
| benign FP no worse than published | 0.00061 per window vs 1.34% per trace | ✅ |
| bucket-5 ≤ 0.02 **at R3** | window-level residual (non-firing windows) **0.0041** | ✅ |
| bucket-5 ≤ 0.02 **per trace** | **0.0461** | ❌ |

**Branch 1 — §3.2-2 closes as a documentation + threshold finding, with one honest
qualification.** The defect is closed *at the decision level the system actually uses*, and the
published number was both measured at the wrong rung and under-powered. It is **not** closed
per trace: 4.61% of markov traces are still confidently called `NO_ATTACK`, which is a real if
halved number, and any single-trace deployment (no consensus) would carry it in full.

**Phase 2B is NOT opened, and M5 gives a second, independent reason not to open it:** even if
the per-trace residual were judged worth a retrain, the aux head is demonstrably the wrong
lever for it. Recommended next item is **§3.1**, kept aimed at AM-CPA where the aux gate is the
operative mechanism, per `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6.

**No bar was amended. No generator, metric or test was modified. Nothing was promoted.**

---

## 7. Honesty and limits

- **SYNTHETIC.** Every number here is same-generator. `markov_family.gen_markov` is
  bit-identical to the published eval generator at `scale=1.0`, which makes the comparison
  exact but does **not** make it real-silicon evidence. No Markov glitch has ever been captured
  on the Nexys A7-50T.
- **R3/R4 assume i.i.d. traces.** Real campaign traffic is temporally **clustered**, and
  `TRIAGE_DASHBOARD_HANDOFF.md` §6.3 measured the sliding-vs-tumbling ordering to *invert*
  under clustering. **0.9959 is an upper estimate for a clustered attacker.** Here sliding and
  tumbling agree closely (0.9959 / 0.9951), which is reassuring but is not evidence about
  clustered traffic.
- **R4's band is not armed.** `ZT_TRIAGE_BAND` remains unset on this host; R4 was evaluated by
  passing the band to the deployed `decide()` in-process. It is reported for completeness, not
  as a live capability, and its admissibility still depends on the unpinned queue volume.
- **The severity axis is a construct.** `scale` multiplies the level vector of a synthetic
  state machine. It is a defensible ordering of "how loud is the trojan", not a physical unit,
  and `s50 = 0.22` should never be quoted as if it were a millivolt.
- **This closes neither the AM-CPA low-depth floor nor any hardware gap.** The root of trust is
  still software-emulated, the PKI root still self-signed, and all real-silicon evidence still
  comes from one board.

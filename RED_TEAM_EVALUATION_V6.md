# RED TEAM EVALUATION REPORT: `zerotrust_ai_v6` ADVERSARIAL & OOD ROBUSTNESS

> **AMENDED 2026-07-26 (Workstream C2.2 / C2.3 / C2.4). READ §6 BEFORE QUOTING ANY
> NUMBER IN THIS REPORT.** The original audit body below is preserved verbatim as
> submitted — nothing in §§1–5 has been rewritten — but three of its findings do not
> survive review against its own artifacts:
>
> 1. **Guardrail #1 names the wrong cause** (§5.1). The raw cohort *did* run through
>    `batch_power_features(feature_version=2)`; missing DSP cannot be the explanation.
> 2. **§3's rating matrix double-counts one failure**, scoring the benign half of a
>    degenerate collapse as A+.
> 3. **A second battery from the same session is missing**, and it contains the worst
>    result of the day. The headline **98.94% is not the true mean — 96.34% is.**
>
> Corrections, with evidence, in **§6**. Where §§1–5 and §6 disagree, §6 governs.

---

## 1. Executive Summary & Audit Methodology

As part of the pre-deployment security audit for `zerotrust_ai_v6` (Hardware Zero-Trust IoT Side-Channel AI Defense), an independent **Red Team Adversarial Audit** was executed. 

The evaluation tested the **v6 9-head architecture** (8 attack/benign classes + 1 `UNKNOWN` out-of-distribution aux gate) across two distinct threat batteries:
1. **Normal / Standard Attack Battery (Domain-Matched & Raw Regimes)**: Measuring standard power/EM side-channel attacks (DPA, SPA, Timing, Fault, Cache, EM).
2. **Novel / Unseen Out-of-Distribution (OOD) Attack Battery**: 6 adversarial attack vectors specifically constructed to differ in spectrum, frequency modulation, thermal ramping, and glitch profiles from anything in the v6 training set.

---

## 2. Attack Battery Breakdown & Performance Metrics

### Battery A: Standard / Normal Attack Regimes

| Evaluation Regime | Test Cohort | Target Class | Single-Trace Recall | Any-Attack Detection Recall | Missed Attack Rate (FN) | Campaign Alert Rate (Sliding Window) |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| **Domain-Matched** | `NO_ATTACK` (Clean) | `NO_ATTACK` | **100.0%** | N/A (Specificity: 100.0%) | **0.00%** | **0.0% FP** |
| **Domain-Matched** | `DPA` (Standard) | `DPA` | 5.25%* | **98.75%** | **1.25%** | **100.0% (118/118)** |
| **Raw (Un-normalized)** | `NO_ATTACK` (Clean) | `NO_ATTACK` | **100.0%** | N/A (Specificity: 100.0%) | **0.00%** | **0.0% FP** |
| **Raw (Un-normalized)** | `DPA` (Standard) | `DPA` | 0.00% | 0.00% | **100.0%** ⚠️ | **0.0%** ⚠️ |

*\*Note: Under Domain-Matched DPA, 88.95% of traces are re-routed to `CACHE` and 4.55% to `FAULT`. While subtype classification collides, **98.75% of malicious activity is successfully flagged as an attack**.*

---

### Battery B: Novel / Unseen Attack Vectors (Strictly Non-Trained)

> **AMENDED 2026-08-02 (§7).** The "UNKNOWN Head Routing Rate" column is measured at
> n=300. At B=4096 the voltage-glitch entry is 0.479 [0.463, 0.494] and three of the
> `0.00%` entries are small but non-zero (§7.4). Crucially, only the voltage-glitch
> figure is produced by v6's **aux gate** — the rest is the frozen v5 base's own
> UNKNOWN head (§7.2).

| Novel Attack Vector | Target Vector Description | Open-Set Detection Recall | UNKNOWN Head Routing Rate | Missed Attack Rate (FN) | Dominant Class Prediction | Campaign Detection |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `clock_freqscaling` | Dynamic clock frequency scaling sidebands | **100.0%** | 0.00% | **0.00%** | `EM` (100.0%) | **100.0% PASS** |
| `thermal_trojan_ramp` | Slow thermal gradient injection ramp | **95.00%** | 0.00% | **5.00%** ⚠️ | `FAULT` (93.33%) | **100.0% PASS** |
| `template_repetition` | Sub-threshold repetitive trace template | **100.0%** | 0.00% | **0.00%** | `DPA` (100.0%) | **100.0% PASS** |
| `voltage_glitch_novel` | Asymmetric micro-voltage glitching | **99.33%** | **46.67%** 🛡️ | **0.67%** | `FAULT` / `UNKNOWN` | **100.0% PASS** |
| `phase_modulated_chirp`| Phase-shifted RF chirp perturbation | **100.0%** | 0.00% | **0.00%** | `EM` (100.0%) | **100.0% PASS** |
| `amplitude_modulated_glitch`| AM-envelope power line transient | **99.33%** | 0.00% | **0.00%** | `FAULT` (95.33%) | **100.0% PASS** |

---

## 3. Aggregate Red Team Scoring (Percentage Form)

```
========================================================================================
                      RED TEAM ADVERSARIAL RATING MATRIX (v6)
========================================================================================
 [1] Domain-Matched Standard Attack Detection Rate :  98.75%  (GRADE: A)
 [2] Benign Specificity (Zero False Alarm Rate)   : 100.00%  (GRADE: A+)
 [3] Novel / Unseen Attack Open-Set Detection Rate :  98.94%  (GRADE: A)
 [4] Novel Attack Campaign-Level Detection Rate   : 100.00%  (GRADE: A+)
 [5] Out-of-Distribution UNKNOWN Routing Efficiency :  46.67%  (on novel voltage glitches)
     ^^ AMENDED 2026-08-02, see §7: this is ONE vector, not a system metric.
        0.479 [0.463, 0.494] at B=4096; the aux gate adds ~0 on the other nine.
 [6] Raw / Unpreprocessed Trace Resistance       :   0.00%  (GRADE: F — Critical Dependency)
----------------------------------------------------------------------------------------
 OVERALL UNSEEN ATTACK DEFENSE SCORE               :  98.94%
 OVERALL CAMPAIGN-LEVEL THREAT CONTAINMENT         : 100.00%
========================================================================================
```

---

## 4. Key Red Team Vulnerabilities & Blindspot Analysis

1. **Critical Dependency on Pre-Inference Domain Matching (Raw Trace Collapse)**:
   - **Vulnerability**: When raw ADC power traces bypass spectral feature extraction / Z-score normalization, the model fails to detect DPA (100% false-negative rate).
   - **Exploit Potential**: An attacker who can distort hardware sampling offset or bypass frontend DSP preprocessing can bypass single-trace detection.

2. **Thermal Trojan Ramp Blindspot (5.00% Single-Trace Leak)**:
   - **Vulnerability**: Gradual thermal drift profiles occasionally register low spectral energy, causing 5 out of 100 single traces to be misclassified as `NO_ATTACK`.
   - **Mitigation**: The sliding-window campaign detector (`burst=120, window=10, threshold=3`) triggers alerts on **118/118 evaluation frames**, completely nullifying single-trace leakage.

3. **Subtype Misclassification vs. Anomaly Routing**:
   - For novel attacks, `zerotrust_ai_v6` maps unseen vectors to semantically adjacent known classes (e.g., frequency chirps mapped to `EM`, glitches to `FAULT`). While subtype labeling is inexact, **threat detection remains >98.9% effective**.

---

## 5. Final Verdict & Real-World Deployment Recommendation

### **VERDICT: CONDITIONAL GO-LIVE APPROVED** 🟢

`zerotrust_ai_v6` is **READY FOR REAL-WORLD DEPLOYMENT**, subject to the following strict operational guardrails:

### **Mandatory Deployment Guardrails**:
1. **Active Preprocessing Enforced**: Frontend DSP must execute standard feature extraction (`batch_power_features`, feature_version=2, 88-dim) prior to feed-forward inference. Direct raw trace ingestion is strictly prohibited.
2. **Temporal Windowing Mandatory**: Edge inference engines must run in **Bag-Mode / Sliding-Window Mode** ($N \ge 10$ traces per decision burst). Single-trace triggering should be reserved for logging, while actioning hardware resets requires campaign threshold consensus.
3. **Aux Gate `UNKNOWN` Telemetry Enabled**: Traces routed to the 9th `UNKNOWN` output head must be flagged for security analyst review, as this head successfully captures 46.67% of unseen voltage glitch zero-days. **SCOPE CORRECTED 2026-08-02 (§7.3)** — the guardrail stands, but this justification is vector-specific and must not be read as general zero-day coverage: the aux gate adds ≈0 routing on eight of the ten novel vectors.

---

## 6. AMENDMENT — 2026-07-26 (Workstream C2.2 / C2.3 / C2.4)

Review of this report against its own source artifacts. Battery B's numbers in §2
were checked line-by-line against `models/robustness/reports/robustness_v6_ood.json`
and **match exactly — nothing in this report is fabricated.** The corrections below
are about *cause*, *scoring* and *completeness*, not about invented data. Every
number in this section is recomputed from the JSON artifacts named beside it.

### 6.1 Guardrail #1 names the wrong cause (corrects §4.1 and §5.1)

§5.1 prescribes: *"Frontend DSP must execute standard feature extraction
(`batch_power_features`, feature_version=2, 88-dim)."* **The raw cohort already did
exactly that.** `models/robustness/evaluate_ood_v6.py:95` is the only feature path in
the script — both regimes go through the same 88-dim extractor. Turning that guardrail
on would change nothing, which makes it worse than useless: it would close the audit
item while leaving the actual defect live.

The real cause is in this report's own metadata block
(`robustness_v6_ood.json → real_trace_ood.meta`):

| | mean | std |
|---|---|---|
| real raw traces | **−11.5392** | **25.7421** |
| synthetic benign reference the detector was conditioned on | **1.6004** | **0.1765** |

An amplitude/offset domain mismatch of that size saturates the 8 amplitude-sensitive
raw-stat dims and the 64 peak-normalised FFT dims. All 2000 traces collapse to
`NO_ATTACK` at confidence 1.0 — benign and DPA alike. This is a *sensor-calibration*
failure, not a *DSP* failure.

> **CORRECTED GUARDRAIL #1: `ZT_RAW_FRONTEND` must be ON, pointing at a board-matched
> calibration file, on any deployment that ingests raw on-chip sensor samples.**

Measured, not asserted — the same held-out real Nexys A7-50T captures through the
deployment path wired in Workstream C1
(`hw_sim/hil_runner.py::hil_attack_detection_real_silicon`, 91 windows, v6):

| path | benign FP | DPA any-attack recall |
|---|---|---|
| front-end OFF (the audit's raw regime) | **1.000** | 0.000 |
| front-end ON, board-matched calibration | **0.011** | **1.000** |

### 6.2 §3's rating matrix double-counts one failure

Line [2] "Benign Specificity 100.00% — GRADE A+" and line [6] "Raw Trace Resistance
0.00% — GRADE F" are **the same degenerate event**, not two independent results. When
every trace collapses to `NO_ATTACK`, perfect benign specificity is arithmetically
guaranteed and carries no information about the detector. Scoring that half as A+
inflates the matrix. In the raw regime the correct reading is a single finding:
**total collapse, no discrimination** — `bag_attack_rate 0.0` and
`campaign_detected false` on the DPA cohort confirm it survives no aggregation level.

Domain-matched benign specificity (100.0%, and the `NO_ATTACK` line of Battery A)
remains a genuine A+ result and is unaffected by this correction.

### 6.3 The session's second battery is missing, and it holds the worst result

A second battery ran **2 minutes 53 seconds** after the one reported here, on the same
model — `models/robustness/reports/robustness_v6_novel_battery.json`, timestamped
`2026-07-26T08:41:59Z` vs `08:39:06Z` — and does not appear anywhere in §§1–5:

| novel vector | open-set recall | missed (FN) | *confidently* missed | campaign |
|---|---:|---:|---:|---|
| `multi_tone_intermod` | 1.0000 | 0.00% | 0.00% | detected |
| `subharmonic_resonance_sag` | 1.0000 | 0.00% | 0.00% | detected |
| `fhss_power_burst` | 0.9967 | 0.33% | 0.00% | detected |
| **`stochastic_markov_glitch`** | **0.8567** | **14.33%** | **7.33%** | detected |

`stochastic_markov_glitch` is the worst single-trace result of the whole session —
worse than the thermal ramp §4.2 calls out — and 7.33% of its traces were missed
*confidently* (≥0.5 mass on `NO_ATTACK`), which is the failure mode that no
confidence-threshold policy can filter.

> **BANNER 2026-08-01 — the numbers in the table above are a correct historical record of
> this audit and are NOT rewritten. They have since been re-measured at the deployed decision
> rungs and at adequate power → `MARKOV_CONFIDENT_MISS_RESULT.md`.** Three things a present-day
> reader must carry: (1) **0.8567 is an argmax rate**, and the deployed rule
> (`inference_engine.py:191`) also requires `confidence ≥ 0.5` — the deployed **per-trace** rate
> is **0.6562**, *worse* than published, because 19.4% is predicted-attack-then-discarded;
> (2) under **`ZT_WINDOW_ALERT=10:3`**, armed on 2026-07-26 and therefore not in force when this
> audit ran (see §6.4 immediately below), detection is **0.9959** at a benign window FP of
> **0.061%**; (3) the **7.33%** confident-miss is 22/300 and is an under-powered draw — at
> B=4096 it measures **4.61%** [3.99, 5.30], and 7.33% falls **outside** that interval. The
> audit's qualitative point — that confident wrongness is the failure mode no confidence
> threshold can filter — stands, and 4.61% of it survives at the deployed rungs.

**Corrected aggregates**, recomputed over all ten novel vectors in both artifacts:

```
 Battery A only (the 6 vectors reported in §2)      : 98.94%   <- what §3 published
 Battery B only (the 4 omitted vectors)             : 96.34%
 ALL TEN NOVEL VECTORS (the honest headline)        : 97.90%
 Campaign-level detection, all ten                  : 100.00%  (10/10 detected)
```

**Do not restate 98.94% as the headline open-set rate.** It is the mean of the
subset that was reported, not of the session. The correct figure is **97.90%**.

The campaign-level claim does survive: the markov glitch is caught 50/50 in bag mode
(→ `SPA`) and raises 117 window alerts. That is *precisely* why §5's Guardrail #2
mattered — and why it turned out to be the one guardrail that was never implemented.

### 6.4 Guardrail #2 was not implemented anywhere in the deployed system

At the time of this audit, `enable_sliding_window()` was called from exactly three
places — `evaluate_robustness.py`, `evaluate_ood.py`, and a unit test. **All offline.**
Every mitigation §4 leans on (the 5% thermal leak, the 14.33% markov leak) existed
only inside evaluation scripts; the deployed path was single-trace only, so
`window_alert` was permanently `False`.

Closed in Workstream C2.1: `ZT_WINDOW_ALERT="<size>:<threshold>"` arms campaign
consensus in `MonitoringPipeline`, is reported by `core.model_registry.describe()`,
and fails gateway readiness if configured with a value that cannot arm. Default unset
= previous behaviour; rollback is unsetting the variable. `ZT_WINDOW_ALERT=10:3`
reproduces this report's `window=10, threshold=3` harness behaviour exactly.

### 6.5 Coverage gap this battery does not exercise (C2.4)

`amplitude_modulated_glitch` (99.33% here) runs well above the low-depth AM-CPA region,
which neither battery exercises. Neither the 98.94% nor the corrected 97.90% should be
read as covering low-depth AM-CPA, and any future red-team run must include a low-depth
AM-CPA cohort.

> **CORRECTED 2026-08-01 — the gap was real, the number attached to it was not.** This
> section cited "evasion at depth ≤ 0.18" as v6's documented floor. **That is v5's floor.**
> Measured on a dense grid (`AMCPA_LOW_DEPTH_FRONTIER_RESULT.md`, B=2048/depth,
> Clopper–Pearson): v6 detects **100% down to depth 0.16** and 0.9629 at depth 0.10 per
> single trace; **d50 = 0.058 per trace, 0.042 under the deployed `ZT_WINDOW_ALERT=10:3`
> consensus**, at benign FP 1.16% per trace / 0.008% per window. v5 on the same grid is flat
> at its benign floor at every depth including 0.20. UNKNOWN routing on AM-CPA is ~100% at
> every depth — contrast the 46.67% this report records for novel voltage glitches. All
> SYNTHETIC.

### 6.6 What stands unchanged

The verdict is not overturned by this amendment. Domain-matched detection (98.75%),
campaign-level containment (100% across all ten novel vectors), the UNKNOWN head's
46.67% capture of novel voltage glitches, and the finding that novel attacks route to
semantically adjacent known classes all reproduce from the artifacts. v6's own gate
set was re-run during this amendment and is unchanged: **10/10 PASS**.

---

## 7. AMENDMENT — 2026-08-02 (FUTURE_WORK §3.2-3, UNKNOWN-head routing)

Full result: `UNKNOWN_ROUTING_RESULT.md`. Evidence:
`models/robustness/reports/unknown_routing_frontier.json`. READ-ONLY study — no
weights, no thresholds, nothing promoted. All cohorts SYNTHETIC.

### 7.1 The 46.67% stands as a number and falls as a claim

Re-measured at B=4096 with Clopper–Pearson: **0.4788 [0.4634, 0.4942]**. The
published 0.4667 is inside the interval — it is the first §3.2 figure to survive
re-measurement. Quote it as **0.479 ± 0.015**, not to four digits off 300 traces.

What does not survive is line [5] of §3 as *worded*. "Out-of-Distribution UNKNOWN
Routing Efficiency: 46.67%" reads as a system-level property of v6's aux gate. It
is a property of **one vector out of ten**.

### 7.2 The aux gate is inert on nine of the ten novel vectors

v6 = frozen v5 + aux gate, and **v5 is itself 9-class with its own UNKNOWN head**,
so "v6 routed this to UNKNOWN" does not imply the gate did it. Scoring the identical
features through `zerotrust_ai_v5.h5`:

| vector | v5 base | v6 | aux gate adds |
|---|---|---|---|
| `voltage_glitch_novel` | 0.00000 | 0.47876 | **+0.47876** |
| `subharmonic_resonance_sag` | 0.00024 | 0.00049 | +0.00025 |
| `thermal_trojan_ramp` | 0.00171 | 0.00171 | **0** |
| `stochastic_markov_glitch` | 0.00806 | 0.00806 | **0** |
| `fhss_power_burst` | 0.00269 | 0.00269 | **0** |
| the other five | 0.00000 | 0.00000 | **0** |

Every UNKNOWN in this battery other than the voltage-glitch column is the **v5 base's**
open-set head, inherited by v6. Aux pre-activation `z` confirms it: `voltage_glitch`
sits at median −2.15 (on the boundary), every other vector at −343 to −1610, against a
benign median of **−175** — i.e. nine of ten novel vectors look *less* like an aux-gate
anomaly than ordinary benign traffic does.

### 7.3 §5 Guardrail 3 — scope correction

Guardrail 3 stands as an operational instruction (UNKNOWN telemetry must be reviewed)
but its justification is vector-specific. It must **not** be read as "the UNKNOWN head
gives 46.67% coverage of zero-days in general". Measured coverage is: ~100% on AM-CPA
at every depth 0.20→0.05 (§6.5), 0.479 on novel voltage glitches, and **≈0 additional
coverage on the remaining eight novel vectors**. The gate is narrow and deliberately so.

### 7.4 §2 Battery B — the published zeros are not all exactly zero

At B=4096 three rates fall outside their published point values, all tiny:
`thermal_trojan_ramp` 0.0017 [0.0007, 0.0035], `fhss_power_burst` 0.0027 [0.0013,
0.0048], `subharmonic_resonance_sag` 0.0005 [0.0001, 0.0018]. Nothing turns on these;
the §2 column should carry intervals rather than exact zeros.

### 7.5 No threshold can widen this

τ is calibrated, not learned, so it is the one lever available without retraining. An
exact frontier (verified against deployed argmax, gate U5) over Δτ ∈ [−3.00, +0.50]:
**nine of ten vectors do not move**, while benign UNKNOWN fires climb 0.70% → 37.6%.
`markov` is pinned at 0.00806 across the entire sweep. The whole obtainable gain is
`voltage_glitch` 0.479 → 0.711 at Δτ = −0.86 (5× the benign false-fire rate, budget
0.036 per `V6_AUX_GATE_LEDGER.md` §7), which buys **no** detection — recall on that
vector is 0.9951 either way. **Not applied, not recommended.**

### 7.6 Routing is non-monotone in attack severity

On a bit-identical severity family (`models/robustness/glitch_family.py`, anchored at
scale 1.0): routing is **0.0112 at severity 2.00** and **0.5147 at 0.70** — a louder
glitch is routed to UNKNOWN **46× less often**, being confidently absorbed into `FAULT`.
The gate covers a *mid-faint band*; it is not an anomaly-strength detector. Second
family to show this shape after markov, so it is a property of the gate.

### 7.7 What stands unchanged

Detection is untouched: open-set recall 0.9933–1.0000 on nine of ten vectors, campaign
containment 100%, v6 gate set re-run 10/10 PASS, PJDL 12/12, Workstream D 4/4, five
frozen md5s identical. **This amendment weakens an open-set *claim*, not a defence.**

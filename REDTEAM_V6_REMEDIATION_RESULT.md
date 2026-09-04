# Red-team remediation — result

**Date:** 2026-09-04 · **Input:** `RED_TEAM_V6_PRODUCTION_READINESS_AUDIT.md`
**Model artefacts:** UNCHANGED. `zerotrust_ai_v6.tflite` `764BEE4E…B5B2` and
`.h5` `9379447D…89DF` re-verified before and after every battery.
**Suite:** 1007 → **1057 passed, 0 failed** (50 new tests).
**Retrain:** **not performed, and the evidence says it was not warranted** — §5.

---

## 1. What changed

Three new flags, all default OFF, all byte-identical to the shipped behaviour
when unset — the same contract `ZT_WINDOW_ALERT`, `ZT_WARMUP_EXCLUDE` and
`ZT_RAW_FRONTEND` already follow.

| Flag | Closes | New code |
|---|---|---|
| `ZT_DESPECKLE="6:2"` | **Blocker 1** — impulsive capture noise | `core/sidechannel/despeckle.py`, wired into `FeatureExtractor.extract` and `raw_ingest.features_from_raw` |
| `ZT_WINDOW_ALERT_LONG="100:8"` | **NV-5** — sub-rung cadence evasion | `window_alert.py` (parser/status), `inference_engine.enable_long_window`, `monitoring_pipeline._arm_long_window` |
| `ZT_WARMUP_ALERT="3"` | **NV-4** — silent warm-up blind spot | `warmup_exclude.py` (parser/status), dispatch OR-term in `monitoring_pipeline` |

Nothing inside the model was touched: no weights, no features, no model
threshold, no fp16, no retune of the 10:3 rung.

---

## 2. Blocker 1 — impulsive noise — CLOSED

The corpus draws every residual from `rng.normal`, so v6 learned that a Gaussian
residual means benign. `ZT_DESPECKLE` repairs the *capture*, not the model: a
run-length-guarded Hampel filter that removes isolated impulses while preserving
multi-sample transients.

**Run length, not amplitude, is the whole design.** A FAULT attack is also an
impulse — `gen_fault` writes a 4-sample bipolar pair — so a naive outlier clip
would close the blocker and destroy the FAULT class in the same line of code.

| Cohort (n=500, 10:3 consensus) | before | after |
|---|---|---|
| benign + impulses, per-trace | 84.8% | **1.0%** |
| benign + impulses, **consensus** | **99.2%** | **0.0%** |
| FAULT / DPA / SPA / EM recall | 100% | **100%** |
| benign clean, consensus | 0.0% | **0.0%** |
| benign clean, per-trace | 0.4% | 1.6% *(the honest cost)* |
| **real ASCAD benign** | 0.0% | **0.0%** (undisturbed) |
| **real ASCAD + impulses, consensus** | 99.4% | **0.0%** |
| **real ASCAD + DPA leakage recall** | 98.2% | **98.2%** (undisturbed) |

Overhead **0.193 ms/window** against a 1.8 ms inference and a 10 ms target.

**k = 8 was the wrong first guess and the grid caught it.** The response is not
monotone: k=4 and k=6 both take the impulsive consensus FP to 0.0%, while k=8
leaves it at 78.2% and k=10 at 98.6% — a loose threshold simply stops catching
the impulses. k=6 is pinned for the lowest benign clean cost; `max_run=2` is
kept over 3 (which scored marginally better) because 3 is one sample away from
the 4-sample FAULT excursion the guard exists to protect.

---

## 3. NV-5 sub-rung cadence — CLOSED

A campaign throttled to one attack window in ten defeated the 10:3 rung by
waiting. The fix is a **second** deque, not a wider one: 10:3 is evidence-backed
and is not retuned.

| Stream (1000 windows) | 10:3 rung | 100:8 long rung |
|---|---|---|
| 1-of-10 sustained cadence | 0 alerts | **930 alerts** |
| benign control | 0 alerts | **0 alerts** |

The threshold clears the benign floor with margin: that floor is ~1.6% per
window, so a 100-window horizon sees ~1.6 benign detections and 8 is far out on
the Poisson(1.6) tail. Measured benign cost at 100:8 is exactly zero.

`window_alert` keeps its precise pre-existing meaning (the 10:3 verdict);
`long_window_alert` is a separate field and the pipeline ORs the two into the
dispatch decision.

---

## 4. NV-4 warm-up blind spot — CLOSED (and one audit error corrected)

**The audit was wrong on one point and this is the correction.** Recommendation
6 said "export the withheld-window detection count". It was already exported:
`warmup_suppressed_detections` has been in the pipeline stats since P2b, and
each event already logged at WARNING. The real gap was narrower — under
`ZT_ALERT_POLICY=consensus` a swallowed detection could never *page*.

`ZT_WARMUP_ALERT=3` makes the standing blind spot page **once per device**,
through the ordinary alerter path (create → dedup → send → callback). Verified:
8 suppressed detections → `warmup_alert_tripped=True`, `alerts_created=1`.

The underlying structural cost is unchanged and is not fixable by a flag: the
blind fraction is `2 / windows-per-capture`, so an adversary who shortens the
capture cadence still widens it. What changed is that it is now audible.

---

## 5. Why no retrain — the two findings a retrain would NOT have fixed

### 5.1 In-band benign interference is a designed boundary, not a gap

The audit reported ~98.6% consensus false alarms from a benign period-5.3 tone.
A period sweep (n=500 per point, tone amplitude 0.10 = 0.57σ) shows the effect
is sharply **band-selective**, not general:

| tone period (samples) | 3 | **5.3** | **7** | **9** | **12.7** | 20 | 32 | **64** | **128** | 300 | 600 | 1200 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| benign per-trace FP | 1.0% | 98.4% | 97.2% | 84.6% | 69.0% | 2.2% | 0.0% | 95.2% | 67.6% | 0.2% | 0.2% | 0.4% |
| consensus FP | 0% | 99.6% | 99.6% | 99.6% | 99.4% | 0% | 0% | 99.6% | 99.2% | 0% | 0% | 0% |

Those two bands are exactly where the cues live: **periods 5–13** is TIMING
(period 7) and EM (period 12.7); **periods 56–130** is the clock and the AM-CPA
carrier band `AMCPA_CARRIER = (56, 72)`. `data.py::ben_supply` already confines
benign supply tones to periods 430–1800 *on purpose* — its own comment records
that an earlier fast benign band containing period 64 collapsed PJDL recall from
1.00 to 0.20.

So "add fast benign tones and retrain" is a known-dangerous change that trades a
false-alarm rate for a miss rate. **The correct deliverable is an operating
envelope, not a retrain:**

> The rail must carry no sustained benign periodic content in the bands
> **5–13 samples/period** or **56–130 samples/period** (at the 1 MHz / 2000-sample
> contract: ~77–200 kHz and ~7.7–18 kHz). Everything outside those two bands
> measured at ≤2.2% per-trace and 0% consensus.

### 5.2 The "clock drift" finding was mine to correct — it is a resampler artefact

The audit reported ±3000 ppm oscillator drift at 98.6% consensus FP. A ladder
against a *noiseless* carrier isolates the mechanism:

| drift | benign (noisy) per-trace | benign (**noiseless**) per-trace |
|---|---|---|
| 0 ppm | 1.0% | 100% |
| 1 / 10 ppm | 0.8% / 0.6% | 100% |
| 100 ppm | 17.6% | 100% |
| 500 ppm | 57.6% | 100% |
| 3000 ppm | 72.6% | 100% |

The FP tracks the **noise**, not the carrier: a noiseless trace is called an
attack at *every* drift including zero, and a noisy trace is clean at 0–10 ppm.
The mechanism is that naive linear interpolation attenuates the white capture
noise by a position-dependent factor, so the residual's variance becomes
non-stationary along the window. That is the *same* fragility as blocker 1 —
the model keys on the fine structure of the noise floor — and it is a property
of the **capture chain's resampler**, not of the oscillator. Despeckle does not
rescue it (0.598 vs 0.576), correctly, because it is a different mechanism.

**Deliverable:** use a polyphase/sinc resampler in the capture chain, or do not
resample; keep intra-window frequency error under ~10 ppm. Not a retrain.

### 5.3 NV-2 HARMONIC-SHADOW is a sensor limit, not a model limit

This was the one finding that looked like it needed a new feature and therefore
a base retrain. It does not — because no single-window detector can see it.

A deterministic **carrier amplitude stability monitor** (complex demodulation at
the carrier periods, coefficient of variation of the recovered envelope,
threshold at a benign-only q0.999) was built and swept. It has excellent
specificity — 0.00% on all five benign families and on 500 real ASCAD traces —
and it catches DPA (100%), FAULT (100%) and CACHE (99.4%). Against
HARMONIC-SHADOW it is **flat**:

| low-pass length | 64 | 125 | 200 | 300 | 500 |
|---|---|---|---|---|---|
| detection at depth 0.6–4.0 | ≤0.6% | ≤0.4% | ≤0.2% | ≤0.2% | ≤0.2% |

The reason is arithmetic: the period-17 harmonic that NV-2 modulates has
amplitude `0.04 × 0.35 = 0.014`, and the benign residual σ is `0.175` — **the
carrier line sits 12.5× below the per-sample noise floor.** A 2000-sample window
does not contain enough SNR to measure that line's amplitude, let alone its
modulation. A new feature dimension would be computing the same unmeasurable
quantity, so a retrain buys nothing.

It remains a genuine covert-channel finding, because the attacker's receiver is
not the defender's on-chip RO sensor and need not share its SNR. **Its owner is
hardware — sensor SNR or a dedicated harmonic tap — not the model.**

---

## 6. Status of every audit finding

| Finding | Status |
|---|---|
| Blocker 1 — impulsive noise | **FIXED** (`ZT_DESPECKLE`), verified incl. real silicon |
| Blocker 2 — in-band benign EMI | **CHARACTERISED**, designed boundary → operating envelope §5.1 |
| Blocker 2b — clock drift | **RE-DIAGNOSED** as a resampler artefact → §5.2 |
| Blocker 3a — NV-5 sub-rung cadence | **FIXED** (`ZT_WINDOW_ALERT_LONG`) |
| Blocker 3b — NV-4 warm-up blind spot | **FIXED as far as a flag can** (`ZT_WARMUP_ALERT`); structural cost unchanged and stated |
| NV-2 HARMONIC-SHADOW | **NOT FIXABLE in software** — sensor SNR limit, proven §5.3 |
| NV-1 SPUR-MASK (benign DoS) | open — same class as blocker 2; a period-9 spur is inside the 5–13 exclusion band |
| NV-3 CRDL below imbalance 0.02 | open — the aux gate works above 0.05; below it is a genuine residual gap |
| §4 alert delivery not armed | **config**, not code: `ZT_ALERT_WEBHOOK_URL` + `ZT_ALERT_CHANNELS=webhook` are both required, and `ZT_READY_STRICT` makes a dead pager fail readiness |
| Off-generator class labels unreliable | open and inherent — v6 transfers as a *detector*, not a *classifier* |

---

## 7. Revised verdict

The audit said **do not ship as an autonomous detector**. With these fixes armed
that verdict is **upgraded but not reversed**:

> **SHIP-WITH-CAVEATS as a supervised advisory sensor**, on a capture chain that
> meets the §5.1 spectral envelope and the §5.2 resampler requirement, with
> `ZT_DESPECKLE=6:2`, `ZT_WINDOW_ALERT_LONG=100:8`, `ZT_WARMUP_ALERT=3` and both
> alert-delivery variables armed. **Still not autonomous**, because NV-2 is
> unobservable with this sensor and NV-3 has a residual gap below imbalance 0.02.

The two blockers that made it *undeployable* — a benign false-alarm rate near
100% under ordinary industrial noise, and a consensus rung that a patient
adversary walks straight past — are closed and measured.

**Nothing is promoted.** Per the project's batched-deployment rule all three
flags are built, tested and default-OFF; arming them is a separate decision.

---

## 8. Artefacts

`core/sidechannel/despeckle.py` · `tests/unit/test_redteam_remediation.py` (50
tests) · `verify_redteam_v6_fixes.py` + `_result.json` (10 gates, all PASS) ·
`red_team_v6_fix_probe{,2}.py` + results (the Q1–Q6 characterisation) ·
`red_team_v6_casm_probe.py` + results (the §5.3 negative result).
No key, certificate or capture is committed.

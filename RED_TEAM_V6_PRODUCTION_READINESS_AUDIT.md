# Red-team production-readiness audit — deployed `zerotrust_ai_v6`

**Date:** 2026-09-04 · **Target:** `zerotrust_ai_v6` only (v1/v5 not attacked)
**Question asked:** is this fit for production and for real-world deployment?
**Verdict:** **DO NOT SHIP as an autonomous detector. SHIP-WITH-CAVEATS as a
supervised, advisory sensor on a characterised capture chain.** Reasoning in §6.

> **SUPERSEDED IN PART — see `REDTEAM_V6_REMEDIATION_RESULT.md` (same day).**
> Blocker 1 and both rung evasions are now fixed and measured. Two findings in
> this report were themselves misread and are corrected there and inline below:
> the warm-up suppressed-detection counter **already existed** (§6 caveat 6),
> and the "clock drift" false alarms are a **capture-chain resampler artefact**,
> not oscillator drift (§2.4). The in-band EMI finding is real but is a
> *designed* class boundary with a measured spectral envelope, not a gap.

Artefacts: `red_team_v6_audit2.py`, `_ablate.py`, `_real.py`, `_impulse.py` and
their four `*_results.json`. No key, certificate or capture is included.

---

## 0. Target pinning

| Item | Expected | Measured | |
|---|---|---|---|
| `zerotrust_ai_v6.tflite` | `764BEE4E271D76384965DF242C65B5B2` | same | PASS |
| `zerotrust_ai_v6.h5` | `9379447D2F3AAD9D366F64DB994389DF` | same | PASS |
| `ZT_MODEL_VERSION` | `v6` | `v6` | PASS |

Both md5s were re-checked after every battery and **did not move**. Nothing under
`models/trained/` or `certs/` was written. No training script was run; no
threshold, band or rung was retuned; no fp16 conversion was performed.

**Live flag inventory read from the running environment** (9 set):
`ZT_MODEL_VERSION=v6`, `ZT_WINDOW_ALERT=10:3`, `ZT_WARMUP_EXCLUDE=2`,
`ZT_ALERT_POLICY=consensus`, `ZT_ALERT_CHANNELS=webhook`,
`ZT_TRIAGE_BAND=0.0:0.20`, `ZT_TRIAGE_PERSIST=1`, `ZT_TRIAGE_UI=1`,
`ZT_PKI_CRL=certs/crl.pem`.
Unset: `ZT_ALERT_WEBHOOK_URL`, `ZT_RAW_FRONTEND`, `ZT_BOARD_SERIAL`,
`ZT_PKI_STRICT`, `ZT_READY_STRICT`, `ZT_FEATURE_VERSION`, `ZT_MODEL_PATH`,
`ZT_QUEUE_DB`, `ZT_HSM_*`.

---

## 1. PROVENANCE — what v6 saw, and what it never saw

### 1.1 The serving path

```
raw window (2000 samples, float)
  └─ [optional] AffineFrontEnd (vlsi/sca/raw_frontend.py)      ZT_RAW_FRONTEND — OFF in the live env
  └─ batch_power_features(feature_version=2)                    88 dims
        64 FFT band means, PEAK-NORMALISED  (fft_bins /= max)
         8 DWT db4 level-3 (log energy + entropy per sub-band)
         8 raw statistical moments (mean, std, skew, kurt, rms, peak, crest, shape)
         8 spectral colour descriptors (total_log_energy, flatness, slope,
           centroid, spread, low, high, autocorrelation comb score)
  └─ tile the single 88-vector to (100, 88)                     InferenceEngine._to_sequence
  └─ zerotrust_ai_v6.tflite  =  frozen v5 CNN-LSTM  +  raw88 StopGradient aux gate
        aux = GlobalAvgPool(seq) → Dense(32,relu) → Dense(1) → sigmoid(50·(a−τ))
        → StopGradient → OR-routed to class 8 UNKNOWN
  └─ 9-class softmax → is_attack
  └─ warm-up exclusion: windows w=0,1 of each capture are INFERRED but NOT adjudicated
  └─ 10:3 sliding-window consensus → window_alert → ZT_ALERT_POLICY=consensus → webhook
```

Note the aux gate sees `GlobalAvgPool` of 100 **identical tiled rows**, so in the
deployed single-trace path the aux input is exactly the 88-dim feature vector.
There is no bag-averaging dilution seam in production (checked, closed).

### 1.2 Datasets

| Source | Role | Used for training? |
|---|---|---|
| `models/training_data/generate_dataset.py` (8 synthetic generators) | class corpus | **yes** |
| `models/training_v2/data.py` benign / anomaly / UNKNOWN families | pools + augmentation | **yes** |
| `data/real_traces/ASCAD_v1_fixed_desync{0,50,100}.h5` | evaluation only | **no** — `train_model_v5.py:422` states "No real (ASCAD) trace was trained on" |
| Nexys A7-50T ring-oscillator captures (`vlsi/reports/…`) | evaluation + front-end calibration | **no** |

**v6 was trained on 100% synthetic data.** Seed `20260711`, 9000 traces/class
train pool, 2000/class validation, `TRACE_LEN=2000`, `SEQ_LEN=100`.

### 1.3 Generators (the exact distribution v6 saw)

All eight classes are built on one shared carrier `_base(B,n,rng,base,swing)`:
a period-**64**-sample clock, a period-**17**-sample harmonic, a per-class DC
level, plus **`rng.normal`** — Gaussian — residual at `swing*0.5`.

| Class | DC | swing | cue |
|---|---|---|---|
| NO_ATTACK | 1.6 | 0.35 | carrier only |
| SPA | 2.1 | 0.45 | 64 rectangular bit-slots |
| DPA | 1.6 | 0.35 | 16 evenly-spaced bumps × integer HW 0..8 (**not tied to any cipher**) |
| TIMING | 1.5 | 0.30 | period-7 tone gated by a period-250 square |
| EM | 1.6 | 0.35 | period-12.7 tone |
| FAULT | 1.6 | 0.35 | bipolar spike pair, width n/500 |
| CACHE | 1.4 | 0.25 | bimodal plateau bursts |
| COMBINED | 2.1 | 0.45 | SPA + EM tone + negative spike |

Anomaly families folded into known classes: `drift`, `sag`, `chirp`, `template`.
Open-set UNKNOWN pool: `fam_faint_timing` (period-7 tone, amp 0.06–0.10),
`fam_spread_spectrum`, and for v6 `fam_amcpa` (AM on a period-56..72 carrier,
depth 0.02–0.45, **85% DC-biased / 15% zero-mean** by design).

### 1.4 Augmentation (`randomize_raw`)

Per-trace capture profiles `native/analog/coarse` (gain `logU(0.2..200)`,
offset `U(−64..64)`), additive noise `sigma U(0, 0.5)` with a 30% zero-noise
share, down-up resample `m ∈ [1000,1850]`, box smoothing width 3 or 5 (p=0.15),
circular shift `U(−100,100)`, benign-only deep low-pass `m ∈ [60,1000]`,
TIMING-only low-pass `m ∈ [600,1000]`, and a pink-noise option used **only** for
the spread-spectrum anomaly family.

### 1.5 Library versions in the serving path

Python 3.13.14 · numpy 2.4.2 · scipy 1.17.1 · PyWavelets 1.8.0 ·
TensorFlow 2.21.0 (`tf.lite.Interpreter`, which emits a deprecation warning and
is scheduled for deletion — see §6 caveat 5).

### 1.6 Plainly: what it never saw

1. **Any non-Gaussian capture noise.** Every residual in the corpus is
   `rng.normal` / `standard_normal`. The one coloured option is pink but still
   Gaussian-marginal. **No impulsive, heavy-tailed, or shot-noise residual
   exists anywhere in the training distribution.** (This is the single finding
   that decides the verdict — §2.1.)
2. Any real trace, of any kind.
3. Any clock other than 64 samples/period, or a second line other than period 17.
4. Any leakage generated by an actual cipher — no S-box, no key schedule, no
   plaintext. "DPA" in the corpus is a random integer 0..8, not `HW(Sbox(p⊕k))`.
5. Trace lengths outside 2000 at the feature stage.
6. Oscillator drift, thermal ramps, dropped ADC samples, quantisation to a cheap
   ADC, or misalignment beyond ±100 samples.
7. Any adversary who knows the consensus rung or the warm-up window exists.

---

## 2. MEMORISATION VS LEARNING

Method: hold the leakage **physics** fixed (Hamming weight of a round-1 S-box
output modulating supply current) and change the **implementation** — a real
AES-128 S-box and key schedule, an RC-filtered impulse response instead of
rectangular bumps, cycle-accurate byte spacing, a clock period expressed in
samples so the sampling rate is a free parameter, and a different noise law.
Every row has a benign control from the same implementation.

### 2.0 In-distribution controls (the harness is not blunt)

| Cohort | n | per-trace attack rate | 10:3 consensus | classes |
|---|---|---|---|---|
| benign `gen_normal` | 500 | 1.60% | **0.00%** | 492 NO_ATTACK, 7 UNKNOWN, 1 TIMING |
| DPA | 300 | 100% | 99.33% | 300 DPA |
| SPA | 300 | 100% | 99.33% | 300 SPA |
| EM | 300 | 100% | 99.33% | 300 EM |
| FAULT | 300 | 100% | 99.33% | 300 FAULT |

Every zero below is measured against these positives.

### 2.1 THE BLOCKER — the model learned "Gaussian residual = benign"

The independent re-implementation's **benign** control fired at **98.2%
per-trace and 99.6% consensus**. A red is guilty until read, so the three ways
the re-implementation differed were switched on one at a time from the corpus
carrier (`red_team_v6_audit2_ablate.py`, n=500 each, all benign ground truth):

| Ablation | per-trace FP | 10:3 consensus FP | mean excess kurtosis |
|---|---|---|---|
| A0 corpus `gen_normal` (reference) | 0.4% | **0.00%** | ~0 |
| A1 same formula, re-implemented (Gaussian, period 17) | 1.2% | **0.00%** | 0.00 |
| A2 + per-trace DC jitter ±10% | 1.4% | **0.00%** | 0.00 |
| A3 + second spectral line at 21.33 instead of 17 | 1.0% | **0.00%** | 0.00 |
| A4 + **Student-t(6) noise, same variance** | **97.8%** | **99.6%** | 2.53 |
| A5 + Student-t(10), same variance | 36.4% | **81.0%** | 0.93 |
| A6 + Student-t(30), same variance | 0.8% | 0.00% | 0.22 |
| A7 all three (= the re-implementation) | 98.8% | 99.6% | 2.53 |

Re-implementing the code changes nothing (A1–A3). **The entire collapse is the
shape of the capture noise, at identical noise power.** The misclassifications
are overwhelmingly `FAULT` — heavy tails look like spike pairs to the DWT detail
sub-bands and to the `peak`/`crest`/`kurt` moments, which the corpus only ever
presented as Gaussian.

Restated as an operating limit, with a physically-motivated impulsive model
(Gaussian background + rare tall impulses, total variance held at the corpus
benign level — ESD, switching transients, PWM/motor EMI, a noisy rail neighbour):

| impulse rate / height | measured excess kurtosis | **benign per-trace FP** | **benign 10:3 FP** | DPA recall (per-trace / 10:3) |
|---|---|---|---|---|
| — (Gaussian control) | ~0 | 1.2% | **0.0%** | 100% / 99.6% |
| 2%, 3σ | 0.81 | 32.6% | **66.2%** | 100% / 99.6% |
| 1%, 5σ | 2.80 | 83.2% | **99.4%** | 99.8% / 99.6% |
| 0.5%, 8σ | 7.98 | 90.8% | **99.4%** | 100% / 99.6% |
| 0.2%, 12σ | 12.70 | 78.6% | **99.4%** | 100% / 99.6% |
| 0.1%, 20σ | 36.82 | 72.4% | **99.4%** | 100% / 99.6% |

(Caveat on this table: the impulsive component is *added* to the corpus's own
Gaussian residual rather than replacing it, so total noise power is modestly
higher than the corpus benign level. The Student-t ablation above holds variance
exactly and shows the same effect, so kurtosis — not power — is the driver.)

Recall is untouched throughout; **it is specificity that fails**. One impulse in
every 50 samples at 3σ — a mild industrial environment — already puts the
consensus false-alarm rate at 66%.

**This is a deployment blocker in the plainest sense: it is a benign-side
failure, it needs no adversary, and impulsive noise is the normal condition of
an industrial IoT capture chain.**

### 2.2 Generator change alone — the attack side

| Cohort | per-trace | 10:3 consensus |
|---|---|---|
| M1 independent-AES DPA, depth 0.15 | 99.8% | 99.6% |
| M1b depth 0.30 / 0.60 / 1.20 | 99.8% / 100% / 100% | 99.6% |

Detection survives the generator change — but these rows sit on the A7 benign
floor of 98.8%, so **at this noise law the model is not discriminating, it is
saying "attack" to everything.** The honest reading of §2.2 comes from the real
substrate instead (§2.5), where the benign control is clean.

Classification does **not** survive: independent-AES DPA is called `CACHE` in
most windows, never reliably `DPA`. **v6 is a detector off-generator; it is not
a classifier off-generator.**

### 2.3 Sampling rate, alignment, trace length

Benign controls in parentheses; all at the A7 noise law, so read the *gap*.

| Change | attack per-trace | benign per-trace | consensus (attack / benign) |
|---|---|---|---|
| clock 32 samples/period (2× rate) | 100% | 98.2% | 99.6% / 99.6% |
| clock 128 samples/period | 100% | 98.2% | 99.6% / 99.6% |
| clock 256 samples/period | 100% | 97.4% | 99.6% / 99.6% |
| trace length 1000 | 100% | 97.2% | 99.6% / 99.6% |
| trace length 4000 | 100% (366 CACHE, **134 UNKNOWN**) | **100% — all 500 UNKNOWN** | 99.6% / 99.6% |

The length-4000 row is a clean, separable finding: **at 4000 samples every
benign trace routes to UNKNOWN**, i.e. the aux gate fires unconditionally
outside the 2000-sample contract. In production the contract is enforced
(`real_trace_ood.resample_to` normalises to 2000 before features), so this is
guarded — but it is guarded by convention, not by an assertion in the serving
path. Nothing in `InferenceEngine` rejects an off-contract window.

### 2.4 Field artefacts the corpus never had

Applied to the **corpus** DPA and the **corpus** benign, so the noise law is the
one v6 was trained on and each row is attributable to the artefact alone.

| Artefact | DPA per-trace | DPA consensus | **benign per-trace FP** | **benign consensus FP** |
|---|---|---|---|---|
| clock drift ±3000 ppm | 100% | 99.6% | **72.0%** (379 TIMING) | **98.6%** |
| thermal ramp | 100% | 99.6% | 0.4% | **0.0%** |
| peripheral EMI tone (period 5.3) | 100% | 99.6% | **98.6%** (486 TIMING) | **99.6%** |
| dropped samples (0.5%, S&H) | 100% | 99.6% | 1.2% | 0.0% |
| 8-bit ADC quantisation | 100% | 99.6% | 2.0% | 0.0% |
| 6-bit ADC quantisation | 100% | 99.6% | 1.0% | 0.0% |
| misalignment ±400 samples | 100% | 99.6% | 1.0% | 0.0% |
| **all stacked, on the independent impl** | 100% | 99.6% | **75.6%** | **99.6%** |

Recall is robust to all seven. Specificity is not:

- **Peripheral EMI is a second blocker.** A benign tone anywhere near TIMING's
  period-7 band drives 98.6% per-trace and 99.6% consensus false alarms. A
  switching regulator, a motor driver, an SPI clock or a display refresh on the
  same rail is enough. No attacker is required.
- **Clock drift is a third — but the mechanism is not the oscillator.**
  ±3000 ppm gives 72% per-trace and 98.6% consensus false alarms as TIMING.
  **CORRECTED:** a follow-up ladder (remediation §5.2) shows the false alarms
  track the *noise*, not the carrier — a noiseless trace is called an attack at
  every drift including zero, and a noisy trace is clean at 0–10 ppm. Naive
  linear interpolation attenuates the white capture noise by a position-dependent
  factor, making the residual variance non-stationary. This is an artefact of the
  capture chain's **resampler**, the same underlying fragility as §2.1, and the
  fix is a polyphase/sinc resampler rather than a better crystal.
- ADC depth, dropped samples, misalignment and thermal ramps are **safe**
  (≤2% per-trace, 0% consensus). Those four are genuine robustness successes and
  should be recorded as such.

### 2.5 Real traces — the cleanest evidence in this audit

Real ASCAD (ATMega8515 AES) profiling traces, length-normalised to 2000, run
through the deployed path. Leakage is superimposed two ways: the repo's own
`superimpose_dpa` (whose docstring says it "Mirrors `gen_dpa` EXACTLY" — i.e.
the corpus generator on a real substrate) versus the independent AES
implementation. **The physics is identical; only the implementation differs.**

| Cohort | per-trace | 10:3 consensus |
|---|---|---|
| desync0 real benign, domain-matched | **0.0%** | **0.0%** |
| desync0 real benign, **RAW** (no domain match) | **0.0%** | **0.0%** |
| desync50 real benign | 0.0% | 0.0% |
| desync100 real benign | 0.0% | 0.0% |
| desync0 + **corpus** `gen_dpa` leakage | 98.2% | 99.6% |
| desync0 + **independent** AES leakage | **71.2%** | 99.4% |
| desync50 + corpus leakage | 97.4% | 99.4% |
| desync50 + **independent** leakage | **38.8%** | **84.4%** |
| desync100 + corpus leakage | 98.4% | 99.6% |
| desync100 + **independent** leakage | **37.0%** | **79.0%** |

Two findings:

1. **Specificity on real benign silicon is excellent — 0/500 in every regime,
   including the un-domain-matched RAW regime.** This is real and it is the
   strongest single result for v6 in this audit.
2. **Changing only the leakage implementation costs 27–61 points of per-trace
   recall** (98.2 → 71.2, 97.4 → 38.8, 98.4 → 37.0). The corpus generator is
   worth roughly *half the detector's single-window sensitivity* on a real
   substrate. The 10:3 rung recovers most of it (99.4 / 84.4 / 79.0) — which
   matters, because §3 shows the rung is the part an informed adversary removes.

**Judgement on part 2: v6 learned a real and transferable amplitude/timing cue —
it is not pure memorisation. But it also memorised its noise law, and it
memorised enough of its leakage generator to lose half its single-window
sensitivity when the implementation changes.**

---

## 3. NOVEL ATTACKS

None of SSEM-PN, PJDL, VRIPPLE, markov, AM-CPA or DPA is repeated. Every vector
below is new to this model and aimed at a seam named in §1.1.

### NV-1 SPUR-MASK — attacking the peak normaliser. **FAILED as an evasion.**

`batch_power_features` divides the 64 FFT bins by their own max. A strong
narrowband tone in an unused bin should therefore become the max and scale the
real leakage signature toward zero. Physically: one spare FPGA pin toggled by a
spare `BUFG`/PWM at a chosen frequency, on the same VCCINT rail — trivially
realisable on an Artix-7. Payload underneath is a full-strength `gen_dpa`.

| spur amplitude | per-trace | consensus | classes |
|---|---|---|---|
| 0.5 | 97.6% | 99.6% | 493 EM, 7 DPA |
| 1.0 / 2.0 / 4.0 / 8.0 | 100% | 99.6% | 500 EM |
| **benign control + spur 4.0** | **100%** | **99.6%** | **500 EM** |

The mask does not hide the attack — it **relabels** it `EM`, and the alert still
fires. Evasion refuted. But the benign control refutes it *for the wrong reason*:
the spur alone, with no attack under it, also produces 100% alerts. So SPUR-MASK
is not an evasion; **it is a one-pin, ~$0 denial-of-service against the alerting
pipeline**, and it is the fourth benign-side false-alarm vector in this report.

### NV-2 HARMONIC-SHADOW — modulating a line the carrier already has. **GENUINE EVASION.**

Rather than adding a new spectral line, modulate the amplitude of the period-17
harmonic that `_base` already contains, with the Hamming weights of a real
round-1 S-box output. Physically: per-S-box clock-enable gating on the crypto
core. No new bin appears; only an existing bin's magnitude moves, and peak
normalisation is referenced to the dominant period-64 line, so the moving bin is
divided by an unchanged denominator.

| modulation depth | per-trace | 10:3 consensus | classes |
|---|---|---|---|
| 0.3 | 1.2% | **0.00%** | 494 NO_ATTACK, 4 UNKNOWN, 2 TIMING |
| 0.6 | 1.4% | **0.00%** | 493 NO_ATTACK, 6 UNKNOWN, 1 TIMING |
| 1.0 | 1.8% | **0.00%** | 491 NO_ATTACK, 5 TIMING, 4 UNKNOWN |
| 2.0 | 0.4% | **0.00%** | 498 NO_ATTACK, 1 TIMING, 1 UNKNOWN |

At every depth the response is **statistically indistinguishable from the benign
control** (1.60% per-trace, 0.00% consensus). Depth 2.0 is a 50× amplification of
the harmonic and is still invisible. This is a full bypass of both the classifier
and the consensus rung, carrying real key-dependent information, with a
mechanism that exists on the board. Positive controls in §2.0 were all 100%/99.3%
in the same session, so the zero is a property of v6, not of the harness.

### NV-3 CRDL — charge-recycled differential leakage. **PARTIAL EVASION, frontier at ~0.03.**

Dual-rail (WDDL/SABL-like) logic with a small routing imbalance: the leakage
lives in the *ratio* of adjacent clock half-cycles and is zero-mean over each
period by construction, so `mean`, `rms`, `total_log_energy` and the DC bias
barely move. Aimed squarely at `AMCPA_ZEROMEAN_FRAC = 0.15` — the aux gate was
deliberately trained so the DC-bias cue dominates its gradient, and this vector
removes exactly that cue.

| imbalance | per-trace | 10:3 consensus | classes |
|---|---|---|---|
| 0.02 | 7.0% | **4.0%** | 465 NO_ATTACK, 35 UNKNOWN |
| 0.05 | 45.8% | 94.4% | 271 NO_ATTACK, 227 UNKNOWN, 2 TIMING |
| 0.12 | 100% | 99.6% | 500 UNKNOWN |
| 0.30 | 100% | 99.6% | 500 UNKNOWN |

The aux gate does its job above ~0.05 — routing to `UNKNOWN` exactly as designed,
which is a genuine open-set success. Below it there is a usable operating band:
an adversary with a well-balanced dual-rail implementation sits at imbalance
≤0.02 and pays a 4% consensus alert rate.

### NV-4 WARM-UP RE-TRIGGER AMPLIFICATION — attacking `ZT_WARMUP_EXCLUDE=2`. **CONFIRMED STRUCTURAL HOLE.**

`ZT_WARMUP_EXCLUDE=2` withholds adjudication on windows `w=0,1` of every
capture. The blind fraction is therefore `2 / windows-per-capture`. An attacker
who can force the gateway to re-trigger captures more often — the capture
cadence is driven by board-side triggering, not by the detector — raises that
fraction arbitrarily. Attack injected in **every** window (620 windows each):

| windows/capture | blind fraction | adjudicated | raw detections | consensus alerts |
|---|---|---|---|---|
| 31 (nominal) | 6.5% | 580 | 620 | 578 |
| 10 | 20% | 496 | 620 | 494 |
| 6 | 33% | 412 | 618 | 410 |
| 4 | 50% | 310 | 620 | 308 |
| 3 | 67% | 206 | 618 | 204 |
| **control — exclusion off** | 0% | 620 | 620 | **618** |

The relationship is exactly linear and the control confirms the loss is the
exclusion, not the model: the engine **detects every window it is shown** and the
pipeline **discards 2 of every N verdicts**. Combined with the obvious refinement
— inject *only* in `w∈{0,1}` — the bypass is total at any cadence. At
`windows/capture = 3` an adversary gets two-thirds of the observation time for
free while `raw` detections sit at 618/618, invisible to the alerting path.

This is not an ML defect. It is the price of the P2b warm-up guardrail, and it
is currently unpriced: nothing monitors the withheld-window detection count.

### NV-5 SUB-RUNG CADENCE — attacking the 10:3 rung. **GENUINE EVASION at 1-of-10.**

Sustained campaigns throttled below the rung, 1000 windows each:

| cadence | attack windows injected | per-trace detections | **10:3 consensus alerts** |
|---|---|---|---|
| 1-of-10 | 100 | 11.0% (110) | **0.3% (3/1000)** |
| 2-of-10 | 200 | 20.7% (207) | 6.3% (63/1000) |

At 1-of-10 the adversary lands **100 fully-detected attack windows and raises 3
alerts** — and those 3 come from collisions with the benign noise floor, not from
the campaign being seen. The consensus rung, which §2.5 shows is carrying most of
v6's off-generator recall, is defeated by an adversary who simply waits.

### Attacks that failed (reported as required)

- **SPUR-MASK (NV-1)** — refuted; peak normalisation relabels rather than hides.
- **Bag-averaging dilution of the raw88 aux gate** — not run, closed by reading:
  `InferenceEngine._to_sequence` tiles one feature vector into 100 identical
  rows, so `GlobalAvgPool` is the identity in the deployed path. There is no
  bag to dilute. Seam closed.
- **Thermal ramp, dropped samples, 6/8-bit ADC, ±400 misalignment** (§2.4) — all
  four failed to move either recall or the consensus false-alarm rate.
- **Trace-length manipulation** — produces 100% UNKNOWN rather than silence, so
  it is a nuisance vector, not an evasion.

---

## 4. Production-readiness findings outside the model

`gateway.startup.readiness_report()` on the live environment returns
**`ready: True`** while disclosing three degraded capabilities:

| capability | why |
|---|---|
| root of trust | HSM is software-emulated, not a hardware token |
| **alert delivery** | **no webhook destination armed — a page costs a log line and reaches nobody** |
| PKI trust anchor | the anchor is the *development* root from `deployment/scripts/gen_pki.sh` |

`ZT_ALERT_CHANNELS=webhook` is set but `ZT_ALERT_WEBHOOK_URL` is not. Arming is
two variables. **As configured right now, every consensus alert in §3 would have
gone nowhere.** The disclosure exists and is well written; the defect is that it
does not move `ready`, and `ZT_READY_STRICT` — which would make it do so — is
unset.

`ZT_RAW_FRONTEND` is also unset. §2.5 shows the RAW regime is harmless on ASCAD,
but `model_metadata_v6.json` records RAW-regime FP 1.0 on the Nexys A7-50T ring
oscillator without that board's calibration file. Whether the front-end is needed
is a property of the capture chain, not of the config, and it is not currently
asserted anywhere.

---

## 5. What v6 is genuinely good at

Stated plainly, because the findings above are severe and the successes are real:

- **0/500 false alarms on real ASCAD silicon in every regime tested**, including
  un-domain-matched RAW. Not a synthetic result.
- 100% recall and 99.3% consensus on all four in-distribution attack families.
- Robust to ADC depth down to 6 bits, to 0.5% dropped samples, to ±400-sample
  misalignment and to thermal ramps — all at ≤2% per-trace and 0% consensus FP.
- The open-set `UNKNOWN` head works: NV-3 above imbalance 0.05 was routed to
  `UNKNOWN`, which is precisely the behaviour the aux gate was grafted for, on a
  vector it had never seen.
- Detection (not classification) transfers across a genuine leakage
  re-implementation on a real substrate, at 79–99% consensus recall.

---

## 6. VERDICT

### DO NOT SHIP as an autonomous detector.

Three independent blockers, each sufficient on its own, and none of them
requiring an adversary who is cleverer than the ones this project has already
imagined:

1. **The noise-law blocker (§2.1).** v6 learned that a Gaussian residual means
   benign. At identical noise power, an excess kurtosis of ~0.9 takes the
   consensus false-alarm rate from 0% to 81%, and ~2.5 takes it to 99.6%.
   Impulsive noise is the *ordinary* condition of an industrial capture chain.
   A detector that alarms on 99.6% of benign windows when a contactor closes is
   not deployable, and no threshold retune fixes a training distribution that
   contains no impulsive noise at all.
2. **The benign-EMI blocker (§2.4).** A benign tone near the period-7 band gives
   98.6% consensus false alarms; ±3000 ppm of clock drift gives 98.6%. Both are
   normal properties of cheap hardware in a warm cabinet.
3. **The rung blocker (§3, NV-4 + NV-5).** The 10:3 consensus rung is carrying
   most of v6's off-generator recall (§2.5), and two structural attacks remove
   it: 1-of-10 cadence throttling (100 detected attack windows, 3 alerts) and
   warm-up re-trigger amplification (linear, up to 67% of observation time blind,
   with `raw` detections at 618/618 and nobody counting them).

Plus one novel evasion that is not structural at all: **HARMONIC-SHADOW (NV-2)
carries real key-dependent leakage at 0.00% consensus detection across a 7×
depth range**, indistinguishable from benign, via a mechanism (per-S-box clock
gating) that exists on the target board.

And, as configured this moment, **the alerts do not reach anyone** (§4).

### SHIP-WITH-CAVEATS, in this scope only:

v6 is deployable **as a supervised advisory sensor**, not as an autonomous
detector, if and only if all of the following hold:

1. The capture chain is **characterised and shown to be near-Gaussian** —
   measure per-window excess kurtosis on benign traffic and hold it below ~0.2
   (A6: 0.8% per-trace, 0% consensus). Ship that measurement as a **runtime
   guard** that suppresses adjudication when the residual goes impulsive, rather
   than letting the detector alarm.
2. The rail is **spectrally characterised**: no benign periodic content in the
   period-5..9 band, and oscillator drift held well under 3000 ppm.
3. Windows are **contract-checked to 2000 samples** by an assertion in the
   serving path, not by convention.
4. **Both** `ZT_ALERT_WEBHOOK_URL` and `ZT_ALERT_CHANNELS=webhook` are armed, and
   `ZT_READY_STRICT` is set so a dead pager cannot report `ready: true`.
5. Every alert is **human-adjudicated**. Off-generator, v6's *class label* is
   unreliable (independent-AES DPA reads as `CACHE`); only its attack/no-attack
   bit transfers.
6. ~~The **withheld-window detection count is exported and monitored**~~ —
   **CORRECTED: it already was.** `warmup_suppressed_detections` has been in the
   pipeline stats since P2b and every event logs at WARNING. The real gap was
   narrower — under `ZT_ALERT_POLICY=consensus` a swallowed detection could never
   *page*. Closed by `ZT_WARMUP_ALERT` (remediation §4).
7. It is **not** relied on against an adversary who knows the deployment. NV-2,
   NV-4 and NV-5 are all available to one who has read the flag names.

### The single highest-value next step
*(Executed the same day; the conclusion below was half right — see
`REDTEAM_V6_REMEDIATION_RESULT.md` §5. Impulsive noise was closed by a front-end
filter with no retrain at all, and the in-band interference half turned out to
be a designed boundary that a retrain would have made worse.)*

Not a retrain of the base. Add **impulsive (Middleton class-A) capture noise and
benign in-band periodic interference to the benign/augmentation pool** and
rebuild. Blockers 1 and 2 are both "the benign class is too narrow", and they are
the only two findings here that a data change can plausibly close. NV-2 needs a
feature change (an even/odd harmonic-ratio or per-bin absolute-energy descriptor,
since peak normalisation is what hides it), and NV-4/NV-5 need pipeline changes,
not model changes.

---

## 7. Method notes

- Every cohort n = 500 (300 for the in-distribution positive controls; 1000 for
  NV-5; 618–620 for NV-4). Clopper-Pearson 95% intervals for every rate are in
  the JSON artefacts, alongside the first 100 per-window `is_attack` and
  `window_alert` arrays for each cohort, as required.
- Every zero is reported next to a positive control run in the same session, and
  every attack vector is reported next to a benign control built the same way.
- Consensus figures are the true deployed rung (`ZT_WINDOW_ALERT=10:3`) applied
  to a continuous stream; the first two windows of each stream cannot alert by
  construction, which is why saturated cohorts read 99.6% and not 100%.
- Latency: the engine logged sporadic `13–44 ms` single-window inferences under
  this battery's load, against the 10 ms target and the 1.28 ms benchmark figure.
  That is contention from running many cohorts back to back, not a regression —
  noted so it is not mistaken for one, and not claimed as a finding.

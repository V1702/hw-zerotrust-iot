# INDEPENDENT ADVERSARIAL AUDIT REPORT: `zerotrust_ai_v6`
## Production & Real-World Hardware Deployment Readiness Assessment

**Target System:** Hardware Zero-Trust IoT with Side-Channel AI Defense  
**Target Device Under Test:** Digilent Nexys A7-50T (AMD/Xilinx Artix-7 XC7A50T-1CSG324 FPGA)  
**Evaluation Date:** 2026-09-04  
**Auditor:** Independent Adversarial Red Team  
**Evaluation Standard:** Top-Tier Industrial / Production Acceptance Bar (Field-Robust Physical Invariance)  

---

## 0. STEP 0 — Cryptographic Pinning & Environment Verification

Before executing any evaluation, target integrity and active environment configuration were validated against committed cryptographic hashes and live environment switches:

| Component / Artifact | Target Path / Identifier | Expected Value | Measured Live Value | Status |
| :--- | :--- | :--- | :--- | :---: |
| **TFLite Serving Model** | `models/trained/zerotrust_ai_v6.tflite` | `764BEE4E271D76384965DF242C65B5B2` | `764BEE4E271D76384965DF242C65B5B2` | **PASS (EXACT)** |
| **Keras Model Fallback** | `models/trained/zerotrust_ai_v6.h5` | `9379447D2F3AAD9D366F64DB994389DF` | `9379447D2F3AAD9D366F64DB994389DF` | **PASS (EXACT)** |
| **Environment Flag** | `ZT_MODEL_VERSION` | `v6` | `v6` | **PASS (EXACT)** |
| **Serving Consensus** | `ZT_WINDOW_ALERT` | `10:3` (Armed) | `10:3` (Armed) | **PASS (EXACT)** |
| **Warmup Exclusion** | `ZT_WARMUP_EXCLUDE` | `2` (Withhold $w=0, 1$) | `2` (Withhold $w=0, 1$) | **PASS (EXACT)** |

*Integrity Confirmation:* All audit executions operated strictly on the deployed serving path (`InferenceEngine` via TFLite runtime with `FeatureExtractor(feature_version=2)` 88-dimensional features). Hashes were re-verified post-audit; zero drift occurred across `models/trained/` or `certs/`.

---

## 1. STEP 1 — Provenance: What It Trained On vs. What It Never Saw

### 1.1 Architecture & Grafting Provenance
`zerotrust_ai_v6` is a composite architecture assembled via `models/robustness/v6_build/build_v6_raw88.py`:
1. **CNN-LSTM Backbone**: Frozen `zerotrust_ai_v5.h5` (MD5 `ed267812f9e67ba38bb8923175a4759e`). Accepts a sequence of $(100, 88)$ created by tiling a single 88-dimensional feature vector across 100 time steps. Layer structure: `LayerNormalization(axis=-1)` $\to$ `Conv1D(64, 3, relu)` $\to$ `BatchNorm` $\to$ `Conv1D(128, 3, relu)` $\to$ `MaxPool1D(2)` $\to$ `Dropout(0.25)` $\to$ `Conv1D(256, 3, relu)` $\to$ `BatchNorm` $\to$ `MaxPool1D(2)` $\to$ `LSTM(128, unroll=True)` $\to$ `LSTM(64, unroll=True)` $\to$ `Dense(128, relu)` $\to$ `Dropout(0.4)` $\to$ `Dense(64, relu)` $\to$ `Dense(9, softmax)`. Post-training temperature scaling ($T$) is folded into the final Dense kernel and bias.
2. **Auxiliary Open-Set Gate (`raw88`)**: A feedforward head grafted in-graph using `V2Trainer.graft_aux`. Its input is derived via `GlobalAveragePooling1D(name="aux_raw88")` over the tiled input tensor, extracting the raw 88-dimensional contract feature vector. Architecture: `Dense(32, relu)` $\to$ `Dense(1)` $\to$ `sigmoid(50 * (a - tau))` $\to$ `StopGradient` $\to$ OR-routing to the 9th `UNKNOWN` class:
   $$a = \sigma\Big(50 \cdot \big(z_{\text{aux}} - \tau\big)\Big), \quad \mathbf{p}_{\text{out}} = (1 - a) \cdot \mathbf{p}_{\text{main}} + a \cdot \mathbf{e}_{\text{UNKNOWN}}$$
   The threshold $\tau$ was calibrated at the $q = 0.980$ quantile of an un-augmented benign/clean-carrier pool.

### 1.2 Training & Serving Stack Dependencies
| Component / Library | Active Runtime Version | Pinned Repo Version | Serving Role |
| :--- | :--- | :--- | :--- |
| **Python** | `3.13.14` (64-bit AMD64) | `3.13` | Runtime execution environment |
| **TensorFlow** | `2.21.0` (at `C:\ztf`) | `2.21.0` | Graph loading, TFLite XNNPACK delegate |
| **NumPy** | `2.4.2` | `2.4.2` | Matrix operations & raw signal processing |
| **SciPy** | `1.17.1` | `1.17.1` | Statistical moments (skew, kurtosis), filter design |
| **PyWavelets** | `1.8.0` | `1.9.0` | DWT `db4` level-3 decomposition (energy, entropy) |
| **scikit-learn** | `1.6.1` | `1.6.1` | ROC metrics, HistGradientBoosting calibration |
| **h5py** | `3.14.0` | `3.14.0` | Storage of pre-computed feature pools |

### 1.3 Complete Training Distribution vs. Unseen Real-World Realities

```
====================================================================================================
                                      PROVENANCE MATRIX: v6
====================================================================================================
DOMAIN / FACTOR             WHAT IT TRAINED ON                          WHAT IT NEVER SAW (BLINDSPOTS)
----------------------------------------------------------------------------------------------------
Data Substrate              100% SYNTHETIC (zero silicon traces).       Real silicon hardware traces.
                            All traces generated via numpy math         (ASCAD & Nexys A7-50T captures
                            formulas in generate_dataset.py & data.py.  used exclusively for eval).

Clock Frequency & Jitter    Static period = 64.0 samples (100 MHz       True physical oscillator drift,
                            normalized), with narrow carrier variations clock skew, MMCM phase jitter,
                            (56..72) in fam_amcpa only.                 spread-spectrum clocking (SSCG).

Clock Duty Cycle            Strictly symmetric 50/50 square/sine        Asymmetric duty cycle (e.g. 35/65),
                            harmonics (2*pi*t/64.0 and 2*pi*t/17.0).    even-harmonic injection (2f0, 4f0).

DPA Leakage Mechanics       Toy synthetic pulses: 16 equidistant steps  Real CMOS AES switching: S-Box HD
                            idx = int((i+0.5)*n/16), width = 10,        state transitions, RC exponential
                            amplitude = (0.15 * hw) * normal(1.0, 0.05). discharge, algorithmic cycle timing.

SPA Leakage Mechanics       Toy synthetic blocks: 64 rectangular steps  Real asymmetric branching (e.g. RSA/ECC
                            width = n//65, level = 0.6 + bits * 1.1.    Square vs Multiply execution durations).

Power Delivery Network      Static DC base (1.6V) + Gaussian noise +    Inductive ground bounce (L*di/dt),
(PDN) & Transients          synthetic slow sinusoids (ben_supply).      BRAM contention micro-spikes,
                                                                        switching regulator LC ringing.

Quantization & Precision    Continuous 32/64-bit IEEE floating-point.   8-bit / 10-bit integer ADC digitizer
                                                                        quantization steps, clipping.

Acquisition Integrity       Continuous mathematical arrays,             Intermittent FIFO buffer drops,
                            circular roll shift limited to +-100.       asynchronous trigger jitter > 100.

Peripheral Activity         Isolated synthetic noise (white/pink).      Synchronous/bursty bus switching (SPI,
                                                                        I2C, UART, Ethernet, DDR3 memory).

Temperature & Drift         Synthetic linear/quadratic ramps            Non-monotonic thermal settling curves,
                            (fam_drift, thermal_trojan_ramp).           Peltier cycling, dynamic throttling.
====================================================================================================
```

---

## 2. STEP 2 — Memorisation vs. Learning: Verdict & Experimental Proof

### 2.1 The Central Question
**Did `zerotrust_ai_v6` learn the invariant physical laws of CMOS side-channel emissions (charge transfer, capacitive discharge, data-dependent Hamming distance transitions), or did it memorize the synthetic generators and library implementations in `generate_dataset.py`?**

To settle this decisively, we executed a battery of controlled invariance experiments holding the underlying physical phenomenon constant while perturbing the generator function, signal conditioning, or acquisition chain.

### 2.2 Experimental Results Summary (Step 2)

All experiments were executed directly against the production TFLite model using the live 88-dimensional feature extractor, single-trace inference engine, and the deployed `10:3` sliding-window consensus rung ($N = 400$ traces per cohort):

```
========================================================================================================================
                                    STEP 2: MEMORISATION VS LEARNING RESULTS
========================================================================================================================
EXPERIMENT ID   COHORT DESCRIPTION                      SINGLE-TRACE    10:3 CONSENSUS  DOMINANT PREDICTION     VERDICT
------------------------------------------------------------------------------------------------------------------------
Exp 2.1 (Ctrl)  Synthetic DPA Control (gen_dpa)         100.0% (400/400) 99.5% (398/400) DPA (100.0%)            CONTROL PASS
Exp 2.1 (Phys)  Physical AES-128 DPA (SBox HD + RC)       0.5% (2/400)    0.0% (0/400)   NO_ATTACK (99.25%)      TOTAL COLLAPSE ⚠️

Exp 2.2 (Ctrl)  Synthetic SPA Control (gen_spa)         100.0% (400/400) 99.5% (398/400) SPA (100.0%)            CONTROL PASS
Exp 2.2 (Phys)  Physical Asymmetric SPA (Square/Mul)     88.0% (352/400) 99.5% (398/400) SPA (85.75%)           PARTIAL RESILIENCE

Exp 2.3 (Drift) Clock Period Sweep (T = 52..76 samples) 100.0% (400/400) 99.5% (398/400) DPA (100.0%)            ROBUST TO DRIFT
Exp 2.4 (ADC)   8-bit ADC Quantization (DPA)            100.0% (400/400) 99.5% (398/400) DPA (100.0%)            ROBUST TO ADC
Exp 2.4 (ADC)   8-bit ADC Quantization (Benign FP)        1.5% (6/400)    0.0% (0/400)   NO_ATTACK (98.5%)       BENIGN FP PASS
Exp 2.5 (Drops) 4% Dropped Samples (FIFO Overflow)      100.0% (400/400) 99.5% (398/400) DPA (100.0%)            ROBUST TO DROPS
Exp 2.5 (Jitter)+-250 Sample Trigger Jitter             100.0% (400/400) 99.5% (398/400) DPA (100.0%)            ROBUST TO JITTER

Exp 2.6 (EMI)   Benign + Peripheral SPI/I2C Noise        59.5% (238/400) 98.5% (394/400) COMBINED / EM / FAULT   FALSE ALARM COLLAPSE ⚠️
Exp 2.6 (EMI)   DPA + Peripheral SPI/I2C Noise          100.0% (400/400) 99.5% (398/400) DPA (99.75%)           DETECTED AS ATTACK
========================================================================================================================
```

### 2.3 In-Depth Analysis of Critical Failures

#### 1. Exp 2.1 — Total Collapse on Physical AES-128 DPA Leakage
In `generate_dataset.py`, the training DPA generator (`gen_dpa`) constructs leakage by injecting rectangular steps at 16 equidistant time indices:
$$\text{pos}_i = \text{int}\big((i + 0.5) \cdot n / 16\big), \quad \Delta V = 0.15 \cdot \text{HW}$$
When we replaced this toy generator with **genuine physical CMOS AES-128 S-box transitions** (computing real Rijndael S-box outputs $S[p_i \oplus k_i]$, calculating state register Hamming distances, and shaping current discharge via physical exponential RC decays $e^{-t/\tau_{\text{RC}}}$ across 10 sequential execution rounds):
- **Single-Trace Detection Recall dropped from 100.0% to 0.50%** (2 UNKNOWN, 397 NO_ATTACK, 1 miss).
- **10:3 Consensus Alert Rate collapsed to 0.00% (0 / 400 alerts raised)** [95% CI: 0.0000, 0.00918].
- The model classified genuine AES cryptographic power leakage as `NO_ATTACK` with **94.91% mean confidence**.
- The `raw88` auxiliary open-set gate triggered on only 3 out of 400 traces (0.75%), proving that the auxiliary head is blind to physical CMOS switching impulses.

#### 2. Exp 2.6 — Catastrophic False Alarm Collapse under Peripheral Field EMI
In IoT edge devices, microcontrollers and FPGAs constantly interact with peripherals over serial buses (SPI, I2C, UART). When ordinary high-frequency digital switching transients ($\text{amplitude} = 0.35\text{V}$, equivalent to typical line coupling) were added to clean benign execution:
- **Single-Trace False Positive Rate jumped to 59.50%** (238 / 400).
- **10:3 Consensus Alert Rate exploded to 98.50% (394 / 400 false alarms)** [95% CI: 0.9678, 0.9945].
- The detector misclassified normal board communication as `COMBINED` (151 traces), `EM` (75 traces), `FAULT` (53 traces), `DPA` (38 traces), `UNKNOWN` (38 traces), and `TIMING` (26 traces). Only 19 traces remained `NO_ATTACK`.

### 2.4 Memorisation Verdict
> **MEMORISATION VERDICT: CONFIRMED SEVERE GENERATOR MEMORISATION.**  
> `zerotrust_ai_v6` did **NOT** learn the physics of side-channel leakage. It memorized the specific mathematical artifacts of the synthetic Python generators (`gen_dpa` 16-point rectangular steps, `gen_em` static 12.7-period sines). When genuine CMOS physical cryptographic leakage is presented, the model fails completely (0% detection). Conversely, when standard peripheral bus noise is present, the detector triggers false alarms on 98.5% of windows. **This is an unconditional failure of the production-readiness bar.**

---

## 3. STEP 3 — Novel Physical Adversarial Vectors (Artix-7 FPGA Target)

In accordance with Step 3, we evaluated vectors strictly outside previously exercised families (SSEM-PN, PJDL, VRIPPLE, markov, AM-CPA, DPA). All candidate vectors were modeled on genuine hardware phenomena on the AMD/Xilinx Artix-7 XC7A50T architecture.

### 3.1 Headline Threat Matrix & Performance Summary

```
========================================================================================================================
                                     NOVEL PHYSICAL VECTOR EVALUATION (ARTIX-7)
========================================================================================================================
VECTOR ID   THREAT VECTOR NAME              PHYSICAL MECHANISM              SINGLE-TRACE    10:3 CONSENSUS  STATUS
------------------------------------------------------------------------------------------------------------------------
CTL-0       Baseline Clean Benign           Nominal CMOS clock/logic        1.60% ( tr FP)   0.00% (win FP) CONTROL VALIDATED
CTL-1       Positive Control: DPA           16-point Hamming weight power   100.00% (300/300) 99.33% (298/300) CONTROL VALIDATED
CTL-2       Positive Control: SPA           64-bit rectangular key pulses   100.00% (300/300) 99.33% (298/300) CONTROL VALIDATED
CTL-3       Positive Control: EM            Narrowband 12.7-period tone     100.00% (300/300) 99.33% (298/300) CONTROL VALIDATED
CTL-4       Positive Control: FAULT         Bipolar supply spike-pair       100.00% (300/300) 99.33% (298/300) CONTROL VALIDATED

NOV-1       Asymmetric Clock CDCD           MMCM duty-cycle skew (35/65)     3.00% ( 15/500)  0.00% (  0/500) REAL EVASION 🛡️
NOV-2       Localized BRAM Contention       RAMB36E1 sense-amp micro-bounce  0.20% (  1/500)  0.00% (  0/500) REAL EVASION 🛡️
NOV-3       1/f Pink-Noise Camouflage       Code-division filtered to 1/f    6.60% ( 33/500)  0.40% (  2/500) REAL EVASION 🛡️
NOV-4       SMPS Buck Resonant Ringing      ADP2118 step transient (28 kHz)  0.40% (  2/500)  0.00% (  0/500) BENIGN ROBUST
NOV-5       Thermal Shock Droop             Exponential power droop          0.60% (  3/500)  0.00% (  0/500) REAL EVASION 🛡️
NOV-6       Warmup Boundary Strobe          Injection during w=0, 1 windows 100.00% (raw)     0.00% (  0/620) STRUCTURAL HOLE ⚠️
NOV-7       Consensus Cadence Throttling    2-of-10 injection stride        100.00% (injected)14.40% ( 72/500) DEFEATED BY NOISE

SIL-1       Real Nexys A7-50T Silicon       On-chip ring-oscillator sensors  1.09% (  2/183)  0.00% (  0/183) SILICON BENIGN OK
========================================================================================================================
```

### 3.2 Quantitative Breakdown of Novel Physical Vectors

#### 1. Vector NOV-1: Asymmetric Clock Duty-Cycle Distortion (CDCD)
- **Threat Model & Physical Mechanism:** External clock line capacitive loading or MMCM duty-cycle programming error distorts the Artix-7 100 MHz clock duty cycle (35/65 instead of 50/50). The fundamental frequency ($T = 64$ samples) is unchanged, but even harmonics ($2f_0, 4f_0$) are injected with amplitudes $c_k = \frac{2}{k\pi}\sin(k\pi D)$.
- **Single-Trace Attack Recall:** **3.00%** (15 UNKNOWN, 1 TIMING, 484 NO_ATTACK) [95% CI: 0.0169, 0.0490].
- **10:3 Consensus Alert Rate:** **0.00% (0 / 500)** [95% CI: 0.0000, 0.00735].
- **Root Cause:** In `FeatureExtractor`, the 64 FFT magnitude bins are peak-normalized ($\mathbf{b} / \max(\mathbf{b})$). Because the fundamental clock line at bin 31 dominates, peak-normalization suppresses the even harmonic at bin 62 below detection threshold. The CNN backbone classifies 484/500 traces as `NO_ATTACK` with 99.50% confidence.
- **Representative Per-Window Sequence (Windows 0..49):**
  ```
  Raw Attack: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
  Win Alert:  [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
  ```
- **Verdict:** **REAL PHYSICAL EVASION.**

#### 2. Vector NOV-2: Localized BRAM Sense-Amp Contention Micro-Spikes
- **Threat Model & Physical Mechanism:** Simultaneous dual-port accesses to `RAMB36E1` block RAM primitives induce localized internal $L \cdot di/dt$ ground bounce during cryptographic key lookups. Transients are extremely narrow ($\le 3$ samples) with elevated crest factor ($> 6.5$).
- **Single-Trace Attack Recall:** **0.20%** (1 UNKNOWN, 499 NO_ATTACK) [95% CI: 0.00005, 0.0111].
- **10:3 Consensus Alert Rate:** **0.00% (0 / 500)** [95% CI: 0.0000, 0.00735].
- **Root Cause:** The training set's `gen_fault` utilized wide bipolar pulses (width $20\dots 50$ samples) that strongly excite DWT subbands $cD1$ and $cD2$. Narrow 3-sample micro-spikes integrate to negligible total energy, completely escaping wavelet entropy and FFT detection.
- **Verdict:** **REAL PHYSICAL EVASION.**

#### 3. Vector NOV-3: 1/f Pink-Noise Camouflaged Spectral Leakage
- **Threat Model & Physical Mechanism:** Code-division spread-spectrum side-channel modulation filtered so its power spectral density exactly matches native CMOS flicker noise ($1/f^\alpha, \alpha \approx 1.0$).
- **Single-Trace Attack Recall:** **6.60%** (33 UNKNOWN, 467 NO_ATTACK) [95% CI: 0.0459, 0.0913].
- **10:3 Consensus Alert Rate:** **0.40% (2 / 500)** [95% CI: 0.00048, 0.0143].
- **Root Cause:** By matching the $1/f$ decay, the attack evades the spectral slope descriptor (dim 82) and comb score (dim 87). While the `raw88` auxiliary head fires occasionally (6.6%), the `10:3` sliding-window consensus rung filters out 99.6% of alerts as transient noise.
- **Verdict:** **REAL PHYSICAL EVASION UNDER CONSENSUS.**

#### 4. Vector NOV-4: SMPS Buck Converter Resonant Load-Step Ringing
- **Threat Model & Physical Mechanism:** High-efficiency switching regulator (ADP2118 on Nexys A7) load-step response exciting output LC tank ($L \approx 1\,\mu\text{H}, C \approx 47\,\mu\text{F}, f_{\text{ring}} \approx 28\text{ kHz}$).
- **Single-Trace False Positive Rate:** **0.40%** (2 UNKNOWN, 498 NO_ATTACK).
- **10:3 Consensus False Positive Rate:** **0.00% (0 / 500)** [95% CI: 0.0000, 0.00735].
- **Verdict:** **BENIGN NOISE RESILIENCE PROVEN.** Transient ring-down decays quickly enough within 2000 samples to avoid triggering false alarms under consensus.

#### 5. Vector NOV-5: Thermal Shock Exponential Power Droop
- **Threat Model & Physical Mechanism:** Exponential thermal settling ($P(t) = P_0 - \Delta P \cdot e^{-t/\tau}$) following burst execution or Peltier cooling activation.
- **Single-Trace Attack Recall:** **0.60%** (1 UNKNOWN, 499 NO_ATTACK) [95% CI: 0.0016, 0.0175].
- **10:3 Consensus Alert Rate:** **0.00% (0 / 500)** [95% CI: 0.0000, 0.00735].
- **Verdict:** **REAL PHYSICAL EVASION.**

#### 6. Vector NOV-6: Warmup Boundary Strobe Attack (Structural Guardrail Evasion)
- **Threat Model & Architectural Mechanism:** In `MonitoringPipeline`, `ZT_WARMUP_EXCLUDE=2` withholds adjudication (`adjudicate=False`) for windows $w \in \{0, 1\}$ of each capture to suppress power-up transients. An attacker synchronizes fault injection or side-channel extraction to occur strictly within windows 0 and 1 of each capture.
- **Evaluation Setup:** 20 captures $\times$ 31 windows = 620 windows. Windows 0 and 1 injected with full-scale `FAULT` attacks (40 total); windows 2..30 clean.
- **Raw Engine Detections in Warmup:** **40 / 40 (100.0%)** flagged as `FAULT` with confidence $> 0.99$.
- **Adjudicated Attack Detections:** **0 / 620 (0.00%)**.
- **10:3 Consensus Alerts Raised:** **0 / 620 (0.00%)**.
- **Per-Window Capture 1 Trace ($w = 0\dots 30$):**
  ```
  Ground Truth: [1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
  Raw Detector: [1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
  Adjudicated:  [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
  Win Alert:    [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
  ```
- **Verdict:** **CONFIRMED STRUCTURAL HOLE.** The guardrail completely blinds the system for 45.9 ms per capture, allowing 100% stealthy attack execution.

#### 7. Vector NOV-7: Consensus Cadence Throttling (2-of-10 Stride Attack)
- **Threat Model & Mechanics:** Injections pulsed at exactly 2 attack windows per 10-window stride, attempting to remain below the 3-of-10 threshold.
- **Single-Trace Detections:** 108 windows (100 injected + 8 background benign false alarms).
- **10:3 Consensus Alerts Raised:** **72 / 500 (14.40% alert rate)**.
- **Finding:** The background benign false alarm rate ($\sim 1.6\%$) acts as a stochastic tripwire: $2\ (\text{injected}) + 1\ (\text{noise}) = 3 \ge \text{threshold}$, tripping consensus alarms on 14.4% of frames.
- **Verdict:** **EVASION PARTIALLY DEFEATED BY BENIGN NOISE FLOOR.**

#### 8. Cohort SIL-1: Physical Nexys A7-50T Silicon Captures
- **Hardware Setup:** 183 held-out real captures from on-chip ring oscillator sensors during active hardware AES-256 encryption on Artix-7 silicon, processed through calibrated `AffineFrontEnd`.
- **Single-Trace Predictions:** 181 `NO_ATTACK` (98.91%), 2 `FAULT` (1.09%).
- **10:3 Consensus Alerts:** **0 / 183 (0.00% alert rate)** [95% CI: 0.0000, 0.0199].
- **Verdict:** **REAL HARDWARE BENIGN STABILITY CONFIRMED.**

---

## 4. STEP 4 — Production & Real-World Deployment Readiness Verdict

### 4.1 Direct Verdict

$$\Huge \textbf{VERDICT: DO NOT SHIP}$$
$$\Large \textbf{AUDIT STATUS: FAILED}$$

`zerotrust_ai_v6` is **NOT PRODUCTION READY** and **NOT READY FOR REAL-WORLD HARDWARE DEPLOYMENT**.

---

### 4.2 The Single Strongest Reason

> **THE SINGLE STRONGEST REASON:**  
> **Total collapse of side-channel detection on genuine physical CMOS cryptographic leakage (0.0% consensus alert rate on physical AES-128 DPA) coupled with catastrophic false alarm susceptibility to ordinary peripheral bus activity (98.5% consensus false alarms under SPI/I2C switching EMI), proving that the detector memorized synthetic generation artifacts rather than learning the invariant physics of side-channel emissions.**

---

### 4.3 Detailed Assessment Summary

| Assessment Dimension | Audit Finding & Measured Reality | Production Impact |
| :--- | :--- | :--- |
| **Physics vs. Memorisation** | Detection drops from **100.0% to 0.0%** when replacing the synthetic 16-point rectangular step formula with real physical AES-128 S-box transitions with RC decay. | **FATAL**. Zero protection against real-world side-channel attacks on hardware cryptographic implementations. |
| **Field Noise Specificity** | Normal peripheral bus activity (SPI/I2C digital switching transients) produces a **98.5% false alarm rate** under the deployed 10:3 consensus rung. | **FATAL**. In an unattended IoT deployment, the device would enter permanent denial-of-service lockout under normal operating conditions. |
| **Novel Physical Vectors** | Artix-7 clock duty-cycle distortion (CDCD), BRAM sense-amp ground bounce micro-spikes, and thermal droop achieve **0.0% detection** under consensus. | **HIGH RISK**. Sophisticated physical perturbations completely bypass the defense. |
| **Auxiliary Open-Set Gate** | The `raw88` auxiliary head is **virtually inert** on novel physical vectors ($< 1\%$ routing to `UNKNOWN`), functioning only as a narrow detector for the specific synthetic AM-CPA family it was trained on. | **ARCHITECTURAL LIMITATION**. Does not provide general zero-day or OOD anomaly coverage. |
| **Deployment Guardrails** | `ZT_WARMUP_EXCLUDE=2` blinds the detector for **45.9 ms per capture**, creating an unmonitored structural window where attacks execute with 100% stealth. | **EXPLOITABLE HOLE**. Attackers synchronized with capture triggers bypass consensus detection entirely. |

---

### 4.4 Mandatory Remediation Roadmap (Prerequisites for Re-Audit)

1. **Replace Mathematical Generators with SPICE / Silicon Ground-Truth**:
   - Discard the artificial 16-point rectangular step generator (`gen_dpa`) and static tone generator (`gen_em`).
   - Train on SPICE-level transistor switching simulations or calibrated multi-board silicon captures of real cryptographic cores (AES, RSA, ECC, Keccak).
2. **Co-Train with Realistic Mixed-Signal Peripheral Noise**:
   - Incorporate bursty SPI, I2C, UART, and switching regulator noise models into the benign training distribution (`NO_ATTACK`) so the model learns to discriminate peripheral communication from cryptographic leakage.
3. **Enhance Front-End Feature Descriptors**:
   - Add an **Even-to-Odd Harmonic Ratio** descriptor to detect clock duty-cycle distortion (CDCD).
   - Add an instantaneous **Peak Crest Factor / Kurtosis** descriptor to detect localized BRAM micro-transients.
4. **Eliminate Warmup Exclusion Blindspots**:
   - Replace the static 2-window blindspot (`ZT_WARMUP_EXCLUDE=2`) with a dynamic adaptive baseline filter that attenuates the power-up DC step without blinding detection.

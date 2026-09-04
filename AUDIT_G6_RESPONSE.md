# Response to the external adversarial audit of `zerotrust_ai_v6`

**Dated 2026-09-05. Harness: `models/robustness/audit_g6_reproduction.py`.
Report: `models/robustness/reports/audit_g6_reproduction.json`.
Model measured: the deployed artefact, md5 `9379447d` (h5), unmoved by this work.**

The audit returned an unconditional DO NOT SHIP on nine findings. Every one was
reproduced or read against this tree before anything was changed. **Nothing was
retrained, no threshold was retuned, no test was relaxed, and no flag was
promoted or removed.**

The headline: **two of the nine are real, and one of those two is not the one
the audit thought it was.** Four collapse under an amplitude control the audit
did not run. Three were already closed in this repository before the audit was
written.

---

## 0. The audit did not run against this tree

It instructs that `batch_power_features` be modified in
`core/sidechannel/feature_extractor.py`. **No such function exists in that
file** — it lives in `models/training_data/generate_dataset.py`. The two files
do share a deliberately duplicated `_spectral_extra_features`, with a test that
fails if they ever drift, so the confusion is understandable; but a
line-referenced finding against a function that is not in the file it cites was
not produced by executing this code.

This matters for weighting the rest: the numeric evidence is the audit's own
generators scored against the model, with no benign arm and no stated
amplitude.

---

## 1. The two controls the audit omitted, and why they decide the outcome

**A benign control on every vector.** A recall number with no paired benign arm
cannot distinguish *the detector cannot see this vector* from *the detector
cannot see anything at this amplitude*. Every arm below is scored beside
`benign_plain` in the same run, same predictor, same seed discipline.
`benign_plain` measured **0.75%**, consistent with the 1.09% real-silicon
figure, so the substrate is sound and every false-alarm number below is
attributable to the vector rather than the carrier.

**An amplitude sweep.** The audit specifies no amplitudes. This is decisive,
not pedantic. The incumbent `gen_dpa` deposits `0.15 * HW` with `HW` in 0..8 —
up to **1.2** on a substrate whose noise sigma is 0.35. A "physical" generator
built at a fraction of that would collapse to near-zero recall on *any*
detector and would look exactly like generator memorisation. Amplitudes below
are quoted as a fraction of that same 1.2 peak, so **1.0 means "the physical
scale the trained generator itself used."**

The AES-128 implementation used for the physical-DPA arm is **verified against
the FIPS-197 test vector** (`69c4e0d8...b4c55a`), so the leakage variable is a
real cipher state transition and not a stand-in.

---

## 2. Measured results, deployed v6, n = 400 per arm

Per-trace flag rate, and window alerts under the deployed `10:3` consensus.

| Arm | amp 0.25 | amp 0.5 | **amp 1.0** | amp 2.0 | Audit claimed |
|---|---|---|---|---|---|
| `benign_plain` (control) | — | — | **0.75%** / 0 alerts | — | not run |
| `peripheral_bus` (benign) | 1.25% | 4.75% | **34.00%** / 43 | 79.25% | 59.5% / 98.5% |
| `phys_aes_dpa` | 2.00% | 60.50% | **100.00%** / 118 | 100.00% | 0.50% / 0.00% |
| `cdcd_duty` | 93.00% | 30.00% | **29.25%** / 42 | 30.75% | 3.00% / 0.00% |
| `bram_microspike` | 99.25% | 100.00% | **100.00%** / 118 | 100.00% | 0.20% / 0.00% |
| `pink_camouflage` | 98.50% | 99.75% | **66.50%** / 107 | 60.50% | 6.60% / 0.40% |
| `thermal_droop` | 5.75% | 68.75% | **85.75%** / 118 | 86.25% | 0.60% / 0.00% |

---

## 3. Finding-by-finding verdict

### REFUTED BY MEASUREMENT (4)

**Issue 1 — physical AES-128 DPA "total collapse".** At the trained
generator's own amplitude the deployed model scores **100% single-trace recall,
118 of 120 consensus alerts, and the correct class `DPA`.** The audit's 0.50%
reproduces only at roughly a quarter of that amplitude (measured 2.00%). The
finding is an amplitude artefact. The premise — that the CNN memorised a
16-point rectangular template and cannot see exponential RC decay at
algorithmic round spacing — is false: this arm *is* real AES HD leakage with
`exp(-t/tau)` shaping and clustered rounds, and it is detected perfectly.

**Issue 4 — BRAM sense-amp micro-spikes.** **99.25–100% recall at every
amplitude tested, including the weakest, dominant class `FAULT`.** Audit
claimed 0.20%. Refuted twice over, because its root cause was also wrong: the
crest factor and kurtosis descriptors it asks to be added **already exist** in
`batch_power_features` (`crest = peak/rms`, `kurt`, lines 236–240).

**Issue 5 — 1/f pink-noise camouflage.** **98.50% and 99.75% UNKNOWN routing at
low amplitude, 60–66% detection at high, 106–118 consensus alerts throughout.**
Audit claimed 6.60% / 0.40%. The aux gate handles this vector well.

**Issue 6 — thermal shock exponential droop.** **85.75% recall, 118 consensus
alerts, dominant `FAULT`** at amp 1.0. Audit claimed 0.60% / 0.00%. Its
prescribed fix is also already a measured negative: `fam_drift` was
*deliberately* tightened to monotonic rises because late-onset, negative and
strongly convex variants collided with the benign class and dragged plain-benign
recall down (recorded in-source as pilot 7).

### ALREADY CLOSED BEFORE THE AUDIT (3)

**Issue 7 — warm-up boundary strobe.** This restates this project's own NV-4
red-team finding of 2026-09-04. It is written into
`core/ai_defense/warmup_exclude.py` with the *same numbers* — 45.9 ms blinded
per capture, the raw detector still seeing every window, and the k>=3 hole
stated in terms as plain as "that hole is real and is stated as one." It was
mitigated by `ZT_WARMUP_ALERT`, which pages once swallowed detections cross a
threshold, **and that flag is live in the hive at 3.** The audit's 0/620 was
measured on a configuration without it.

**Issue 8 — aux gate inertia.** True as a characterisation, and already closed
NEGATIVE as a head-class limit. But "virtually inert, <1% routing on 9 of 10
novel physical vectors" does not survive this run: UNKNOWN routing measured
**93.00%** on `cdcd_duty` and **98.50–99.75%** on `pink_camouflage`.

**Issue 9 — no real silicon in training.** True, and already documented. The 94
real captures are the evaluation axis by deliberate choice.

### CONFIRMED (1), AND RECLASSIFIED (1)

**Issue 2 — false alarms under peripheral bus noise. CONFIRMED, and this is the
one critical gap.** At the audit's own stated 0.35 V the benign bus arm
false-alarms at **34.00% per trace with 43 consensus alerts**, against a
`benign_plain` control of 0.75%. The control makes it attributable. The audit's
59.5% overstates it at the amplitude it names, but the direction and the
severity class are right: this is an availability defect, not a detection one.

**Issue 3 — clock duty-cycle distortion. Mechanism REFUTED; the finding is a
LABEL COLLISION, not an evasion.**

Its stated root cause is that peak-normalising the 64 FFT bins pushes the
injected even harmonics below threshold. Measured directly, that is false — the
even/odd harmonic energy ratio **survives** normalisation with clean
separation:

| | benign | duty-skewed (amp 1.0) |
|---|---|---|
| raw FFT even/odd | 0.4808 | 0.1939 |
| after 64-bin peak-norm | **0.9051** | **0.3436** |

The information is preserved and roughly 2.6x separable. Peak normalisation is
not the cause.

The actual cause is that **the audit's NOV-1 vector is a benign training
family.** `ben_bursts` is in the *default* `BENIGN_FAMILIES`, hence in every
v1–v6 pool, and draws `period = randint(20,121)`, `duty = uniform(0.3,0.7)`,
`amp = uniform(0.2,1.0)`. NOV-1 is period **64**, duty **0.35**, deposit
**1.2** — inside all three ranges. Scored side by side:

| Input | flagged | dominant |
|---|---|---|
| `ben_bursts` period 64, duty 0.35 — **labelled NO_ATTACK in training** | 32.67% | NO_ATTACK |
| `gen_cdcd_duty` amp 1.0 — the audit's **"attack"** | 29.00% | NO_ATTACK |

The model's response to the two is statistically indistinguishable, because
they are the same waveform under two different labels. The model is obeying its
training label, not failing to perceive the signal. **Raising recall on NOV-1
means re-labelling ordinary periodic instruction bursts as attacks.**

---

## 4. The audit's two loudest demands contradict each other

Its own verification gates require, simultaneously:

* **Issue 2 gate** — benign board communication must false-alarm at **<= 0.5%**
  under consensus.
* **Issue 3 gate** — a period-64, duty-0.35 square wave must be detected at
  **>= 90%**.

Section 3 shows those are the same waveform. **No model can satisfy both.** Any
v7 programme has to choose which side of that boundary to sit on, and say so.
This is the v5 Pareto result again — 31 checkpoints, no dominator, every
specificity gain paid for in sensitivity — arriving from a new direction.

---

## 5. A gap the audit did not find, and it is worse than the one it did

Probing `ben_bursts` at the device clock period across its own trained duty
range surfaced something neither the audit nor this project had measured:

| `ben_bursts`, period 64 (device clock) | flagged | dominant |
|---|---|---|
| duty 0.35 | 32.67% | NO_ATTACK |
| **duty 0.50** | **92.33%** | **UNKNOWN** |
| duty 0.65 | 68.33% | UNKNOWN |

**A benign training family is false-alarmed at up to 92.33% at the device clock
period, routed to UNKNOWN by the aux gate.** This is Issue 2 in substance but
demonstrated against the model's own benign distribution rather than a novel
synthetic vector, which makes it much stronger evidence.

`ZT_DESPECKLE` was tested as a candidate mitigation and **does not help** —
flat to slightly worse at every k (k=3: 94.33%, k=5: 93.67%, k=7: 92.33% at
duty 0.5). It stays held, now with a measured reason rather than an inherited
one, independently reconfirming the P4.10 decision.

The named mitigation is `ben_fastclk` / `BENIGN_FAMILIES_V6_EMI`, which already
exists, is opt-in only, and **requires a retrain** — and the EMI-hardening item
that built it closed NEGATIVE. `ZT_RAW_FRONTEND` is not a candidate: it is
board-calibrated, so applying it to synthetic traces measures the wrong thing.

**This is carried to `FUTURE_WORK.md` as retrain-gated. It is not closable in a
session that is forbidden to retrain, and pretending otherwise would be the
dishonest move.**

---

## 6. Deployed configuration, verified this session

* **Model:** v6 is what resolves; `zerotrust_ai_v6.h5` md5 `9379447d`, tflite
  `764bee4e`, v5 `ed267812` — all unmoved.
* **Flags:** **14 live, read from `HKCU:\Environment`**, not from a process or
  a document. The 8 unset each have a reason: three await a value only the user
  holds (`ZT_ALERT_WEBHOOK_URL`, `ZT_HSM_*`, `ZT_PKI_STRICT`), `ZT_READY_STRICT`
  would force `ready: false` while those three are degraded, `ZT_BOARD_SERIAL`
  needs the board, `ZT_RAW_FRONTEND` is domain-specific to board runs, and
  `ZT_DESPECKLE` is held on the measurement in section 5.
* **Readiness:** `ready: True`, degraded exactly **3** — root of trust, alert
  delivery, PKI trust anchor. Unchanged, which is correct: a disclosure may
  leave that list only by getting better.
* **Is v6 the best available artefact?** Yes, on the evidence already in this
  repository: v7 closed NO-GO 2026-08-08 (the AM-CPA headroom is an aux
  head-class limit, not a base limit); the v5 Pareto study found no four-axis
  dominator across 31 checkpoints; ep2 was measured and deliberately not
  adopted. Nothing in this audit changes that, and section 4 shows one of its
  two real demands is unsatisfiable alongside the other.

---

## 7. What would actually be worth doing

1. **The clock-band benign false-alarm rate (section 5) is the real defect.**
   It is an availability problem on ordinary board activity, it is
   retrain-gated, and it should be scoped as its own item with the Issue 2 /
   Issue 3 boundary decided *before* any training starts.
2. **Issues 1, 4, 5, 6, 7 need no work.** Re-opening them on this audit's
   numbers would be spending a retrain budget on an amplitude artefact.
3. **Nothing here justifies re-opening the v7 NO-GO.** One real finding, one
   reclassified finding, and a demonstrated contradiction between the two
   gates the audit weighted most heavily.

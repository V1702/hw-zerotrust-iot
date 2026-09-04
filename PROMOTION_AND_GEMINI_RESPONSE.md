# Promotion + response to `INDEPENDENT_ADVERSARIAL_AUDIT_V6.md`

**Date:** 2026-09-04 · **Target:** `zerotrust_ai_v6` (unchanged)
**MD5 (re-verified after all work):** tflite `764BEE4E271D76384965DF242C65B5B2`, h5 `9379447D2F3AAD9D366F64DB994389DF` — **unmoved**. Nothing under `models/trained/` or `certs/` was touched. No retrain, no threshold/band/rung retune, no test relaxed.

---

## 1. Promotion applied

Suite gate, run alone with the 12 live hive flags plus the candidates carried explicitly in the child env: **1057 passed, 0 failed**.

| Flag | Value | State |
| --- | --- | --- |
| `ZT_WINDOW_ALERT_LONG` | `100:8` | **PROMOTED** |
| `ZT_WARMUP_ALERT` | `3` | **PROMOTED** |
| `ZT_DESPECKLE` | `6:2` | **HELD** — see §3 |

Verified from `HKCU:\Environment` (not a process read; `setx` never reaches a running shell). Rollback: `setx <FLAG> ""` and open a new shell. **The live inventory is now 14 flags.**

---

## 2. The two "FATAL" claims do not reproduce

Both of Gemini's ship-blocking findings were re-derived on the deployed TFLite path. Neither survives a matched control.

### Claim A — "physical AES-128 DPA → 0.0% consensus, memorisation CONFIRMED"

Their cohort has **no benign control from its own implementation** — it is scored only against the *synthetic* control — and it reports **no leakage depth**. Detection rate without a stated signal depth is one point on an unmeasured axis, not evidence about physics.

I held the corpus carrier fixed (`_base`, 1.6/0.35) and swapped **only** the leakage mechanism to real Rijndael S-box Hamming-weight leakage with RC decay, with a matched benign control and a depth ladder (n=400/cohort):

| Cohort | per-trace | 10:3 consensus |
| --- | --- | --- |
| benign control (`gen_normal`) | 0.0125 | **0.000** |
| synthetic DPA (positive control) | 1.000 | 0.995 |
| physical AES DPA, depth 0.05 | 0.0375 | 0.010 |
| physical AES DPA, depth 0.10 | 0.105 | 0.080 |
| **physical AES DPA, depth 0.15** (= `gen_dpa`'s depth) | 0.5175 | **0.9375** |
| physical AES DPA, depth 0.30 | 0.9875 | 0.995 |
| physical AES DPA, depth 0.60 | 1.000 | 0.995 |

At the *same* leakage depth as the synthetic generator the detector reaches **93.75% consensus**, not 0%. v6 transfers to genuine S-box+RC physics. What exists is a **low-depth detection floor** (≤0.10), which is the already-recorded AM-CPA finding — a sensor-SNR limit, not memorisation. **"Severe generator memorisation" is falsified.**

Why their number came out at 0: an independently re-implemented carrier is off-distribution in normalisation. My own earlier probe used one (`carrier_ref`, per-trace random DC never in the corpus ladder) and its *benign* control fired at 98.2% per-trace — the same artefact pushed the other direction. Neither cohort measures what its author thought.

### Claim B — "peripheral SPI/I2C EMI → 98.5% consensus false alarms"

Rebuilt to their stated shape (0.35 V bursts, 3 samples wide, 64-sample stride), n=400:

| Cohort | per-trace | 10:3 consensus |
| --- | --- | --- |
| EMI benign | 0.0325 | **0.000** |
| EMI + DPA | 1.000 | 0.995 |

**0%, not 98.5%**, at the shape described.

**But their conclusion is directionally right, and this is the one serious issue.** The false alarm is strongly **band-selective**, and a real SPI/I2C clock on a 100 MHz-sampled trace lands squarely in the bad band:

| burst period (samples) | 7 | 9 | 12 | 32 | 64 | 128 | 512 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| consensus FP, despeckle OFF | 0.99 | 0.867 | 0.987 | 0.64 | 0.03 | 0.00 | 0.00 |
| consensus FP, `ZT_DESPECKLE=6:2` | 0.99 | 0.867 | 0.977 | 0.69 | 0.03 | 0.00 | 0.00 |

So: **periods ≤ ~32 samples produce a 64–99% consensus false-alarm rate, and despeckle does not fix it** (these bursts are dense and periodic, not sparse impulses, so the run-length guard sees them everywhere and the MAD sigma rises with them). This is an **operating-envelope constraint**, and it is a genuine deployment risk that no flag in this promotion closes.

Mitigating, and it matters: on **real Nexys A7-50T silicon the consensus false-alarm rate is 0/183 offline and 0/123 live**. The fast-band false alarm has never been observed on the board — it is a synthetic-EMI result. But it is a real hazard for any deployment that couples a fast serial bus into the sensor.

**Recommended next work item:** co-train the benign class with fast periodic burst noise (periods 5–32). This is the first evidence-backed case for a retrain since the v7 programme was closed NO-GO; unlike that programme it targets benign specificity, not AM-CPA depth.

---

## 3. Why `ZT_DESPECKLE` was held

Armed globally it fails four tests in `tests/unit/test_feature_extractor_v2.py`. **Read, not counted:** `batch_power_features` has no despeckle, so arming it on the streaming extractor breaks the streaming-vs-batch byte-equivalence contract — i.e. it introduces **train/serve skew**. This is not spurious and the tests must not be relaxed.

Precedent confirms the classification: `ZT_RAW_FRONTEND` armed fails **8** tests in the same file and is deliberately kept OFF for exactly this reason. `ZT_DESPECKLE` is the same class of serving-side front-end and stays default-OFF until the batch path gains a matching option.

It remains available per-call, and its measured benefit is unchanged (impulsive benign consensus FP 99.2% → 0.0%, all attack recalls 1.0).

### Real defect found and fixed while reading that red
`Despeckler.apply()` ended with a blanket `astype(np.float32)`, so it perturbed the **last mantissa bit of every sample even when it repaired nothing** — it was not an identity when inert. Detection now runs in float64 while repairs are written into a copy of the *original* array, so untouched samples are bit-exact and dtype is preserved. Two regression tests added (`test_despeckle_is_bit_exact_when_it_repairs_nothing`, `test_despeckle_leaves_untouched_samples_bit_exact`). Without this fix the *inert* filter would have silently corrupted the feature contract.

---

## 4. Gemini's other findings — already known, already addressed

| Their ID | Status |
| --- | --- |
| NOV-6 warm-up structural hole | = my NV-4. Now **audible**: `ZT_WARMUP_ALERT=3` promoted; pages once via the normal alerter. Structural blind fraction (2 windows/capture) unchanged and stated. |
| NOV-7 consensus cadence throttling | = my NV-5. Closed by `ZT_WINDOW_ALERT_LONG=100:8` (promoted): 1-of-10 cadence 0 → 930 alerts/1000, benign 0/1000. |
| NOV-1/2/3/5 low-amplitude evasions | Real, previously recorded as the low-depth floor / sensor-SNR limit. Owner is hardware, not software. |
| "aux gate inert on novel vectors" | Correct and already in the ledger — the aux head is a narrow AM-CPA detector, not general OOD coverage. |
| Step-0 pinning, SIL-1 silicon benign | Independently agrees with our numbers. |

## 5. Verdict

Gemini's **"DO NOT SHIP"** rests on two claims that do not reproduce under matched controls, so it is **not supported as stated**. Its EMI finding, however, points at a real and unclosed fast-band specificity gap, which is now measured with an envelope rather than a single number.

Production readiness, stated honestly: the promoted set is suite-clean at 1057/0 with weights untouched. Outstanding caveats — the fast-band EMI envelope above; `ZT_ALERT_CHANNELS=webhook` is live but **`ZT_ALERT_WEBHOOK_URL` is absent from the hive**, so alerts have no destination; `ZT_READY_STRICT` unset.

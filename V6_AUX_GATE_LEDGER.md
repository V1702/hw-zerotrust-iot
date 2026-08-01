# V6 aux-gate ledger — everything tried, every result, every trap, and where to start next

> **Purpose:** durable record so no attempt, dead end, or environment trap is repeated.
> Companion to `V6_ACCURACY_PARITY_PLAN.md` (the plan) and `V6_ACCURACY_PARITY_RESULT.md`
> (the formal negative result). **This file is the one to read first when resuming.**
>
> Last updated **2026-08-01**. Status: Workstream A **CLOSED (negative)**, nothing promoted,
> `zerotrust_ai_v6` still deployed. Workstream B **COMPLETE** (v6 live since 2026-07-26).
>
> **⚠️ 2026-08-01 — §5.2 (option C) HAS NOW BEEN RUN, ALL FOUR STEPS. Result: the pre-registered
> KILL.** See `AUX_TAIL_OBJECTIVE_RESULT.md`. Read §7 below before using anything in §2 or §5.2:
> two of this file's tables are read on the wrong axis, and the teacher has now been measured on
> the right one. **Do not re-run option C.**

---

## 0. Standing invariants — violate none of these

| # | Invariant | Why |
|---|---|---|
| I1 | **LOCAL ONLY. Never `git push`.** | Pre-patent disclosure risk. |
| I2 | **Never modify an eval-side generator, metric definition, or bar.** | Benchmark gaming; kills the paper. Hard-negative mining may only add to the **training-side** negative pool. |
| I3 | **Never overwrite v1–v5 artifacts.** md5-guard before *and* after every step: v5 `.h5` `ED267812F9E67BA38BB8923175A4759E`, v5 `.tflite` `FAF9E42389E55FB69ABAB881D2EF242A`, `zerotrust_ai_v6.h5` `9379447D2F3AAD9D366F64DB994389DF`. | These are the deliverables. |
| I4 | **Never self-promote.** Promotion is a user decision, always. | Explicit standing instruction. |
| I5 | **`StopGradient` stays a registered Keras layer** (`core/ai_defense/sg_layer.py`) — never a Python `Lambda`. | Lambda breaks reload/TFLite; SG is the G3 fix that blocks PGD riding the aux gate. |
| I6 | Feature contract is **(100, 88)**. Changing it ⇒ retrain the frozen v5 base ⇒ 10 gates + 12 PJDL + real-silicon + tflite ⇒ that is a **v7 program**, not a v6 tweak. | `core/sidechannel/feature_extractor.py` hardcodes `POWER_DIM = 80`. |

---

## 1. What the problem actually is (one paragraph)

v6 = frozen `zerotrust_ai_v5.h5` CNN-LSTM (8-class, 88-dim, seq input `(None,100,88)`) + a small MLP
aux head on the **raw 88-dim** feature, grafted in-graph by `V2Trainer.graft_aux` with a sigmoid
OR-term (sharpness k=50) that routes to a 9th `UNKNOWN` class. The gate can only **subtract** from
8-class accuracy (benign→UNKNOWN), never add — so **v5's 0.9978 is a hard ceiling**. Workstream A
asked: can the gate reach that ceiling (0 benign fires) *without* losing AM-CPA low-depth coverage
(user floor: depth-0.10 flag rate ≥ 0.90)? **Answer: not with any head we built. See §3.**

Bars in force (from code, not prose): AM-1 d0.18≥0.90 · AM-2 d0.10≥0.50 · **AM-3 d0.05≥0.20
(stretch, required for promotion)** · AM-4a d0.22≥0.70 · AM-4b d0.14≥0.40 · AM-5 d0.0≤0.02 ·
AM-6@{0.50,0.80,1.20} no regression vs v5 · **user kill floor d0.10 ≥ 0.90** · acc8 ≥ 0.9978 ·
NO_ATTACK ≥ 0.9975.

---

## 2. Everything tried, in order, with results

### 2.1 Pre-work findings (both changed the premises of the plan)

| ID | Finding | Result / fix |
|---|---|---|
| P1 | **The v6 build was non-deterministic.** `SEED` fed only numpy `default_rng`; Keras `Dense` init + fit shuffle draw from **TF's global RNG, never seeded**. | Same code+seeds gave **3** benign fires (promoted v6, acc 0.9969) vs **1** (rebuild, acc 0.9975). **FIXED:** `tf.keras.utils.set_random_seed(SEED)` at top of `train_aux()`. Verified bit-identical over two full retrains; deterministic rebuild reproduces promoted v6 exactly (row0 `[396,0,0,1,0,0,0,0,3]`, acc 0.9969, d0.10 0.9570). **Do not re-litigate — this is fixed and verified.** |
| P2 | **`tau_pool` is not a benign FP budget.** It was `[Fbn 3000, Fbn_clean 3000, Fcc 8000]` — **57% clean-carrier near-positives**. | `TAU_Q=0.980` does *not* mean "2% benign FP". Doesn't move the ROC (tau only slides along it) but every tau number in old reports must be read with this caveat. **Superseded** by `--tau-benign-fp` (held-out benign-only pool + Clopper–Pearson CI). |
| P3 | **The "3 benign fires" target is under-powered.** AM-5 measures the same population at B=1024 → p ≈ 0.004–0.010. On 400 traces 3 vs 0 is ~1.5σ; even current v6 has ≈13% chance of showing 0/400 on a redraw. | Any future benign-tail measurement must use **B ≥ 4096 with Clopper–Pearson**. The 4-retrain budget was partly spent chasing an effect the size of its own observation noise. |

### 2.2 The tau sweep and hard-negative mining (plan's authorized levers, budget 4/4 used)

All on the 32-unit single-hidden-layer aux head unless noted. Full table with all columns is §2 of
`V6_ACCURACY_PARITY_RESULT.md`.

| # | Config | tau/TAU_Q | benign fires | acc8 | **d0.10** | **d0.05** | Verdict |
|---|---|---|---|---|---|---|---|
| 1 | det baseline HID32 | 0.980 | 3 | 0.9969 | **0.9570** ✅ | 0.3330 ✅ | acc ✗ |
| 2 | legacy head HID32 | 0.980 | 1 | 0.9975 | 0.9170 ✅ | 0.2334 ✅ | acc ✗ |
| 3 | HID32 | 0.985 | **0** | **0.9978** | 0.8887 ❌ | 0.1816 ❌ | AM ✗ |
| 4 | HID32 | 0.990 | **0** | **0.9978** | 0.8115 ❌ | 0.1064 ❌ | AM ✗ |
| 5 | HID32 | 0.995 | **0** | **0.9978** | 0.6777 ❌ | 0.0352 ❌ | AM ✗ |
| 6 | hn2 HID32, all-4 mined ×12 | 0.988 | **0** | **0.9978** | 0.8203 ❌ | 0.1191 ❌ | AM ✗ |
| 7 | hn4 **HID128**, all-4 ×12 | 0.990 | **0** | **0.9978** | 0.8584 ❌ | 0.1455 ❌ | AM ✗ |

**Every 0-fire point lands d0.10 ∈ [0.678, 0.858] < 0.90.** Crossing is sharp: 0.9170 (1 fire) →
0.8887 (0 fires). Parity costs ≈ **0.10 absolute d0.10 recall** plus the AM-3 stretch.

Mining sub-results (do not repeat these four):

| retrain | mining | effect on top fire (#23) | aux PJDL fire |
|---|---|---|---|
| 1 | supply+wander ×4 | **none** (2.87→2.90) | 0.9141 |
| 2 | all-4 ×12 | 2.87→2.29 | **0.1973 (collapsed)** |
| 3 | all-4 ×6 | 2.87→2.62 (*worse* than ×12) | 0.2305 |
| 4 | all-4 ×12, HID128 | 2.87→**2.00** (best) | 0.5020 |

Lessons: targeted mining of tone-like families does nothing; broad mining only lowers the fire by
**desensitizing the whole gate** (that *is* the d0.10 cost); capacity carves #23 down but benign
**#214** rises to take its place (whack-a-mole); response is **non-monotonic** in mining strength
⇒ remaining variation is noise-dominated. **This axis is exhausted.**

### 2.3 The diagnosis, and the wrong conclusion I drew (important)

Read-only probe reproduced the readiness benign pool exactly and scored it
(`models/robustness/reports/v6_benign_fire_diagnosis.json`):
- Eval benign class is plain `gen_normal` — **not** a `BENIGN_FAMILIES_V5` member. VRIPPLE and
  `ben_supply` fire **0.0000** at every severity.
- One trace dominates: **benign #23**, logit 2.8673 vs next 1.9475. It is the top fire on **two
  independently trained heads** ⇒ property of the generator, not of a training draw.
- Morphology: strong low-frequency tone, FFT peak bin **31** vs population mean 115, peak ratio 5.21
  (pop p99 5.57) — i.e. it looks like a low-depth AM-CPA carrier.

❌ **I concluded "feature-space collision — benign #23 genuinely sits inside the AM-CPA positive
manifold." THAT WAS WRONG.** An adversarial review falsified it constructively, and I re-ran the
probe myself to confirm. **Never restate the collision claim.** (Contrast: the V5 p-e frontier
*was* a real collision — see memory `v5-pe-frontier-negative-result`. Different situation.)

### 2.4 The falsifying counterexample — the bars ARE reachable on the frozen 88 dims

Fit on **training-side generators only**; `tau` on a **held-out** plain-benign `_base` pool never
used for fitting; measured on eval-side `amcpa_family.gen_amcpa` at B=2048. No eval peeking.
Script: `scratchpad/ceiling_probe3.py` (independently re-run and confirmed).

| score function | tau | benign | **d0.05 (≥0.20)** | **d0.10 (≥0.90)** | d0.18 |
|---|---|---|---|---|---|
| HistGradientBoosting (400 trees) | held-out benign max | **0.0000** | **0.3232** ✅ | **0.9761** ✅ | 0.9980 |
| HGB | held-out benign q0.995 | 0.0059 | 0.6167 ✅ | 0.9976 ✅ | 1.0000 |
| **distilled MLP(64,32) — graftable** | held-out benign q0.995 | 0.0039 | 0.3384 ✅ | 0.9604 ✅ | 1.0000 |
| deployed MLP(32) | any | ~0.004 | ≤0.1816 ❌ | ≤0.8887 ❌ | — |

Specificity is not traded away at the HGB point: `benign_bursts 0.0000 · rounds 0.0000 ·
wander 0.0020 · supply 0.0000 · VRIPPLE sev1.0/2.0 0.0000 · clean known attacks 0.0000`.

**Why the small MLP misses it:** dim **87 `comb_ac`** (PSD-autocorrelation comb =
modulation-sideband-periodicity statistic, `_spectral_extra_features`) has **AUC 0.906 alone**, but
is only usable **conditioned** on the other dims — trees threshold it sharply; a 32-unit single ReLU
layer under band-mixed BCE instead rides `fft1` (0.854) / `fft2` (0.864) / `std` (0.839), whose
benign tails genuinely overlap the low-depth positives. **Caveat that matters:** `comb_ac` *alone*
is useless as a gate — at benign-max threshold it fires on ~100% of benign families and 87–100% of
VRIPPLE. Do not build a `comb_ac` threshold rule.

### 2.5 The approved F1 retrain — RAN, FAILED, kill criterion met

Implemented: **F1a** `--square` (in-graph `[x, x²]` via stock `Multiply`/`Concatenate`, aux width
88→176) · **F1b** `--hid 64 --hid2 32` (`graft_aux` generalized to fold an arbitrary hidden stack) ·
**F1c** `--tail-w 3.0` (6000 extra positives in depth 0.05–0.12) · **F2** `--tau-benign-fp` (tau from
an explicit FP budget on a 7500-sample held-out benign-only pool + Clopper–Pearson CI).

Specificity superb (VRIPPLE all sev 0.0000, `ben_supply` 0.0000, clean attacks 0.0000, general
benign 0.0000). But the FP sweep reproduces **the same frontier, merely shifted**:

| FP budget | tau | AM-5 | **d0.10 (≥0.90)** | **d0.05 (≥0.20)** | readiness fires | acc8 | verdict |
|---|---|---|---|---|---|---|---|
| 0.020 | 2.9853 | 0.0088 | **0.9688** ✅ | **0.3887** ✅ | **7** | 0.9956 | **acc ✗** |
| 0.010 | 4.6601 | 0.0020 | 0.8271 ❌ | 0.0830 ❌ | — | — | AM ✗ |
| 0.005 | 6.6657 | 0.0020 | 0.3271 ❌ | 0.0029 ❌ | — | — | AM ✗ |
| 0.002 | 7.6962 | 0.0020 | 0.0693 ❌ | 0.0010 ❌ | — | — | AM ✗ |
| *det baseline* | 1.9369 | 0.0059 | 0.9570 ✅ | 0.3330 ✅ | 3 | 0.9969 | acc ✗ |

At matched benign control it is only marginally different from the 32-unit head, and it collapses
steeply below a 0.02 budget. **It did not capture the tree ROC.** Nothing promoted.

### 2.6 Hypotheses tested and REJECTED (do not re-test)

- **"Aux should see the LSTM embedding, not raw88."** No. `graft_aux` pools `model.input`, which is
  the 88-vector tiled 100×; `raw88` is a **lossless** view of the model's entire input (`lstm_emb`
  is strictly *lossy* w.r.t. it). Corollary for the paper: **no in-graph architecture change can add
  information beyond the 88 dims.**
- **"The folded z-scoring is buggy."** No — the fold in `trainer.py` is exact (`b1` correctly uses
  the pre-division `W1`).
- **"Training band (0.05,0.30) is mismatched to bars at 0.05/0.10."** Refuted empirically: retraining
  on (0.05,0.12) gave d0.10 0.847 at 0 fires vs 0.852 for the wide band.
- **"Scalar logit + single global tau is the constraint."** No — HGB is also a scalar score; tau only
  slides along a fixed ROC and cannot move it.
- **"A feature-contract change is needed."** No — the axis is already in the contract as `comb_ac`
  (dim 87). See I6 for the cost of pretending otherwise.

---

## 3. Bottom line, stated precisely

Two claims, kept separate because they are easy to conflate:

1. ✅ **A rule clearing all three bars provably exists on the frozen 88-dim features** (HGB trees,
   tau on held-out benign, independently re-run — §2.4).
2. ❌ **No graftable dense head we trained realizes it** — not with quadratic expansion, a second
   hidden layer, tail weighting, capacity, or mining.

The gap between *demonstrated-achievable* and *realized-in-a-graftable-head* is **OPEN**. That is
weaker than "solved" and stronger than "feature-space collision". State it exactly this way in the
paper.

**Honesty reframe (keep in every write-up):** this is a **synthetic** benign-specificity polish worth
3 traces in 3200. On **real silicon** v6's domain-matched benign FP was **0.94%**, *lower* than v5's
1.09%, and in bag-mode — the deployed decision mode — both score **1.000**. **This is not a
real-world defect.**

---

## 4. Traps and environment gotchas — each one cost time once

| Trap | Rule |
|---|---|
| `a.ptp(-1)` → `AttributeError` | numpy 2.0 removed `ndarray.ptp`. Use `np.ptp(raw, axis=-1)`. |
| `ValueError: expected shape=(None,100,88), found (32,88)` | The grafted model is **sequence-input**. Never call `model.predict(F)` on raw 88-dim features — route through the deployed path: `Predictor(cand).distribution(F)["probs"]`. |
| Probe hardcoding `Dense(32)` | Infer capacity from the checkpoint: `hid = int(ck["w0"].shape[1])`. |
| PowerShell `2>$null` swallowed tracebacks | Redirect stderr to a **file** and filter TF noise; don't blind yourself. |
| **Screening a candidate clobbers deployment** | `calib` overwrites **6 deployed artifacts**. Use a backup + EXIT trap — and **NEVER pair `&` with `run_in_background`** (kills the trap silently). See memory `feedback-calib-clobbers-deployed-h5`. |
| Comparing two builds that "should" match | Until P1's fix, they never did. Always confirm `tf.keras.utils.set_random_seed(SEED)` is in the path before drawing any conclusion from a build-to-build delta. |
| Reading `TAU_Q` as an FP budget | It is not (P2). Use `--tau-benign-fp`. |
| Declaring a tail-rate change from 400 traces | Under-powered (P3). B ≥ 4096 + Clopper–Pearson. |
| Believing my own root-cause story | §2.3. Demand a **constructive counterexample** before calling any frontier fundamental. |

---

## 5. Where to start next — the planned approach

**Nothing here is authorized yet. Do not start without an explicit user go.**

### 5.1 Decision the user still owns

| Option | What it means |
|---|---|
| **A. Keep v6 as-is** (default, recommended) | Max-coverage endpoint; the 3-trace synthetic deficit does not reproduce on silicon. Zero work, zero risk. |
| **B. Take parity now** | Adopt `models/trained/_v6_hn4_t990.h5`: 0.9978 / 0.9975, 0 fires, all AM-CPA *blockers* still pass (AM-2 0.8584 ≥ 0.50); forfeits AM-3 and the 0.90 floor. Would still need the full gauntlet + real-silicon. |
| **C. One more retrain — the tail-focused objective** (§5.2) | The single untried lever with a real mechanism behind it. |
| **D. Greenlight Workstream B** (§5.3) | Live-runtime cutover. Contains a *real*, silicon-visible gap; arguably higher value than C. |
| **E. Attack the real ceiling** | 0.9978 is the frozen v5 CNN. Beating it needs a better base — `EP2_G3_CLOSURE_PROMPT.md`, a v7-scale program. |

### 5.2 If C — the tail-focused-objective retrain (design, ready to execute)

Mechanism hypothesis (untested, stated as a hypothesis): **the loss, not the architecture, is the
binding constraint.** Three concrete reasons, each independently actionable:

1. **BCE optimizes average separation, not extreme-tail ordering.** The bar is a threshold at
   benign-q0.998; nothing in band-mixed BCE cares about the ordering of the top 0.2% of benign vs the
   low-depth positives. → Replace with a **rank/tail objective**: pairwise ranking loss over
   (low-depth positive, high-scoring benign) pairs, or a soft partial-AUC / precision-at-fixed-FPR
   surrogate restricted to the top benign quantile.
2. **EarlyStopping monitors GLOBAL val AUC** — structurally blind to the low-depth tail the bars
   measure, so it can stop on an epoch that is worse where it counts. → Monitor a **custom metric:
   d0.10 flag rate at held-out-benign-q0.998**, computed on validation each epoch.
3. **Distillation was never done properly on the real build path.** §2.4's distilled MLP(64,32) —
   which *clears every bar* — was fit with `MLPRegressor` on the tree score. The build path never
   tried it. → **Tail-weighted distillation:** fit HGB training-side, then regress the aux head onto
   `hgb.decision_function`, weighting samples by proximity to the operating threshold. This is the
   most direct route, because the target is a score function already proven to work.

Also test, cheaply, before anything else: **`--square` may be HURTING.** Heavy-tailed squared
features degrade the *shared* z-scoring. Run one ablation of the F1 config with and without
`--square` at matched FP budget — it is one training run and it either removes a confound or
recovers ~free headroom.

Order of execution: (a) `--square` ablation → (b) fix the EarlyStopping monitor → (c) tail-weighted
distillation from HGB → (d) rank loss only if (c) falls short.

**Promotion criteria (unchanged, on the real build path, not a probe):** readiness benign UNKNOWN = 0
**and** d0.10 ≥ 0.90 **and** AM-3 ≥ 0.20 **and** AM-5 ≤ 0.02 **and** VRIPPLE/benign-family aux fire
≤ 0.01 → then **full gauntlet + real-silicon**, then **user sign-off**.

**Kill:** if tail-weighted distillation from a proven-good tree score still cannot reach d0.10 ≥ 0.90
at 0 fires, the head class is genuinely the limit — stop permanently and publish §3 as the result.

**Watch (most likely gauntlet failure):** at the HGB/tree operating point **aux PJDL fire falls to
~0.001** (v6: ~0.90). PJDL is closed by the frozen v5 CNN and the graft is an OR, so G10/G12 *should*
survive — but **measure it with `run_gauntlet.ps1`**, never assume.

### 5.3 If D — Workstream B (live-runtime cutover), deferred

Not started. The concrete, real-silicon-visible item: **the `AffineFrontEnd` was NOT in the path** in
`vlsi/reports/v5rs_realsilicon_zerotrust_ai_v6.json`, so the **RAW regime still shows FP 1.0 /
all→UNKNOWN** (Workstream B item 5). That is an actual deployment gap, unlike the 3 synthetic traces.

### 5.4 Real-silicon status (asked and answered)

**Yes — v6 was validated on Nexys A7-50T on 2026-07-21**
(`vlsi/reports/v5rs_realsilicon_zerotrust_ai_v6.json`): domain-matched benign FP 0.94%, DPA
any-attack recall 0.9953 + campaign detected, switching-stress FP 0.0, bag-mode NO_ATTACK 1.000.
Caveat: RAW regime as in §5.3. **No session candidate was real-silicon tested** — none passed the gate.

---

## 6. Code state and artifact map

**Tracked files modified this session (uncommitted, local only):**

- `models/robustness/v6_build/build_v6_raw88.py`
  - `tf.keras.utils.set_random_seed(SEED)` determinism fix (P1)
  - backward-compatible CLI: `--tau-q --out --aux-ckpt --hard-neg --hard-neg-mult --hid --hid2
    --square --tail-w --tau-benign-fp`
  - `LOW_BAND=(0.05,0.12)`, `AUX_DIM = 176 if SQUARE else 88`, `_cp_interval()` (Clopper–Pearson),
    held-out benign calibration pool saved into the ckpt as `cal_pool`
  - **defaults preserve the original pool composition exactly**; `--aux-ckpt` makes TAU_Q sweeps free
    of retraining (use it — retrains are the expensive part)
- `models/training_v2/trainer.py` — `graft_aux(..., square_expand=False)`: optional in-graph
  `[x, x²]`, and generalized folding of an **arbitrary hidden stack** (`aux_hidden`, `aux_hidden2`,
  …), frozen-layer list extended accordingly. **Default path unchanged / byte-identical.**

**Artifacts (untracked):** `models/trained/_v6_{det,hn1..hn4,tau*}.h5` + `_v6_auxhead_*.npz` ·
`models/robustness/reports/deployment_readiness_v6*.json` · `.../amcpa_gate_v6*.json` ·
`.../v6_benign_fire_diagnosis.json` · probe scripts in the session scratchpad
(`ceiling_probe*.py`, `diag_fires.py`, `probe_head.py`) — **`ceiling_probe3.py` is the decisive one;
copy it somewhere durable before the scratchpad is cleaned.**

**Final md5 guard (verified):** v5 `.h5` `ED267812…` · v5 `.tflite` `FAF9E423…` ·
`zerotrust_ai_v6.h5` `9379447D…` — all unchanged.

---

## 7. Option C — EXECUTED 2026-08-01. The kill. (`AUX_TAIL_OBJECTIVE_RESULT.md`)

All four steps §5.2 designed were run: (a) `--square` ablation, (b) tail-aware early stopping,
(c) tail-weighted distillation from HGB, (d) partial-AUC rank loss. Nothing promoted, five md5s
unchanged, 609/609.

### 7.1 The correction that has to be read first

**§2 and §2.5's tables compare heads at matched HELD-OUT TRAINING-SIDE benign FP. The bars are
not on that axis.** `AM-5` and the readiness fires are measured on the **eval** benign control
(`gen_amcpa(depth=0.0)` = the plain `gen_normal` substrate, no benign families). The two
populations rank heads differently and the mapping is head-specific — deployed v6 sits at
held-out 0.0360 / eval 0.0055 (6.5×), the distilled head at 0.0200 / 0.0079 (2.5×). Read at
matched held-out FP, the distilled head appears to beat deployed on d0.10 0.3374 → 0.9683. **That
gain does not exist.** On the eval-benign axis they are the same curve.

Corollary, and P2 quantified at last: **the deployed gate's real benign FP budget is 0.03600
[0.03190, 0.04047]**, not the 0.02 its `TAU_Q=0.980` reads as.

### 7.2 The teacher, measured on the students' axis — §2.4 REPRODUCED and strengthened

HGB(400) refitted on the build script's own pool (`probes/teacher_frontier.py`), read out against
the eval benign control:

| eval benign | teacher d0.05 | teacher d0.10 | best dense d0.05 | best dense d0.10 |
|---|---|---|---|---|
| 0.0099 | **0.6538** | 0.9990 | 0.4331 | 0.9766 |
| 0.0054 | **0.5532** | 0.9980 | 0.3706 | 0.9688 |
| 0.0000 | **0.2231** | **0.9531** | 0.0586 | 0.6729 |

**At zero eval-benign the tree clears the 0.90 kill floor AND the AM-3 stretch simultaneously.**
The dense heads close **16.6% / 12.4% / 8.7%** of that gap — and the gap *widens* toward the
operating point, which is the opposite of a loss-limited signature.

### 7.3 The results, one line each

- **(a) `--square` is a NULL**, not a harm. §5.2's suspicion is not supported; within ±0.02 of the
  square version everywhere. Confound removed — stop suspecting it.
- **(b) the tail early-stop monitor is too noisy to steer on** — peaked at epoch 0 and restored an
  essentially untrained head. Do not reuse as a training monitor.
- **(c) distillation transferred nothing** of the tail ordering. It also did *not* inherit the
  teacher's PJDL collapse (0.9551 vs 0.2266), i.e. it learned a different function, not a
  compressed one.
- **(d) the rank loss is the only real gain and it is small**: +0.026–0.044 d0.05 at eval benign
  0.005–0.020 (~2σ), zero at the tight end.

### 7.4 The parity result — first ever, and the frontier still did not move

`T3d_rankloss`: **acc8 0.9978, NO_ATTACK 0.9975, 0 benign UNKNOWN fires** — the v5 ceiling
exactly, and the first candidate to reach it while passing every AM-CPA blocker. **d0.10 = 0.8652
< 0.90**, AM-3 0.1094 < 0.20 ⇒ fails promotion. That 0-fire point is inside the old [0.678,
0.8887] band and ~1.1σ from its best member. **Parity costs the same coverage it always did.**

### 7.5 New watch, now MEASURED rather than assumed

§5.2's "watch" was right: at the tree operating point **aux PJDL fire collapses** — 0.2266 at eval
benign 0.0054, 0.0215 at 0.0000 (deployed v6: ~0.87). **So the teacher is not promotable as-is
either.** Any future attempt to realize the tree ROC must carry PJDL as a first-class bar.

### 7.6 New trap

`deployment_readiness` writes `readiness_{confusion,robustness,threshold}.png` **by default**, and
those three are **tracked** files depicting the DEPLOYED model. Running it on a candidate silently
overwrites them. `git checkout --` them afterwards, or pass `--plot-prefix`.

### 7.7 Where §3.1 stands now

The aux-head lead is **closed**. What remains under §3.1 is `_v5i16b_g3fz_ep2` (a *base-model*
fine-tune, not an aux head) and "attack the real ceiling" (v7-scale). Option C must not be
re-opened.

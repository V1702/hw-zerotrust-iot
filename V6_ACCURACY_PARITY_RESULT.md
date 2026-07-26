# V6 Accuracy Parity (Workstream A) — RESULT: NEGATIVE (frontier tradeoff)

> **Status: STOPPED at the kill criterion. Nothing promoted. Awaiting user operating-point decision.**
> Executed per `V6_ACCURACY_PARITY_PLAN.md` Workstream A. Retrain budget 4/4 used.
> Deployed artifacts untouched — v5 `.h5` `ed267812…`, v5 `.tflite` `faf9e423…`,
> `zerotrust_ai_v6.h5` `9379447d…` all unchanged. LOCAL ONLY, no push.
>
> **Resuming this work? Read `V6_AUX_GATE_LEDGER.md` first** — it carries the full attempt ledger,
> the rejected hypotheses, the environment traps, and the planned next approach. This file is the
> formal result; that one is the operational memory.

---

## Verdict (AMENDED 2026-07-23 after adversarial review — see §3)

**Within the plan's authorized levers, accuracy parity is never simultaneously achievable with the
AM-CPA no-regression floor.** Every operating point that eliminates the benign→UNKNOWN aux fires
(reaching clean acc 0.9978 / NO_ATTACK recall 0.9975) lands depth-0.10 flag rate in
**[0.678, 0.858]** — all below the user-set **0.90** kill floor — and fails the **AM-3** stretch
bar. Conversely every point holding depth-0.10 ≥ 0.90 retains ≥ 1 benign fire.

**But the cause is NOT a feature-space collision.** An adversarial review falsified that reading
with a constructive counterexample (§3): on the *same frozen 88-dim features*, a stronger score
function clears all three bars at once. The frontier documented in §2 is a **hypothesis-class limit
of the 32-unit single-hidden-layer aux MLP**, not a property of the feature set. The deployed gate
operates roughly **0.09–0.11 absolute depth-0.10 recall inside the achievable ROC of its own
feature set.** That is a stronger and more useful result than the original negative claim — and it
means one further, well-targeted retrain is warranted before accepting any frontier.

---

## 1. A finding that invalidates the plan's premise: the v6 build was not deterministic

`build_v6_raw88.py` fed `SEED` **only** to numpy's `default_rng` (pool generation + the train/val
permutation). Keras `Dense` initialization and the fit-time shuffle draw from **TF's global RNG,
which the script never seeded.** Every run therefore produced a different aux head.

Measured effect of this alone, from identical code and seeds:

| build | benign→UNKNOWN fires | clean acc8 | NO_ATTACK recall | depth-0.10 |
|---|---|---|---|---|
| promoted v6 (`deployment_readiness_v6raw88sg.json`) | 3 | 0.9969 | 0.9900 | 0.965 |
| rebuild from the on-disk aux ckpt | **1** | 0.9975 | 0.9950 | 0.9170 |

So the plan's "eliminate exactly 3 benign fires" premise described **one draw of a random
variable** (observed range 1–3), not a fixed defect.

**Fixed** (`models/robustness/v6_build/build_v6_raw88.py`): `tf.keras.utils.set_random_seed(SEED)`
at the top of `train_aux()`. Verified by two independent full retrains producing **bit-identical**
weights (`max |Δw| = 0.0`). The deterministic rebuild then reproduces the promoted v6 **exactly**
(row 0 = `[396,0,0,1,0,0,0,0,3]`, acc 0.9969, NO_ATTACK 0.9900, depth-0.10 0.9570 vs published
0.965), which re-anchors the whole study. All numbers below are from reproducible builds.

---

## 2. The benign-FP vs AM-CPA-coverage frontier

Bars: depth-0.10 ≥ **0.90** (user no-regression floor / kill line) · AM-3 = depth-0.05 ≥ 0.20
(stretch, required for promotion per plan) · AM-5 benign floor ≤ 0.02 · acc8 ≥ 0.9978 ·
NO_ATTACK ≥ 0.9975.

| # | Config | TAU_Q | tau | benign fires | acc8 | NO_ATTACK | depth-0.18 | **depth-0.10** | **AM-3 (0.05)** | AM-5 | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **det baseline** HID32, no mining | 0.980 | 1.9369 | 3 | 0.9969 | 0.9900 | 1.0000 | **0.9570** ✅ | 0.3330 ✅ | 0.0059 | acc ✗ |
| 2 | legacy head HID32 | 0.980 | 1.7552 | 1 | 0.9975 | 0.9950 | 1.0000 | **0.9170** ✅ | 0.2334 ✅ | 0.0049 | acc ✗ |
| 3 | legacy head HID32 | 0.985 | 1.9489 | **0** | **0.9978** | **0.9975** | 1.0000 | **0.8887** ❌ | 0.1816 ❌ | 0.0029 | AM ✗ |
| 4 | legacy head HID32 | 0.990 | 2.3328 | **0** | **0.9978** | **0.9975** | 1.0000 | **0.8115** ❌ | 0.1064 ❌ | 0.0029 | AM ✗ |
| 5 | legacy head HID32 | 0.995 | 2.9223 | **0** | **0.9978** | **0.9975** | 0.9990 | **0.6777** ❌ | 0.0352 ❌ | 0.0020 | AM ✗ |
| 6 | **hn2** HID32, all-4 ×12 | 0.988 | 2.3578 | **0** | **0.9978** | **0.9975** | 0.9902 | **0.8203** ❌ | 0.1191 ❌ | 0.0029 | AM ✗ |
| 7 | **hn4** HID128, all-4 ×12 | 0.990 | 2.2159 | **0** | **0.9978** | **0.9975** | 0.9980 | **0.8584** ❌ | 0.1455 ❌ | 0.0039 | AM ✗ |

**No row satisfies both targets.** The frontier is sharp: the crossing sits between depth-0.10
0.9170 (1 fire) and 0.8887 (0 fires) — parity costs roughly **0.10 absolute depth-0.10 recall**
plus the AM-3 stretch.

Best endpoints:
- **Max AM-CPA coverage** — row 1 (current v6): depth-0.10 0.9570, AM-3 0.3330 PASS, cost = 3 benign fires (acc 0.9969).
- **Max accuracy** — row 7 (hn4@0.990): full parity 0.9978 / 0.9975 with 0 fires, cost = depth-0.10 0.8584, AM-3 fail.

Note rows 6–7: AM-6@0.80 and @1.20 fall to **exactly** the v5 baseline (0.7637 / 0.9062) — at the
parity operating point the aux gate has stopped contributing at high depths and the model is
riding the frozen v5 CNN there.

---

## 3. Root cause — CORRECTED: a head-class limit, not a feature-space collision

> **This section was rewritten after adversarial review. The original claim — "benign #23 genuinely
> sits inside the AM-CPA positive manifold in the 88-dim feature space" — is FALSIFIED. It is
> retained below only as the (still valid) observational evidence about the 32-unit head.**

### 3.0 The falsifying counterexample

Fit on **training-side generators only** (`D.fam_amcpa`, `D.build_feature_pool`), `tau` calibrated
on a **held-out** plain-benign pool (`_base`, the `gen_normal` substrate — never used for fitting),
measured on the **eval-side** `amcpa_family.gen_amcpa` at B=2048. No eval peeking, no metric or bar
touched. Independently re-run and confirmed:

| score function | tau calibration | benign control | **d0.05 (AM-3 ≥ 0.20)** | **d0.10 (≥ 0.90)** | d0.18 |
|---|---|---|---|---|---|
| HistGradientBoosting (400 trees) | held-out benign max | **0.0000** | **0.3232** ✅ | **0.9761** ✅ | 0.9980 |
| HGB | held-out benign q0.995 | 0.0059 | 0.6167 ✅ | 0.9976 ✅ | 1.0000 |
| **distilled MLP(64,32) — graftable** | held-out benign q0.995 | 0.0039 | 0.3384 ✅ | 0.9604 ✅ | 1.0000 |
| deployed MLP(32) (§2 rows) | any | ~0.004 | ≤ 0.1816 ❌ | ≤ 0.8887 ❌ | — |

Specificity is *not* being traded away to buy this — at the HGB benign-max point:
`benign_bursts 0.0000 · benign_rounds 0.0000 · benign_wander 0.0020 · benign_supply 0.0000 ·
VRIPPLE sev1.0 0.0000 · VRIPPLE sev2.0 0.0000 · clean known attacks 0.0000`.

**So a rule satisfying all three bars simultaneously exists on the frozen 88-dim descriptor.** The
§2 frontier is therefore a limit of the *aux head class*, not of the features.

### 3.1 Why the small MLP misses it

The single most discriminative descriptor vs depth-0.10 is **dim 87 `comb_ac`**
(`generate_dataset.py` `_spectral_extra_features`) at **AUC 0.906** — the PSD-autocorrelation comb
score, i.e. a modulation-sideband-periodicity statistic (the eval envelope puts sidebands every
~16 rfft bins, inside its `lags = arange(2,40)` scan). Trees threshold `comb_ac` sharply
*conditioned on* the other descriptors; the 32-unit ReLU head under band-mixed BCE instead rides
the smooth energy descriptors (`fft1` 0.854, `fft2` 0.864, `std` 0.839), whose benign tails
genuinely overlap the low-depth positives.

Important caveat against over-rotating: `comb_ac` **alone** is unusable as a gate — at the
benign-max threshold it fires on ~100% of `benign_bursts/rounds/wander/supply` and 87–100% of
VRIPPLE. It only works *conditioned* on the other 87 dims, which is exactly the conditioning a
deeper/expanded head can represent and a 32-unit single layer cannot.

### 3.2 Statistical-power correction to the plan's target

The "3 benign fires" target is under-powered. AM-5 measures the same benign population at B=1024
and reports 0.0059–0.0098, i.e. a true fire rate p ≈ 0.004–0.010. On 400 traces, 3 vs 0 is ~1.5σ;
even the *current* v6 has ≈13% probability of showing 0/400 on a redraw. The quantity is a **tail
rate**, not "one outlier trace". Future measurement should use B ≥ 4096 with a Clopper–Pearson
interval. (Combined with §1, the 4-retrain budget was spent chasing an effect comparable to its own
observation noise.)

### 3.3 A separate defect found in review: the tau_pool is not a benign FP budget

`build_v6_raw88.py` sets `tau_pool = [Fbn, Fbn_clean, Fcc]` = 3000 + 3000 + **8000**, so **57% of
the pool the "0.980 quantile" is read off is clean-carrier near-positives**, not benign. `TAU_Q` is
therefore not the benign false-positive budget it reads as. This does not move the §2 frontier
(tau only slides along a fixed ROC) but it must be fixed before the write-up: calibrate tau on a
held-out benign-only pool against an explicit FP budget with a confidence interval.

### 3.4 Hypotheses tested and rejected as causes

- **Aux sees `raw88` rather than the LSTM sequence — not a limitation.** `graft_aux` pools
  `model.input`, which is the 88-vector tiled 100×; `raw88` is a *lossless* view of the model's
  entire input (`lstm_emb` is strictly lossy w.r.t. it). Corollary worth stating in the paper: no
  in-graph architecture change can add information beyond the 88 dims.
- **Folded z-scoring — clean.** The fold in `trainer.py` is exact (`b1` correctly uses the
  pre-division `W1`).
- **Training band `BAND=(0.05,0.30)` mismatched to bars at 0.05/0.10 — empirically refuted.**
  Retraining on a low band (0.05,0.12) gave d0.10 = 0.847 at 0 fires vs 0.852 for the wide band.
- **Scalar logit + single global tau — not the constraint.** HGB is also a scalar score; tau only
  slides along the ROC and cannot move it.

### 3.5 Original observational evidence (still valid, reinterpreted)

A read-only probe reproduced the `deployment_readiness` benign pool exactly
(`rng=default_rng(EVAL_SEED)`, `gen_normal` drawn first) and scored it with the aux head
(`models/robustness/reports/v6_benign_fire_diagnosis.json`).

- The fires are **not** attributable to a named `BENIGN_FAMILIES_V5` member. The eval benign class
  is plain `gen_normal`; VRIPPLE and `ben_supply` fire at **0.0000** at every severity.
- One trace dominates: **benign #23**, aux logit **2.8673** vs next-highest 1.9475 — a long-tail
  outlier, not a cluster.
- **#23 is the top benign fire on two independently trained heads** (legacy and deterministic), so
  it is a property of the benign generator, not of a training draw.
- Its morphology: an unusually strong low-frequency spectral tone (peak bin **31** vs population
  mean 115; spectral peak ratio 5.21, near the population p99 of 5.57). **That is what a low-depth
  AM-CPA carrier looks like.** The gate is not malfunctioning — the trace genuinely sits inside the
  AM-CPA positive manifold in the 88-dim feature space.

Consequences observed across all four retrains (Lever 2, budget 4/4):

| retrain | config | effect on #23 | aux PJDL sensitivity | TAU_Q needed to clear all fires |
|---|---|---|---|---|
| 1 | supply+wander ×4 | **none** (2.87 → 2.90) | 0.9141 | > 0.9956 |
| 2 | all-4 ×12 | 2.87 → **2.29** | 0.1973 (collapsed) | > 0.9866 |
| 3 | all-4 ×6 | 2.87 → 2.62 (worse than #2) | 0.2305 | > 0.9927 |
| 4 | all-4 ×12, **HID 128** | 2.87 → **2.00** (best) | 0.5020 (capacity recovers some) | > 0.9889 |

Three signatures — originally read as proof of a collision, correctly read as evidence that the
32-unit head has no representational room left to separate the two populations:
1. **Targeted mining does not work** — mining the tone-like families (retrain 1) left #23 exactly where it was.
2. **Broad mining trades globally, not locally** — it lowers #23 only by desensitizing the whole gate (aux PJDL 0.90 → 0.20), which is precisely what costs depth-0.10.
3. **Whack-a-mole** — added capacity (HID 128) did carve #23 down to 1.997, but benign **#214** rose to 2.144 and took its place. Suppressing one collision surfaces the next.

Response was also non-monotonic in mining strength (retrain 3 worse than both 2 and 4), i.e. the
remaining variation is noise-dominated — further tuning along this axis is not indicated.

---

## 4. Honesty reframe (per plan)

This is a **synthetic** benign-specificity polish, and the gap is 3 traces in 3200. On **real
silicon** v6's domain-matched benign FP was **0.94%**, *lower* than v5's 1.09%
(`vlsi/reports/v5rs_realsilicon_zerotrust_ai_v6.json`), and in bag-mode — the deployed decision
mode — both v5 and v6 score **1.000**. **This is not a real-world defect.** The frontier above is
the honest deliverable; there is no operating point that buys the synthetic 3 traces for free, and
the coverage it would cost (depth-0.10 AM-CPA recall) is the capability v6 exists to provide.

Scope note: the full gauntlet (`run_gauntlet.ps1`), the real-silicon recheck, and Step A6 were
**not** run — Step A4 applies only to a candidate that clears A2/A3, and none did. No eval-side
generator, metric, or bar was modified at any point.

---

## 5. Recommendation (AMENDED — user decision, no self-promotion)

**Do not promote anything yet; keep `zerotrust_ai_v6` deployed as-is.** But do **not** accept §2 as
a final negative result either — §3.0 shows the bars are reachable on the current features.

**Recommended: spend one targeted retrain on a stronger graftable aux head.** The distilled
MLP(64,32) row in §3.0 already clears every bar, and it is a shape `graft_aux` can fold, so this
is a contained change with no feature-contract or base-model impact:
- **F1a — in-graph nonlinear expansion:** feed the aux head `[x, x²]` (stock `Multiply`/`Concatenate`
  on `aux_raw88`) for tree-like sharpness at zero cost to the contract or TFLite path.
- **F1b — second hidden layer** in `graft_aux` (~10 lines, stock layers, StopGradient placement
  unchanged).
- **F1c — tail-weighted objective:** weight positives in depth 0.05–0.12 and near-threshold
  negatives; plain band-mixed BCE is dominated by easy d≈0.25 positives.
- **F2 — recalibrate tau** on a held-out benign-only pool against an explicit FP budget (§3.3).
  Free, no retrain, and correct regardless of the above.

**Promotion criteria (on the real build path, not the probe):** readiness benign UNKNOWN = 0 **and**
d0.10 ≥ 0.90 **and** AM-3 ≥ 0.20 **and** AM-5 ≤ 0.02 **and** VRIPPLE/benign-family aux fire ≤ 0.01;
then full gauntlet + real-silicon.
**Kill:** if a dense head still cannot beat d0.10 = 0.90 at 0 fires after this retrain, stop and
report it as a *head-class limit with the tree ROC as the documented gap* — never as a
feature-space collision.
**Watch:** at the HGB operating point aux PJDL fire fell to ~0.001 (vs ~0.90 for current v6). PJDL
was closed by the frozen v5 CNN and the graft is an OR, so G10/12 should survive — but this is the
single most likely gauntlet failure and must be **measured** by `run_gauntlet.ps1`, not assumed.

Other operating points, if you prefer not to spend the retrain:
- **Take parity now** → hn4@0.990 (`models/trained/_v6_hn4_t990.h5`): 0.9978 / 0.9975, 0 benign
  fires, all AM-CPA *blockers* still pass (AM-2 0.8584 ≥ 0.50); forfeits the AM-3 stretch and the
  0.90 floor. Would still need the full gauntlet + real-silicon.
- **Attack the real ceiling** → the 0.9978 cap is the frozen v5 CNN. Beating it needs a better base
  (`EP2_G3_CLOSURE_PROMPT.md`), not the aux gate.

**Feature-contract change is NOT needed.** Adding a modulation-index / phase-coherence descriptor
would be scientifically legitimate, but it breaks the (100,88) contract ⇒ retrain the frozen v5
base ⇒ re-run 10 gates + 12 PJDL + real-silicon + tflite, and `core/sidechannel/feature_extractor.py`
is hardcoded `POWER_DIM = 80`. That is a v7 program. Unnecessary here: the axis is already in the
contract as `comb_ac` (dim 87) — see §3.1.

---

## 6. The approved F1 retrain — EXECUTED, did NOT clear the bars (kill criterion met)

User approved one targeted retrain of a stronger **graftable** aux head. Implemented and run:
- **F1a** `--square`: in-graph `[x, x²]` via stock `Multiply`/`Concatenate` in `graft_aux`
  (aux width 88 → 176; feature contract, base model and TFLite path untouched).
- **F1b** `--hid 64 --hid2 32`: second hidden layer; `graft_aux` generalized to fold an arbitrary
  hidden stack (`aux_hidden`, `aux_hidden2`, …). A 2-layer head still grafts byte-identically.
- **F1c** `--tail-w 3.0`: 6000 extra positives in depth band (0.05, 0.12) at 3× sample weight.
- **F2** `--tau-benign-fp`: tau from an explicit FP budget on a **held-out benign-only** pool
  (7500 = `_base`/`gen_normal` substrate + benign families, seed `SEED+90001`, never used for
  fitting), reported with a Clopper–Pearson 95% interval.

Specificity of the new head is excellent — VRIPPLE (all severities) 0.0000, `ben_supply` 0.0000,
clean known attacks 0.0000, general benign 0.0000. But the FP-budget sweep (free, one training run)
reproduces **the same frontier shape, merely shifted**:

| FP budget | tau | AM-5 benign | **d0.10 (≥0.90)** | **d0.05 (AM-3 ≥0.20)** | readiness benign fires | acc8 | verdict |
|---|---|---|---|---|---|---|---|
| 0.020 | 2.9853 | 0.0088 | **0.9688** ✅ | **0.3887** ✅ | **7** | 0.9956 | **acc ✗** |
| 0.010 | 4.6601 | 0.0020 | 0.8271 ❌ | 0.0830 ❌ | — | — | AM ✗ |
| 0.005 | 6.6657 | 0.0020 | 0.3271 ❌ | 0.0029 ❌ | — | — | AM ✗ |
| 0.002 | 7.6962 | 0.0020 | 0.0693 ❌ | 0.0010 ❌ | — | — | AM ✗ |
| *(det baseline, for reference)* | 1.9369 | 0.0059 | 0.9570 ✅ | 0.3330 ✅ | 3 | 0.9969 | acc ✗ |

At matched benign control the F1 head is only marginally different from the deployed 32-unit head
(AM-5 0.0088 → d0.10 0.9688 vs AM-5 0.0059 → d0.10 0.9570), and it collapses steeply below a
0.02 budget (d0.10 0.969 → 0.827 → 0.327 → 0.069). **It did not capture the tree ROC.**

**Honest statement of where this leaves us.** §3.0 stands: a rule clearing all three bars provably
exists on the frozen 88-dim features (HGB trees, tau on held-out benign, independently re-run). What
this retrain shows is that **a graftable dense head trained directly with band-mixed BCE does not
realize it** — even with quadratic expansion, a second layer and tail weighting. The gap between
*demonstrated-achievable* (trees) and *realized-in-a-graftable-head* remains **open**. Per the
agreed kill criterion, stopping here rather than tuning further.

Plausible remaining causes, for whoever picks this up (untested, do not assume): the `x²` block may
be hurting rather than helping (heavy-tailed squared features degrade the shared z-scoring);
EarlyStopping monitors **global** val AUC, which is insensitive to the low-depth tail the bars
measure; and BCE on a band-mixed pool optimizes average separation, not the extreme-tail ordering
that a threshold at benign-q0.998 actually depends on. A rank/tail-focused objective (or a properly
tail-weighted distillation from the tree score) is the untried lever.

## 7. Evidence artifacts

| Artifact | Contents |
|---|---|
| `models/robustness/reports/deployment_readiness_v6det.json` | deterministic baseline (row 1) |
| `models/robustness/reports/deployment_readiness_v6base.json` | legacy-head baseline (row 2) |
| `models/robustness/reports/deployment_readiness_v6tau0.{985,990,995}.json` | rows 3–5 |
| `models/robustness/reports/deployment_readiness_v6hn2t988.json` | row 6 |
| `models/robustness/reports/deployment_readiness_v6hn4t990.json` | row 7 |
| `models/robustness/reports/amcpa_gate_v6{det,base,tau0.985,tau0.990,tau0.995,hn2t988,hn4t990}.json` | AM-CPA gate per row |
| `models/robustness/reports/v6_benign_fire_diagnosis.json` | §3 diagnosis (fire indices, logits, margins, morphology) |
| `models/trained/_v6_{det,hn1..hn4,tau*}.h5` + `_v6_auxhead_*.npz` | candidates + reusable aux checkpoints (untracked) |

Probe scripts preserved at `models/robustness/v6_build/probes/` (see its `README.md`);
`ceiling_probe3.py` is the §3.0 counterexample.

Code changes (two tracked files):
- `models/robustness/v6_build/build_v6_raw88.py` — `tf.keras.utils.set_random_seed(SEED)`
  determinism fix; backward-compatible CLI (`--tau-q --out --aux-ckpt --hard-neg --hard-neg-mult
  --hid --hid2 --square --tail-w --tau-benign-fp`); `LOW_BAND`, `AUX_DIM`, Clopper–Pearson
  `_cp_interval()`, held-out benign calibration pool stored in the ckpt as `cal_pool`. Defaults
  preserve the original pool composition exactly; `--aux-ckpt` makes TAU_Q sweeps free of retraining.
- `models/training_v2/trainer.py` — `graft_aux(..., square_expand=False)`: optional in-graph
  `[x, x²]` and generalized folding of an arbitrary hidden stack (`aux_hidden`, `aux_hidden2`, …).
  Default path unchanged.

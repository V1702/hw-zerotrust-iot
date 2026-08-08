# V7 PROGRAM — SCOPING, COST, AND GO/NO-GO

Opened and closed 2026-08-08 in one session, against FUTURE_WORK §3. **PLANNING AND
MEASUREMENT ONLY — no v7 was trained.** The only training that ran this session was the V1
timing harness: throwaway, random data, scratchpad model dir, never saved, five md5s
unchanged before and after.

**RECOMMENDATION: NO-GO.** §3 closes on the merits and the order hands to the batched
promotion. The reasoning is §6; the mechanism worth re-opening *if* the user overrules is
M1 (§2), pre-costed at ~4 h and held as an option, not started.

**All cohorts referenced here are SYNTHETIC** unless a number is explicitly labelled REAL.

---

## 0. The premise check — one of the three attributions does not hold

The session was asked to verify, not assume, that three closed findings were each
attributed to the **frozen v5 CNN base** rather than to the **aux gate**. Checked against
each finding's own evidence file:

| # | finding | attributed to base? | supported? |
|---|---|---|---|
| 1 | the **0.9978 acc8 ceiling** | yes | ✅ **SUPPORTED, structurally.** `V6_AUX_GATE_LEDGER.md` §1: v6 is frozen-v5 + an **OR**-term aux gate that routes to UNKNOWN, so it can only ever *subtract* from 8-class accuracy. v5's 0.9978 is therefore a hard upper bound on any v6-shaped model. `AUX_TAIL_OBJECTIVE_RESULT.md` §7 restates it as one of the four things the aux work does not settle. |
| 2 | the **AM-CPA d0.05–0.08 headroom** | yes | ❌ **NOT SUPPORTED — the evidence says the opposite, twice.** |
| 3 | **markov's confident misses** | yes | ✅ **SUPPORTED, measured.** `MARKOV_CONFIDENT_MISS_RESULT.md` §5: the 189 confident misses sit **1068–2517 aux-gate units below threshold**, versus −172 for median benign and +62 for the loudest benign trace. The aux gate has no opinion on this family at the published severity; detection comes essentially entirely from the frozen v5 8-class head. That file draws the operational conclusion itself: "§3.1's aux-head retrain cannot fix markov." |

### 0.1 Finding 2 in full, because it changes the program

The AM-CPA low-depth headroom is **not** attributed to the frozen base anywhere in the
evidence. Two independent files attribute it to the **aux head class**:

- `V6_AUX_GATE_LEDGER.md` §3, stated as two deliberately separated claims:
  (1) ✅ *"a rule clearing all three bars provably exists on the frozen 88-dim features"* —
  HistGradientBoosting, tau on a held-out benign pool, independently re-run;
  (2) ❌ *"no graftable dense head we trained realizes it."*
- `AUX_TAIL_OBJECTIVE_RESULT.md` §7: *"a **head-class limit with the tree ROC as the
  documented gap** — and it must never be restated as a feature-space collision."*
  §7.2 measures the teacher on the students' own axis: at zero eval-benign FP the tree
  reaches d0.05 **0.2231** / d0.10 **0.9531** where the best dense head reaches 0.0586 /
  0.6729, and the gap *widens* toward the operating point.

The information needed for the AM-CPA gain is **already inside the frozen 88 dims** and
inside the frozen base's output. A new base is not the indicated mechanism for it. Ledger
§2.6 says the same thing from the other side and rejects the hypothesis explicitly:
*"'A feature-contract change is needed.' No — the axis is already in the contract as
`comb_ac` (dim 87)."*

**Three consequences, and they reshape V5 and V6:**

1. **AM-CPA is demoted from an aim to a no-regress guard** for any v7. Aiming a base
   retrain at d0.05–0.08 would spend the program's whole budget on the one axis whose
   binding constraint is measured to be somewhere else.
2. **The instruction to "aim per `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6" inherits the
   failed attribution.** §6 is sound advice *about where to aim on the AM-CPA axis* — d0.10
   is saturated at 0.9629, the steep region is d0.05–0.08, and the window rate is the right
   unit — and §6 is careful to call itself a recommendation, not an amendment. But it was
   written for "the §3.1 stronger-head retrain", i.e. an **aux** retrain. Carried onto a
   **base** retrain it points the program at a gap the base cannot close. §5 below adopts
   §6's *unit* (window rate, not trace rate) and drops its *aim point*.
3. The one thing that would realize the tree ROC is a **deployable non-dense score
   function**, and it is not a v7: `AUX_TAIL_OBJECTIVE_RESULT.md` §7 and ledger §7.5 measure
   the teacher's own **PJDL collapse** (aux fire 0.2266 at eval benign 0.0054, 0.0215 at
   0.0000, versus deployed v6 ~0.87), so the tree is **not promotable as-is either**. That
   is a separate, unopened problem and this plan does not open it.

### 0.2 A fourth, unverified premise, flagged rather than inherited

The V3 fork was handed over with branch A described as inheriting "the ceiling's likeliest
cause". **Nothing in the repo attributes the acc8 ceiling to the feature contract.** The
supported claim is only §0's finding 1 — the aux gate cannot exceed the base. *Why the base
sits at 0.9978* is **unattributed**: no experiment in this project has varied trunk capacity,
feature width, or curriculum against acc8 and measured the result. §3 marks it as
unattributed and does not repeat the phrase.

### 0.3 §5's own transferable rule, applied to this document

Every incumbent number quoted below carries its file, `eval_seed` or B, and metric key, per
the rule `EP2_G3_FINETUNE_RESULT.md` §7 wrote into §5. The one that bites here: **v6's
d0.10 is 0.9570 in `V6_AUX_GATE_LEDGER.md` §2.2 (B=1024, readiness path) and 0.9629 in
`AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` (B=4096)** — the same quantity at two powers. This
document quotes the B=4096 figure throughout and never mixes them.

---

## 1. V1 — the measured cost of CPU-only training on this host

### 1.1 The host, and the GPU question

| fact | value | how established |
|---|---|---|
| CPU | Intel Core i5-8300H, **4 cores / 8 threads**, 2.30 GHz | `Win32_Processor` |
| RAM | 15.9 GB | `Win32_ComputerSystem` |
| TF | **2.21.0** | `tf.__version__` |
| `tf.config.list_physical_devices('GPU')` | **`[]`** | measured 2026-08-08 |
| TF's own warning | *"TensorFlow GPU support is not available on native Windows for TensorFlow >= 2.11 … Please use WSL2 or the TensorFlow-DirectML plugin"* | emitted by the import |

**Training on this host is CPU-only. Confirmed, not assumed.**

**WSL2 status — reported as asked, with nothing proposed.** Checked and found:

- `wsl --status` → **Default Version: 2**; WSL2 is installed and running.
- `wsl -l -v` → the **only distro is `docker-desktop`** (Running, version 2). There is no
  general-purpose Linux distro on this host.
- Inside `docker-desktop`: **`/dev/dxg` present** and `/usr/lib/wsl/lib` contains
  `libcuda.so{,.1,.1.1}`, `libd3d12core.so`, `libnvcuvid.so` — i.e. the WSL GPU
  passthrough shims are in place.
- `nvidia-smi` on the Windows side → **NVIDIA GeForce GTX 1050 Ti**, 4096 MiB, driver
  **582.66**, **CUDA Version 13.0**, 0% utilised.

So the *plumbing* for WSL2+CUDA exists, but no environment that could use it does: no
general-purpose distro, no Python, no CUDA-enabled TensorFlow anywhere on the box. Two
things anyone acting on this must check first, stated as checks and not as verdicts:
the GTX 1050 Ti is **Pascal (compute capability 6.1)** and **CUDA 13.x dropped pre-Turing
architectures**, so whether a current `tensorflow[and-cuda]` wheel would use this card at
all is unverified; and 4 GB of VRAM is a separate constraint from compute capability.
**Nothing is proposed here.** Standing up such an environment is unpriced work and is not
in any cost figure below.

### 1.2 Method

Timing ran on a **private harness in the scratchpad**, never through
`models/train_model_v5.py`. Real architecture (`build_model_v2`, 405,369 params), real
input shape `(100, 88)`, real class count 9, real batch size 256, real train/val sequence
counts, random data. `V2Trainer(model_dir=<scratchpad>)`, and `trainer.save()` was never
called.

> **TRAP CORRECTED — `--stage clean` is NOT the safe timing path.** The session brief
> suggested using `--stage clean`. `models/train_model_v5.py:292-294` ends the clean stage
> with `trainer.save(H5_PATH)` where `H5_PATH = models/trained/zerotrust_ai_v5.h5` — i.e.
> **`--stage clean` overwrites the deployed v5 base**, which is invariant 3's `ED267812…`
> and the frozen core of the live v6. It is a *different* clobber from the `calib|adv`
> six-artifact clobber in invariant 10, and it is worse. **Never time through the driver
> script at all.** This is carried into ENG_NOTES.

Real shapes, derived from the driver's own constants
(`--seq-per-class 1200`, `OVERSAMPLE = {CACHE 3.0, TIMING 6.75, NO_ATTACK 4.0, UNKNOWN 0.20}`):
**22 740 training sequences** (89 steps at batch 256) and **2 250 validation sequences**,
each `(100, 88)` float32 — 800 MB and 79 MB respectively.

### 1.3 Measured — stage 1 (clean)

| epoch | wall-clock |
|---|---|
| 1 (includes graph warm-up) | **46.1 s** |
| 2 | **25.1 s** |
| 3 | **25.0 s** |

**Steady-state stage-1 epoch: 25.1 s** (283 ms/step over 89 steps, plus validation).
Model construction 0.58 s. The box was otherwise idle; TF thread defaults, no
`inter/intra_op` tuning.

→ **A full 30-epoch stage 1 costs 46.1 + 29 × 25.09 = 774 s ≈ 12.9 min.** `fit_clean` runs
`EarlyStopping(patience=8, restore_best_weights=True)`, so 30 is a **cap**, not a certainty.

### 1.4 Measured — data preparation

| step | per_class | rows | wall-clock |
|---|---|---|---|
| `pool_with_unknown` | 50 | 559 | 0.9 s |
| `pool_with_unknown` | 100 | 1 118 | 0.9 s |
| `pool_with_unknown` | 200 | 2 236 | 1.2 s |
| `pool_with_unknown` | 1 000 | 11 180 | **9.24 s** |
| `pool_with_unknown` | 2 000 | 22 360 | **19.38 s** |
| `make_mixed_bag_sequences` at the **real** size | — | 22 740 seq / 800 MB | **4.05 s** |

Linear above ~500/class: **10.14 ms per per_class unit** (slope of the 1 000 → 2 000 pair).

→ train pool at the driver default 9 000/class ≈ **90 s** *(EXTRAPOLATED)*; val pool at
2 000/class = **19.4 s** *(MEASURED)*; adversarial pool at `n_adv_pc = 1 333` ≈ **13 s**
*(EXTRAPOLATED)*; sequence build **4.1 s** *(MEASURED)*. **Total prep ≈ 2.1 min.**

### 1.5 Measured — stage 2 (PGD adversarial)

`fit_adversarial` at batch 128, `pgd_steps=10`, at two scales of the real workload
(real = 20 000 flat samples + the full 22 740-sequence bag set + 3 000 val):

| scale | flat / bag / val | epoch 1 | epoch 2 |
|---|---|---|---|
| 1/10 | 2 000 / 2 274 / 300 | 71 s (incl. ~55 s `tf.function` tracing) | **16 s** |
| 1/5 | 4 000 / 4 548 / 600 | 92.6 s (incl. tracing) | — |

Subtracting the one-off tracing cost, the 1/5 epoch is ≈ 37 s ≈ 2.3 × the 1/10 epoch —
**linear in sample count**, as expected for a fixed 10-step PGD inner loop.

→ **Real-scale steady stage-2 epoch ≈ 160 s** *(EXTRAPOLATED ×10 from the measured 1/10
steady epoch)*. **A full 10-epoch stage 2 ≈ 55 s tracing + 1 600 s ≈ 27.6 min.**

### 1.6 The three headline numbers

| unit | cost | basis |
|---|---|---|
| **one stage-1 epoch** | **25.1 s** | MEASURED |
| **one full base retrain** (`--stage all`: prep + 30 clean + 10 adv + finalize) | **≈ 48 min** | 42.6 min measured/extrapolated + **5 min ESTIMATE** for the calib/finalize stage (temperature fit, confusion, reports, TFLite export), which was **not** measured — running it means running the clobber-prone path |
| **one full iteration** (retrain + the §4 re-validation battery) | **≈ 1.8 h** | §4 |
| **a V5-scale program (16 iterations)** | **≈ 29 h** machine time | 16 × 1.8 h |
| **a V4-scale program (25 iterations)** | **≈ 45 h** machine time | 25 × 1.8 h |

**Nuance that matters and cuts the figure:** V4/V5 iterations were not all full base
retrains — many resumed stage 2 from the stage-1 checkpoint (`--stage adv`), which costs
~28 min instead of ~48 min. A realistic mixed program of 16 iterations is **≈ 24–29 h**;
25 iterations **≈ 37–45 h**.

### 1.7 The V1 verdict — compute does NOT kill this program

At ~1.8 h per iteration a full V4-scale program is **under two days of machine time**. The
stuck-protocol branch "V1's numbers make the program obviously infeasible" **does not
fire**. The NO-GO in §6 is therefore a decision on **value**, not on compute — which is a
stronger and more honest place for it to rest.

---

## 2. V2 — candidate mechanisms, each tested against §5

**The collision every v7 mechanism hits first is §5's fifth entry, "any unfrozen-CNN
movement (iter-11/13/15) — re-opens the VRIPPLE benign-supply-noise false alarms every
single time."** A v7 is CNN movement by definition. The distinction each mechanism below
must earn, and which no mechanism gets for free:

> iter-11/13/15 were **fine-tune drift** — an already-tuned v5 stage-1 checkpoint let loose
> in stage 2 with the CNN unfrozen, i.e. moving *off* a tuned point. A v7 is a **from-scratch
> stage-1 retrain on a modified curriculum**, with VRIPPLE specificity carried as a
> first-class bar from the first candidate rather than discovered broken afterwards.

That is a real distinction, and it is **not a licence**. The *risk* §5-5 records is
identical either way, which is why §5's VRIPPLE tripwire is the **first** kill in §5 below
and fires on the first two candidates.

### 2.1 M1 — open-set curriculum for the base's own UNKNOWN head

**Mechanism.** Broaden the **family diversity** of the stage-1 UNKNOWN pool
(`build_unknown_pool`, currently `UNKNOWN_POOL_FRAC = 0.6` of per-class, drawn from
spread-spectrum / faint-tone parameterisations with `SPREAD_FRAC_V4 = 0.7`) and train the
base's own 9th head under a **leave-one-family-out** protocol, so routing is always measured
on families never trained on.

**Why it is not one of the six.** It is a **stage-1 base curriculum** change to the *ninth
class's positives*. It is not a TAU_Q sweep (no threshold is moved), not hard-negative
mining (§5-1 adds *negatives* to the *aux* pool; this adds *positives* to the *base's*
UNKNOWN class), not HID128 or the F1 retrain or the aux head class (all aux-side, §5-1 and
the §3.1 aux lead), not the ep2 fine-tune (§5-6), and not stage-2 unfrozen drift (§5-5) —
though it inherits §5-5's risk, per the preamble above.

**Why it has a measured deficit behind it.** `UNKNOWN_ROUTING_RESULT.md`: the aux gate adds
**+0.479 on `voltage_glitch_novel` and ~0 on the other nine** vectors, whose UNKNOWNs come
from the frozen v5 base's own head; **no τ setting reaches them** while benign fires go
0.7% → 37.6%. The nine inert vectors are a *base-side* deficit by the same logic that makes
§0's finding 3 sound.

**Predicts.** UNKNOWN routing rises on **≥ 3 of the nine currently-inert vectors** at fixed
benign UNKNOWN fire, measured at B ≥ 4096 with Clopper–Pearson, on **held-out** families.

**Falsified by.** Routing unchanged on held-out families (i.e. the gain is memorisation of
trained families, which is the whole reason for the leave-one-out protocol); or any VRIPPLE
benign-FP regression; or acc8 below the 0.9978 floor; or NO_ATTACK recall below 0.9975.

**Honest limit.** `UNKNOWN_ROUTING_RESULT.md` and FUTURE_WORK §3.2-3 both say it plainly:
absorbed novel attacks **still fire detection**, so this is **not a miss**. M1 buys
*strength of the open-set claim*, not coverage. Under the industry posture (§0 of
FUTURE_WORK), that is a presentation gain.

### 2.2 M2 — class-spread / calibration shaping in the stage-1 objective

**Mechanism.** Change the **base's** training objective so a confident `NO_ATTACK` requires
more evidence — e.g. a logit-adjusted or margin-penalised loss on the NO_ATTACK head —
targeting the *confidence threshold and class spread* directly.

**Why it is not one of the six.** It is a **stage-1 base loss** change. The §3.1 aux lead
(`AUX_TAIL_OBJECTIVE_RESULT.md`) replaced the **aux** head's band-mixed BCE with tail-aware
early stopping, distillation and partial-AUC rank loss — a different loss on a different
model on a different axis, and its kill was declared a **head-class** limit. Nothing in §5
touches the base's 8+1-class objective.

**Why it has a measured deficit behind it.** `MARKOV_CONFIDENT_MISS_RESULT.md` §4 finding 1:
**R2 never reaches 0.90 at any severity**, even at 1.5× the published loudness, *"because
the constraint is the confidence threshold and the class spread, not attack strength."*
§5 then shows the aux gate cannot be the lever. That is a mechanism statement pointing
squarely at the base's calibration.

**Predicts.** markov deployed **per-trace** detection rises from **0.6562** (B=4096) and
confident-miss falls from **4.61%** [3.99, 5.30], at unchanged benign FP.

**Falsified by.** Benign FP rising (per-trace 1.34% / per-window 0.061% are the incumbents);
or acc8 falling below 0.9978; or the gain appearing only as a threshold artefact — which is
why the bar in §5 is stated at a **fixed** benign FP.

**Honest limit.** The family is already at **0.9959** under the deployed `ZT_WINDOW_ALERT=10:3`
consensus. M2 buys the **single-trace customer without consensus**, and nothing else. The
result file closed §3.2-2 as a documentation-and-threshold finding for exactly this reason.

### 2.3 M3 — trunk capacity, against the acc8 ceiling — RAISED AND DROPPED

**Mechanism.** A wider/deeper CNN-LSTM trunk to lift acc8 above 0.9978.

**Not disqualified by §5** — no §5 entry covers trunk capacity (§5-1's HID128 is the *aux*
head's width). But it is **dropped on its own merits, not on §5**: acc8 0.9978 versus
0.9969 is **3 traces in 3 200** on a synthetic benign pool, and ledger P3 already measured
that this population's counts are **~1.5σ apart at n=400** — the effect is the size of its
own observation noise. Ledger §3's honesty reframe is blunter still: on **REAL** silicon v6's
domain-matched benign FP was **0.94%**, *lower* than v5's 1.09%, and in bag mode both score
**1.000**. **This is not a real-world defect and a v7 must not be justified by it.**
Its cause is also unattributed (§0.2), so there is no mechanism here — only a target.

### 2.4 Disqualified — named, with the §5 entry each collides with

| proposal | collides with | why it is a re-parameterisation |
|---|---|---|
| any aux **τ / TAU_Q / FP-budget** setting | §5-1 | threshold only slides along a fixed ROC (ledger §2.6) |
| aux **hard-negative mining**, any families or multiplier | §5-1 | non-monotone in mining strength ⇒ noise-dominated (ledger §2.2) |
| aux **HID128 / wider / deeper** head | §5-1 | tried at 128 and as a (64,32) stack |
| the **F1 retrain** (`--square`, tail weighting) | §5-1 | ran; `--square` measured a **null** (§7.3a) |
| any **new aux loss** (rank, pAUC, distillation) | §3.1 aux lead + §5-1 | option C, all four steps, pre-registered kill |
| **unfrozen-CNN stage-2 drift** | §5-5 | re-opens VRIPPLE every time |
| the **ep2 G3 fine-tune** | §5-6 | there is no 0.0067 to recover |
| **p-e strict closure** retry | §5-2 | a real frozen-CNN feature collision, 3 lines of evidence |
| re-selecting from the **31-checkpoint Pareto set** | §5-3 | no 4-axis dominator exists |
| **PJDL via optimizer- or head-space** | §5-4 | campaign stuck at 0.857 in both |
| a **`comb_ac` (dim 87) threshold rule** | ledger §2.4 caveat | fires on ~100% of benign families alone |

### 2.5 What survives

**Two mechanisms: M1 and M2.** Both are genuinely new levers with measured deficits and
falsifiable predictions. Both buy something narrower than the number they attach to — M1 a
claim-strength metric that is explicitly *not a miss*, M2 a customer configuration the
deployed system does not use. Neither is manufactured, and neither is large.

---

## 3. V3 — the feature-contract fork

`POWER_DIM = 80` / `POWER_DIM_V2 = 88` at `core/sidechannel/feature_extractor.py:44-49`.
v4, v5 and v6 all share `(100, 88)`; ledger **I6** already prices a change as "a v7 program,
not a v6 tweak".

### 3.1 Branch A — keep the contract

Retrain the base at `(100, 88)`, `feature_version=2`, everything downstream untouched.

- **Cost:** §1.6 as written. No frozen fingerprint, calibration, or serving path changes.
- **What it forfeits:** any gain that genuinely needs a feature not in the 88.
- **What it does NOT forfeit, contrary to the fork's framing:** the acc8 ceiling. §0.2 —
  the ceiling's cause is **unattributed**, and ledger §2.6 explicitly rejects "a
  feature-contract change is needed" for the one axis where it *was* tested.

### 3.2 Branch B — break the contract

**Concrete blast radius, enumerated:**

*Code*
- `core/sidechannel/feature_extractor.py` — `POWER_DIM`, `POWER_DIM_V2`,
  `POWER_DIM_BY_VERSION`, `_spectral_extra_features`, and the extractor/batch-path
  consistency assertion the module docstring describes.
- `core/model_registry.py` — `feature_version`, `feature_dim` (`:42`, `:129`),
  `active_feature_version()`; **invariant 9 forbids hardcoding the width anywhere**, so
  every one of the 11 modules that call it is in scope (`gateway/api/dependencies.py`,
  `core/ai_defense/raw_ingest.py`, `bench_serving_latency.py`, and 8 test modules).
- `models/robustness/v6_build/build_v6_raw88.py:88` — `AUX_DIM = 176 if SQUARE else 88`,
  and `graft_aux`'s folded z-scoring in `models/training_v2/trainer.py`.
- `vlsi/sca/raw_frontend.py` — **`REF_MEAN` / `REF_STD`**, the affine front-end's whole
  reference statistic, `x' = (x − mu_dev)/sd_eff · REF_STD + REF_MEAN`.

*Frozen artifacts — every one invalidated*
- `zerotrust_ai_v5.h5` `ED267812…`, `zerotrust_ai_v5.tflite` `FAF9E423…`,
  `zerotrust_ai_v6.h5` `9379447D…`, `zerotrust_ai_v6.tflite` `764BEE4E…` — invariant 3.
- `zerotrust_ai_v1.h5` `9A2F8F4B…` is **80-dim** and is the rollback path
  (invariant 4, hardcoded at `verify_phase12_FINAL.py:68`). A third width makes the
  rollback cross-width — v1 rollback would no longer be a one-line flag flip.
- `vlsi/reports/frontend_calibration.json` and `config/boards.yaml` (keyed on the real
  serial `210292B578F2A`) carry 88-dim-derived constants; the registry was only just
  repaired on 2026-08-06.
- `gateway/db/schema.sql:92` persists "the 88-dim feature vector" as the triage queue's
  payload — every already-adjudicated row becomes a different width from new ones.

*Gates re-run* — **all of them.** 10 v5 gates, PJDL 12/12, AM-1..AM-6, deployment
readiness, OOD, real-silicon on all 10 REAL captures, TFLite export + equivalence, and the
full pytest suite including the ~20 test modules that pin a width.

### 3.3 Recommendation: **branch A**

Three reasons, none of them "it is cheaper":

1. **Ledger §2.6 already tested and rejected the premise** on the only axis where anyone
   looked: the discriminating axis was found to be **already in the contract** as `comb_ac`
   (dim 87, AUC 0.906 alone).
2. **§2.5 / fv3 was retired on the merits on 2026-08-03** for precisely this trade — it
   would "break the 88-dim feature contract that v4/v5/v6 all share and invalidate
   `REF_MEAN`/`REF_STD` and every frozen fingerprint, to fix a number that is no longer
   broken." Nothing has changed since.
3. Branch B's cost falls almost entirely on the **real-silicon and serving** surfaces —
   the affine front-end, the board registry, the queue schema — which are the parts of this
   project that were hardest to get right and are the actual portfolio evidence.

**Neither branch is implemented. Nothing in §3 was landed.**

---

## 4. V4 — the fixed re-validation cost, priced

Any new base ⇒ the full battery. Measured where measurable; everything else labelled.

| step | cost | basis |
|---|---|---|
| aux re-graft — `build_v6_raw88.py` → `graft_aux` | **~10 min** | **ESTIMATE** (aux pool build + 40 epochs of a 32-unit MLP + graft + save); not measured |
| `evaluate_robustness` offline (feeds most of the 10 gates) | **18.8 min** | RECORDED — `robustness_v6live_offline.json` `elapsed_s` 1128.5 (2026-08-03). *v5-lineage is faster: 480.8 s; the grafted gate roughly doubles inference cost* |
| `evaluate_ood` | **2.9 min** | RECORDED — `robustness_v6live_ood.json` 174.9 s |
| `deployment_readiness` | **4.0 min** | RECORDED — `deployment_readiness_v6live.json` 238.8 s |
| `pjdl_eval` — PJDL 12/12 + VRIPPLE stage 3 | **1.9 min** | **MEASURED this session** on deployed v6: 115 s wall / 96.3 s internal |
| `eval_amcpa_gate` — AM-1..AM-6 | **0.5 min** | **MEASURED this session** on deployed v6: 27 s (blockers PASS, AM-3 PASS) |
| `spread_spectrum_eval` + `vripple_specificity` + `custom_attack_eval` | **~6 min** | **ESTIMATE** from cohort sizes |
| TFLite export + h5/tflite equivalence (4 667 traces) | **~5 min** | **ESTIMATE**; the §2.2 measurement gives 1.80 ms/trace for the tflite leg |
| real-silicon re-check — `vlsi/sca/v5rs_bridge.py`, 10 REAL captures | **~5 min** | **ESTIMATE** |
| `verify_v5_gates.py`, `verify_g10_pjdl_closure.py`, `ep2_guard.py` | **< 0.5 min** | **MEASURED**: `verify_v5_gates.py` completes in **under 1 s** — it is a **reader** over committed JSONs, not a compute step. The cost is entirely in producing those JSONs |
| full pytest suite, run alone | **see §7** | MEASURED at close-out |

**Total re-validation ≈ 55 min + the suite ≈ 1.0 h per candidate**, of which **28 min is
measured or recorded** and **26 min is estimated**.

**Combined with §1.6: one full iteration ≈ 1.8 h; a 16-iteration program ≈ 24–29 h; a
25-iteration program ≈ 37–45 h.**

---

## 5. V5 — pre-registered bars and KILL (PROPOSED — never applied)

**These are proposals. Invariant 7 stands: bars change only on the user's explicit,
labelled acceptance. Nothing here amends any existing bar, and no existing bar is
loosened by any of it.** The existing gates are carried in full as no-regress floors.

**Unit, per `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6 point 2, adopted:** where a rate can be
stated per-window, it is — that is what the deployed system decides on. **Aim point, per
§0.1, NOT adopted:** AM-CPA is a guard, not a target.

### 5.1 Aim bars — a v7 must move at least one

| id | mechanism | bar | incumbent (file · B · key) |
|---|---|---|---|
| **V7-A1** | M1 | UNKNOWN routing **≥ 0.30 on ≥ 3 of the nine currently-inert vectors**, on **held-out** families, at benign UNKNOWN fire **≤ 0.036** | `UNKNOWN_ROUTING_RESULT.md`, B=4096: aux adds **~0** on all nine; benign budget **0.036** [0.0319, 0.0405] per ledger §7.1 — **not** the 0.02 that `TAU_Q=0.980` reads as |
| **V7-A2** | M2 | markov **deployed per-trace** detection **≥ 0.80** *and* confident-miss **≤ 0.02**, at benign FP no worse than incumbent | `MARKOV_CONFIDENT_MISS_RESULT.md`, B=4096: per-trace **0.6562**, confident-miss **0.0461** [0.0399, 0.0530], benign 1.34%/trace and 0.061%/window |

Both at **B ≥ 4096 with Clopper–Pearson** — ledger P3, non-negotiable.

### 5.2 No-regress bars — all must hold, none may be amended

| id | bar | incumbent |
|---|---|---|
| **V7-N1** | **VRIPPLE benign FP ≤ its current G10 value at every severity** | measured today: 0.0025 / 0.0000 / 0.0050 / 0.0075 / 0.1075 at sev 0.00–1.00 |
| **V7-N2** | all **10 v5 gates PASS** unmodified | `verify_v5_gates.py` 10/10 |
| **V7-N3** | **PJDL 12/12**; single-trace ≥ 0.54, campaign ≥ 0.857 | v6 measures 1.0000 / 1.0000 |
| **V7-N4** | **AM-CPA all blockers pass + AM-3 ≥ 0.20**, and **window-level** detection at d0.05–0.08 not below v6 | `eval_amcpa_gate` measured PASS today; frontier B=4096 |
| **V7-N5** | **acc8 ≥ 0.9978**, NO_ATTACK ≥ 0.9975 | the v5 ceiling |
| **V7-N6** | **real-silicon no regression** on all 10 REAL captures | domain-matched benign FP 0.94% (REAL), bag-mode 1.000 |
| **V7-N7** | suite: **no new failure** beyond the one pre-existing at HEAD (§7); five md5s unchanged until the moment of a sanctioned promotion | invariant 3 |

### 5.3 KILL — abandoning the program is a pre-agreed, acceptable outcome

| id | trigger | action |
|---|---|---|
| **K1** | **V7-N1 (VRIPPLE) fails on either of the first two from-scratch bases** | **STOP.** §5-5 has reasserted itself; the from-scratch-vs-drift distinction in §2 is falsified, and that is the finding. First kill deliberately: it is the cheapest and the most likely. |
| **K2** | after **6 iterations**, neither V7-A1 nor V7-A2 has closed **≥ half** its gap while every no-regress bar holds | **STOP.** Record as a negative result. |
| **K3** | any candidate needs a bar amended to pass | **STOP.** Invariant 7. Do not ask for the amendment. |
| **K4** | **20 iterations** or **~35 h** machine time, whichever first | **STOP** regardless of progress. |
| **K5** | a gain appears only at a benign-FP setting that is not the incumbent's | **STOP** — that is a threshold slide, not a gain (ledger §2.6). |

**On hitting any kill:** nothing is promoted, the deployed v6 is untouched, a
`V7_PROGRAM_RESULT.md` records the negative, and the order returns to the batched
promotion. **This is a success condition of the plan, not a failure of it.**

---

## 6. V6 — the recommendation

## **NO-GO.**

Not on compute — §1.7 measured that argument away. On **value**, on four grounds:

1. **One of the three motivating attributions is false** (§0). The AM-CPA headroom, the
   largest and most attractive of the three, is a **head-class** limit on features that
   provably already contain the answer. A v7 base cannot address it, and the aim point the
   program would have inherited points at it.
2. **What actually survives is small and narrow** (§2.5). M1 buys **claim strength** on a
   metric its own result file says is *"not a miss"* — detection still fires. M2 buys the
   **single-trace, no-consensus** customer on a family the deployed 10:3 consensus already
   catches at **0.9959**. The third target, acc8, is **3 synthetic traces in 3 200**, inside
   its own noise, and *inverted* on real silicon where v6's benign FP is **lower** than v5's.
3. **The cost is not the 24–45 h.** It is that a v7 **re-bases the frozen core the entire
   project is calibrated against** — all five md5 invariants, the aux gate's calibration,
   `REF_MEAN`/`REF_STD`, the board registry, the real-silicon evidence, and the v1 rollback
   path. Against that, §5-5 says VRIPPLE re-opens "**every single time**" the CNN moves.
   Risk of that shape needs a prize, and §2.5 does not supply one.
4. **The posture rules against it.** FUTURE_WORK's preamble: the patent and paper closed at
   Workstream C; everything since is **fielding** work aimed at companies —
   "it needs to run, be honest about its limits, and be shown." Every open gap that a
   company would actually probe is **hardware or money** — §2.6 HSM, §2.8 a second board,
   the attacked-capture corpus that P1/P2 gear would unlock — not model capability. The
   standing goal is **live traffic on the board**, and a v7 delays it by weeks while
   invalidating the evidence base it would run on.

**Therefore: close §3 on the merits. Hand the order to the batched promotion, then live
traffic.**

**If the user overrules — the one thing to do, and only it.** Not a program: **M1 as a
single scoped experiment.** One from-scratch stage-1 base with a diversified UNKNOWN
curriculum, leave-one-family-out routing measured at B=4096, K1 (VRIPPLE) checked on the
**first** candidate before anything else. **Two iterations ≈ 3.6 h machine time.** If V7-A1
does not move, stop there — the answer is then complete and costs one afternoon.

### 6.1 Kickoff prompt, if and only if the user says go

> Execute `V7_PROGRAM_PLAN.md` §6's M1-only scoped experiment: one from-scratch stage-1
> base with a diversified UNKNOWN curriculum, leave-one-family-out routing at B=4096.
> Check K1 (VRIPPLE, V7-N1) on the first candidate before proceeding; honour every kill in
> §5.3; nothing promoted, no bar amended, five md5s guarded before and after.

---

## 7. Gates for this session, and traps recorded

**Gates.** `verify_v5_gates.py` **10/10 PASS**. `ep2_guard.py` **ALL FIVE UNCHANGED**. Five
md5s identical before and after the timing runs. **No tracked file was modified by any
measurement** — the two temporary reports written by the AM-CPA and PJDL timing runs used
`_v7costprobe_tmp` tags and were deleted; `git status` was clean of them afterwards.

**Suite: 761 passed / 1 failed — and the failure is PRE-EXISTING at HEAD, not a
regression.** Reported rather than fixed, because fixing it means editing a security gate
and this session's scope forbids that.

- The failure is `tests/security/test_tls_verification.py::test_no_unlabelled_verification_disabling_call_remains`.
- **It reproduces on a clean tree.** `git stash -u` → the same single failure at commit
  `cf0bf2e`. This session touched **only Markdown**; the guard scans
  `git ls-files "*.py" "*.sh" "*.ps1"` and therefore cannot see anything this session wrote.
- **The offender is prose, not code.** `tests/security/test_pki_issuance.py:11` is a
  *docstring* line that describes the historical defect — "…is what made hostname
  verification fail, which is why two integration files had called
  ``tls_insecure_set(True)``. The SAN was the fix; the flag was the symptom." — and
  `DANGEROUS` matches the literal inside the prose while `LABEL`
  (`NOT a weakening|dev-only|D4 audit`) does not appear in the 8-line context window.
- **Why §2.7 recorded 762 / 0 in good faith.** The guard enumerates **tracked** files.
  `test_pki_issuance.py` was created by §2.7 (P5) in the same commit; a suite run made
  before `git add` would not have seen it. The count is unchanged at **762 collected** —
  it is the *pass* line that is stale, not the test inventory.
- **Not fixed here, deliberately.** Both available fixes are out of scope: relaxing the
  regex or the exclusion list edits a **security gate**, and inserting `dev-only` into that
  docstring would defeat the guard by keyword on a line that is documentation of a *closed*
  defect, not a weakening. **The correct fix is to make the guard ignore matches inside
  docstrings/prose, and it belongs to whoever owns that gate.** Recorded in `FUTURE_WORK.md`
  and `current_state.md` as reported-not-landed, following §2.7 P1's precedent.
- **Regression status: none.** Before this session 761/1, after this session 761/1.

**Traps found this session, carried to `vlsi/ENG_NOTES.md`:**

1. **`train_model_v5.py --stage clean` overwrites the deployed `zerotrust_ai_v5.h5`**
   (`:292-294`). It is a *different* clobber from invariant 10's `calib|adv` six-artifact
   one and it hits the frozen v5 core directly. **Never time or probe through the driver
   script.** Build the model with `build_model_v2` on a scratchpad `V2Trainer` and never
   call `trainer.save()`.
2. **`fit_clean` and `fit_adversarial` write checkpoints to `model_dir`, which must exist**
   — `fit_adversarial` raises `FileNotFoundError` at the *end* of its first epoch, after
   the expensive part, if the directory is missing. `mkdir -p` first.
3. **`verify_v5_gates.py` is a reader, not a compute step** (< 1 s). Timing it tells you
   nothing about re-validation cost; the cost is in the report generators that feed it.
4. **`eval_amcpa_gate.run_gate(tag=…)` and `pjdl_eval --out-prefix` both write
   `reports/<tag>.json`**, so a candidate can be measured without touching any of the 194
   tracked `amcpa_gate_*` / `pjdl_*` reports. Use a `_tmp` tag and delete it — and note this
   is the safe analogue of §7.6's `--plot-prefix` rule for `deployment_readiness`.
5. **Stage-2 PGD carries ~55 s of one-off `tf.function` tracing.** Never read a stage-2
   epoch-1 time as an epoch cost; take epoch 2.

---

## 8. What this document is not

It is not a v7. Nothing was trained beyond the throwaway timing harness, no feature-contract
change was landed, no bar was amended, no flag was set, nothing was promoted, and the
deployed v6 is byte-identical to how the session found it.

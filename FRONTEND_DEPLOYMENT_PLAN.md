# FRONTEND_DEPLOYMENT_PLAN.md — Wiring the RAW Affine Front-End Into the Live Inference Path

Status: **EXECUTED AND COMPLETE — 2026-07-26 (Workstream C1).** Stages 0–5 all ran;
gates **FD-1..FD-11 all PASS**; evidence in `vlsi/reports/frontend_deployment_execution.json`.
This is STEP 3 following `RAW_AMPLITUDE_OFFSET_FIX_PLAN.md` (STEP 2, DONE — see below).

**Headline result, measured through the newly wired path on held-out REAL silicon
(91 windows, v6, `hil_attack_detection_real_silicon`):** benign FP **1.000 → 0.011**,
DPA any-attack recall **1.000**, uncalibrated control retained at FP **1.000** as the
loud negative control. Full synthetic suite **365 passed, 0 failed** (baseline 320).

**Nothing serves traffic as a result of this plan.** The front-end default is `None`
(identity no-op) and the only production caller that supplies one is the explicitly
named real-silicon entry point. Cutover on hardware is `ZT_RAW_FRONTEND`, still OFF,
and remains behind the user sign-off gate.

### Pinned artefact — re-pointed v5 → v6 (C2.2)
This plan was written against v5. **The live stack now serves v6**
(`ZT_MODEL_VERSION=v6`, Workstream B cutover, 2026-07-26), so every gate below is
re-pointed: a gate that certifies an undeployed model certifies nothing.

| | file md5 | weight sha256 | params | layers |
|---|---|---|---|---|
| **`zerotrust_ai_v6.h5` (SERVED, pinned)** | `9379447d2f3aad9d366f64db994389df` | `2d5e3fde8a029b30edf620084f323531dd27739537176666bd05560aad7d7e65` | 408,277 | 24 |
| `zerotrust_ai_v5.h5` (frozen, still verifiable via `--model`) | `ed267812f9e67ba38bb8923175a4759e` | `4365737ddd2299e565778dc525b87d3e1d6b7001eec7fe15cbfd3766a33d8582` | 405,369 | 16 |

Every stage below re-verifies BOTH fingerprints, before and after.

> **CORRECTION, 2026-07-26 — the v5 weight sha256 previously pinned here
> (`88513c36…`) does not reproduce and has been replaced.**
> This is a DOCUMENTATION defect, not an integrity failure: the v5 *file* md5 is
> bit-for-bit unchanged (`ed267812…`, verified this session), which already proves
> the weights are identical to 2026-07-20. Eleven hashing variants were tried
> (`get_weights()` byte concat, per-layer, `m.weights` order, name-salted,
> sorted-by-name, `repr(tolist())`, raw h5py dataset walks); **none** produced
> `88513c36…`, while four independent variants agree on `4365737d…`. The most
> likely cause is a TF/Keras version change in weight ORDERING between the
> 2026-07-20 session and today (TF 2.21.0 / Keras 3.14.1) — `88513c36…` is
> therefore unreproducible in this environment and unusable as a gate.
> **The canonical method is now fixed and stated explicitly** (Stage 0 below), so
> FD-2 is reproducible by construction rather than by memory. The FILE md5 remains
> the authoritative integrity anchor (Workstream §1 invariant 3).

---

## 1. Objective + what is already done vs what remains

### 1.1 Already DONE (do not redo, do not regress)
- `vlsi/sca/raw_frontend.py` — `AffineFrontEnd` dataclass: `transform`, `drift_flags`,
  `from_calibration_file`, `meta`/`to_json`; module functions `robust_scale`, `calibrate`,
  `synthetic_reference_moments`. Deterministic affine map
  `x' = (x - mu_dev) * gain + ref_mean`, `gain = ref_std / max(sd_dev, sd_floor)`.
- `vlsi/sca/calibrate_frontend.py` — one-time BENIGN-only calibration campaign, writes
  `vlsi/reports/frontend_calibration.json` (`mu_dev=2859.0…`, `sd_dev≈1.48`, `sd_eff`,
  `sd_floor=0.5`, `ref_mean=1.6004`, `ref_std=0.1762`, `ref_seed=20260720`, calib file
  md5 list, `CALIB_ALLOWLIST=["run01.csv","run02.csv","run03.csv"]`,
  `EVAL_RUNS=["run06.csv","run08.csv","run11.csv"]`).
- `vlsi/sca/v5rs_raw_eval.py` — RF-1..RF-8 gate harness + front-end unit tests, writes
  `vlsi/reports/v5rs_raw_frontend.json` / `.txt`. ALL PASS.
- `vlsi/sca/v5rs_bridge.py` — opt-in `--frontend CALIB.JSON` flag (lines 87, 143-166,
  174-181) that adds a `raw_frontend` regime to the report; flagless path is byte-compatible
  and reproduces the committed `vlsi/reports/v5rs_realsilicon.json` (md5
  `0dddd6e588a360cbd3e4a67326fd18a1`, gate RF-7).
- Results: benign FP raw(pre-fix) 1.0 → `raw_frontend` 0.011 (parity with the
  `domain_matched` **evaluation oracle**, also 0.011); DPA any-attack recall 1.0;
  switching-stress (masked-phase) FP 0.0. Documented in `RAW_AMPLITUDE_OFFSET_FIX_PLAN.md`
  and the last section of `vlsi/ENG_NOTES.md` (`== V5-RS RAW AMPLITUDE/OFFSET FIX …`).

### 1.2 What remains (this plan's scope)
The front-end above is **validation-only**: it is invoked exclusively from `v5rs_bridge.py`
and `v5rs_raw_eval.py`, both offline evaluation scripts. Nothing under `core/ai_defense/`
imports `raw_frontend.py`. A live deployment that feeds raw on-chip RO counts into
`core/ai_defense/inference_engine.py` has **no normalization stage at all** — it would
reproduce the 1.0 benign-FP failure in production. This plan specifies:
1. Where, exactly, in the real inference call graph the front-end must be inserted.
2. How the engine decides *whether* to apply it at all (the central hazard, §3).
3. The exact new/touched files, config surface, error handling, and multi-device story.
4. A staged, independently-verifiable execution order with commands and rollback.
5. Numbered acceptance gates `FD-1..FD-n`.
6. A large "problems you will hit" section (the user's explicit priority).

---

## 1.5 Sequencing: pending loophole fixes and why they come first

> **RESOLVED 2026-07-26 (Workstream C1.1) — THIS SECTION NO LONGER GATES THE WORK.**
> Both loopholes have since closed, so the "wait for the root before building the
> leaf" argument below is satisfied, not overridden:
> - **Loophole 1 (V5 p-e strict closure)** — closed **NEGATIVE**
>   (`v5_pe_frontier_negative_result.md`). No new weights were adopted, so the
>   frozen-fingerprint reasoning still holds.
> - **Loophole 2 (AM-CPA low-depth floor)** — closed by **V6**, which did **not**
>   fall back to the `feature_version=3` lever §1.5.2 warns about. The feature
>   space is still fv2 / 88-dim, so `REF_MEAN`/`REF_STD` and the whole calibration
>   story stand unchanged, and no recalibration campaign is required.
>
> What DID change is the served artefact (v5 → v6), which is precisely the
> §1.5.5 contingency. It has been executed: constants re-pointed (header, FD-1,
> FD-2, FD-3, `v5rs_raw_eval.py`), and FD-4/FD-7 **re-measured against v6, not
> re-asserted**. `mu_dev`/`sd_dev` are properties of the BOARD (§1.5.4) and were
> correctly left alone.
>
> The rest of this section is retained as the dated reasoning record.

Two hardening tracks touching the SAME frozen artifact this plan depends on are open and
NOT yet remediated. Both are recorded in memory (`v5_pe_finaltuning_approach2.md`,
`redteam_amcpa_finding.md`, `v5_iteration_state.md`) and specced in repo-root plans
(`V5_PE_CONTRAST_STRICT_PLAN.md`, `AMCPA_HARDENING_PLAN.md`). This section exists because
executing the front-end deployment work blind to these two open loops risks discarding
verification effort or building against a feature space that is about to move.

**Loophole 1 — V5 p-e strict closure (not yet fixed).** The PJDL stage-3 VRIPPLE-contrast
gate ("p-e") sits at a measured **0.9075**, below the original strict bar (>=0.95); it was
closed only by a **USER-ACCEPTED AMENDMENT** (0.95 → 0.89, accepted 2026-07-19,
`verify_g10_pjdl_closure.py`). The reserved remediation
(`v5_pe_finaltuning_approach2.md`, executed as `V5_PE_CONTRAST_STRICT_PLAN.md` iter-17+) is
a **benign-anchored freeze-CNN head-only fine-tune** from `_v5i16b_g3fz_ep6.keras` — i.e. it
**retrains the head and WOULD PRODUCE NEW MODEL WEIGHTS** if executed and adopted.

**Loophole 2 — AM-CPA low-depth detection floor (not yet fixed).** Red-team 2026-07-20
found `zerotrust_ai_v5` genuinely generalizes to a novel AM-CPA attack at depth >= 0.5, but
is blind at depth <= 0.18 (`redteam_amcpa_finding.md`). `AMCPA_HARDENING_PLAN.md`'s CHOSEN
approach (freeze-CNN head-only fine-tune adding a `fam_amcpa` UNKNOWN-pool family) is
feature-space-preserving by design — it explicitly REJECTS a new engineered feature
("a new feature would bump `feature_version` and cascade into every real-silicon/deployed
consumer", §"APPROACH AT A GLANCE"). However, the plan's own fallback note (carried from
`v5_iteration_state.md` iter-14) still lists **feature_version=3 phase-coherence channel**
as an available lever if the chosen head-only approach cannot close the floor without
regression — i.e. it is not fully ruled out, only deprioritized. This plan must account for
that possibility, not assume it away.

### 1.5.1 Dependency analysis
The affine front-end is, in principle, upstream of feature extraction and model-agnostic:
`raw_frontend.py`'s transform only touches the raw trace, never the feature vector or the
model. **BUT** every verification gate this plan defines is pinned to specific artifacts
that loophole 1 can change:
- FD-1/FD-2 pin the exact frozen fingerprints (md5 `ed267812f9e67ba38bb8923175a4759e`,
  weight sha256 `88513c3614595558fc521ef4863711f602411ad339c588e60560e2d49e502326`). A p-e
  strict-closure fine-tune that gets ADOPTED changes both — every fingerprint check in
  Stage 0 and Stage 5 (§6) would need new pinned values.
- FD-3 requires "V5's 10 gates unchanged" — but if p-e closure is adopted, the CANONICAL
  gate values themselves change (p-e moves from 0.9075/amended-0.89 to >=0.95, and the
  DO-NOT-REGRESS table in `V5_PE_CONTRAST_STRICT_PLAN.md` §2 must hold across ~10 other
  metrics simultaneously) — "unchanged" becomes a moving target mid-plan.
- FD-4 (RF-1..RF-8) and FD-7 (real-path FP) were measured against THIS SPECIFIC frozen
  model's predictions on real-silicon-shaped inputs. A new model, even one that only moved
  the head, can shift class-boundary behavior on the exact benign/TIMING/FAULT boundary
  traces that RF-2/RF-4 exercise (p-e's own failure mode — TIMING 11 + FAULT 14 + UNKNOWN
  12 misclassifications out of 400 VRIPPLE traces — is precisely the boundary the real-
  silicon benign/attack split also lives near). RF-2..RF-4's `0.011`/`1.0`/`0.0` numbers
  are NOT guaranteed to reproduce on a new model without a full RF-1..RF-8 re-run.
- **Bottom line: if the p-e fix produces new weights and that candidate is adopted, EVERY
  fingerprint (FD-1/FD-2), every V5-gate check (FD-3), every RF check (FD-4), and the
  measured real-path FP number (FD-7) in this plan is invalidated simultaneously, and the
  entire Stage 3/4 verification campaign (§6) must be re-executed from scratch against the
  new artifact.** This is not a partial invalidation — because FD-1/FD-2 are literal
  constants baked into this document and into `v5rs_raw_eval.py` (`MODEL_MD5` line 49), a
  model change forces a textual update to this plan AND to `v5rs_raw_eval.py`'s pinned
  constant before any stage can even run cleanly (Stage 0's freeze check would `raise` on
  the very first line).

### 1.5.2 The feature_version=3 risk, called out sharply
If AM-CPA hardening ultimately falls back to the feature_version=3 phase-coherence channel
(not the current chosen path, but a documented fallback lever), the consequence for THIS
plan is more structural than a fingerprint bump: **the amplitude-calibration story itself
may partially stop applying.** The affine front-end's entire justification
(`RAW_AMPLITUDE_OFFSET_FIX_PLAN.md` §2, root cause) is that feature_version=2's 88 dims —
particularly the 8 raw stats (mean/std/rms/peak/crest/shape) and the 64 FFT-magnitude bins
— are amplitude-sensitive, so a ~1800x DC offset saturates them. A **phase-coherence**
channel is, by construction, likely to be scale-invariant or far less amplitude-sensitive
than a magnitude/energy channel (phase is a ratio/angle property, not an amplitude one).
Concretely, this means:
- Some fraction of feature_version=3's dimensions might need NO amplitude normalization at
  all — the affine front-end's transform would be a correct no-op-equivalent for those
  dims but still load-bearing for the legacy amplitude-sensitive dims, requiring the
  calibration story to be re-derived per-channel-group, not applied uniformly as today.
- `REF_MEAN`/`REF_STD` (`synthetic_reference_moments`, `raw_frontend.py:132-140`) are
  computed from `gen_normal`'s trace-level moments and are therefore a property of the
  MODEL'S TRAINING SUBSTRATE, not the board. If feature_version=3 changes what that
  substrate/preprocessing looks like (a genuinely new channel, not just new dims from the
  same trace), `REF_MEAN`/`REF_STD` must be RE-DERIVED, and every RF gate's target numbers
  (RF-2 <=0.02, RF-3 >=0.98, RF-4 ==0.0) must be re-measured against the new reference.
- **Deploying the front-end wiring now, ahead of this decision landing, risks building
  production integration code (`core/ai_defense/raw_ingest.py`, §4) whose calibration
  loading and drift-flag logic is validated against a feature space that may be replaced
  out from under it before real deployment ever happens.** The wiring itself (§4.1's
  `features_from_raw` boundary — transform BEFORE `batch_power_features`) does not care
  about feature_version internally, so the code shape survives either way; but every
  NUMBER this plan cites (0.011 FP, RF-2..RF-4 thresholds, the calibration JSON's ref
  moments) is feature_version=2-specific and would need a full recalibration + re-eval
  pass under feature_version=3.

### 1.5.3 Recommended order, with reasoning
**(1) V5 p-e strict closure → (2) AM-CPA low-depth hardening → (3) THEN this front-end
deployment plan.**

Reasoning: the two loophole fixes are the ROOT of the dependency graph (they determine
final model weights and, possibly, final feature-space shape); this deployment plan is the
LEAF (it only consumes whatever weights/features are declared final). Both loophole fixes
are evaluated entirely on SYNTHETIC data (`V5_PE_CONTRAST_STRICT_PLAN.md`'s VRIPPLE traces,
`AMCPA_HARDENING_PLAN.md`'s `gen_amcpa` traces) and have ZERO dependency on the real-silicon
affine front-end — they can proceed today without this plan existing at all. The deployment
plan, by contrast, depends on BOTH: it re-verifies the frozen model's exact fingerprint
(depends on loophole 1's outcome) and re-runs RF-1..RF-8 through the exact feature pipeline
(depends on loophole 2's outcome, if it reaches feature_version=3). Executing the leaf
before the root is fixed means redoing leaf work at least once, and possibly twice, for
zero informational gain — the loophole fixes do not become easier or harder based on
whether the front-end has been wired into `core/ai_defense/` yet.

### 1.5.4 What is safe to do NOW regardless of ordering
- **The already-merged front-end validation work (commit `1332999`) stands on its own** —
  `vlsi/sca/raw_frontend.py`, `calibrate_frontend.py`, `v5rs_raw_eval.py`, the opt-in
  `v5rs_bridge.py --frontend` flag, and `vlsi/reports/frontend_calibration.json` are all
  evaluation-only artifacts validated against the CURRENT frozen v5. They require no rework
  regardless of what happens to loopholes 1/2, because they are dated evidence of a
  specific (model, calibration) pair, not a live production dependency.
- **The calibration constants `mu_dev`/`sd_dev` are properties of the BOARD, not the
  model.** They come from real-silicon RO-count statistics (`calibrate_frontend.py`,
  benign-only allowlisted captures) and have nothing to do with what the frozen model's
  weights or feature space look like — a p-e fine-tune or an AM-CPA head update does not
  move the physical device's DC mean or ripple std by one LSB. **`REF_MEAN`/`REF_STD` are
  the ONLY calibration fields that are model-substrate-dependent** (they are literally
  `gen_normal`'s pooled synthetic benign moments, i.e. a property of what the model was
  trained to expect, not of the board). This distinction is what limits the blast radius
  of either loophole fix landing: a p-e fine-tune (feature_version unchanged, substrate
  moments target unchanged — `gen_normal` itself is not touched by either plan) does NOT
  require `REF_MEAN`/`REF_STD` recomputation; only a feature-space change (loophole 2's
  fallback fv3 lever) would.
- Therefore: Stage 0/1 read-only exploration, this document's own drafting, and any FUTURE
  re-derivation of `mu_dev`/`sd_dev` from fresh benign captures (a board recalibration, for
  any reason unrelated to the model) may proceed at any time without waiting on either
  loophole.

### 1.5.5 Contingency — "if you execute this plan out of order anyway"
If the deployment work (Stages 1-5, §6) is executed BEFORE loophole 1 and/or 2 land, and a
new model is later adopted, the following MUST be re-pointed/re-run, exactly:
- **Model fingerprints** — update the pinned md5 and weight-sha256 constants everywhere
  they are hardcoded: this plan's header and §7 FD-1/FD-2, `vlsi/sca/v5rs_raw_eval.py:49`
  (`MODEL_MD5`), any new `core/ai_defense/raw_ingest.py` test fixtures that assert the v5
  md5, and `vlsi/ENG_NOTES.md`'s V5-RS section (documentation only, but should not go
  stale).
- **Gates FD-1, FD-2, FD-3, FD-4, FD-7, FD-8, FD-11** — all six must be fully RE-RUN (not
  just re-pointed) against the new model: FD-1/FD-2 with new constants, FD-3 re-executes
  `verify_v5_gates.py` (or its p-e/AM-CPA-amended successor) against the new artifact,
  FD-4 re-runs `v5rs_raw_eval.py` end-to-end (calibration inputs are unaffected per §1.5.4,
  but the MODEL the predictor loads changes, so RF-2..RF-4's measured numbers must be
  re-derived, not assumed), FD-7 re-measures the real-path FP number (it may no longer be
  exactly `0.011`), FD-8 re-checks determinism on the new artifact, FD-11 re-establishes a
  new pytest baseline count if any loophole-fix work added new tests.
- **Gates FD-5, FD-6, FD-9, FD-10 do NOT need rework** — they test properties of the
  wrapper's OWN logic (no-op equivalence, exact-array-equality proof, fail-loud on bad
  calibration, board-serial-mismatch surfacing) that are independent of which model is
  loaded downstream.
- **If loophole 2 lands at feature_version=3**: additionally recompute
  `REF_MEAN`/`REF_STD` via `synthetic_reference_moments` against the NEW training substrate
  generator, re-run `calibrate_frontend.py` to produce a new
  `vlsi/reports/frontend_calibration.json` (new `ref_seed` if the pinning convention
  changes), and re-run the ENTIRE RF-1..RF-8 sweep including the sd_floor sensitivity sweep
  (RF-8), since the feature pipeline downstream of the transform is different end-to-end.
  `mu_dev`/`sd_dev` themselves are unaffected (§1.5.4) and do not need re-measurement from
  new silicon captures, only re-packaging into the new calibration JSON schema if one
  changes.

### 1.5.6 Rework-cost estimate: deployment before vs after the loophole fixes
- **Deployment AFTER both loophole fixes land (recommended):** one execution of Stages 0-5
  (§6), one set of FD-1..FD-11 gate runs, zero rework. Cost = the plan as written, once.
- **Deployment BEFORE the loophole fixes land, loophole 1 (p-e) later adopted:** full
  re-execution of Stage 0 (new fingerprints), Stage 3 (V5-gate re-verification against new
  values), Stage 4 (RF-1..RF-8 re-run), Stage 5 (re-verify new fingerprint) — roughly
  **60-70% of the total verification effort repeated**, plus a documentation pass to update
  every hardcoded md5/sha256 in this plan and in `v5rs_raw_eval.py`. Implementation code
  itself (`raw_ingest.py`, Stage 1/2) is NOT rerun — it is model-agnostic by construction
  (§1.5.1) — only its downstream verification is.
- **Deployment BEFORE, loophole 2 later falls back to feature_version=3:** the same
  re-verification cost as above PLUS a full recalibration (`calibrate_frontend.py` re-run,
  new `frontend_calibration.json`, new `REF_MEAN`/`REF_STD`) PLUS re-deriving every RF gate
  threshold from first principles rather than re-asserting old numbers — this is
  substantially more expensive, on the order of **redoing STEP 2 of the whole track
  (`RAW_AMPLITUDE_OFFSET_FIX_PLAN.md`) in addition to STEP 3**, not just re-running gates.
  This is the strongest argument for sequencing loophole 2 before this plan, even though
  loophole 2's CURRENT chosen approach does not touch feature_version at all — the fallback
  risk alone makes "wait and see" cheaper than "build now, maybe redo everything."
- **Net:** waiting costs nothing (§1.5.4 — nothing about this plan gets harder by waiting),
  acting early costs a probabilistic redo of 60-100% of the verification campaign depending
  on which loophole outcome lands. The recommended order (§1.5.3) is also the cost-minimizing
  order.

---

## 2. Current-state code map (real paths / functions / line numbers)

All line numbers verified by direct read on 2026-07-20, branch `main` @ `1332999`.

### 2.1 The canonical raw→feature→prediction pattern (already exists, 3 independent call sites)
This exact sequence — `raw trace (B, N) → batch_power_features(v2) → InferenceEngine.predict`
— is the deployed pattern everywhere in this repo; there is no separate "gateway ingestion of
raw ADC samples" module beyond this pattern:

- `hw_sim/hil_runner.py:152-180` (`hil_attack_detection`) — the closest thing to a genuine
  "device → gateway AI inference" demo in the repo. Lines 156-157: `InferenceEngine(...);
  engine.load_model()`. Line 166-168:
  ```python
  raw = gen_spa(1, _TRACE_LEN, rng)               # SPA signal on the device
  feats = batch_power_features(raw)[0]
  pred = engine.predict(feats)                     # gateway AI inference
  ```
  Comment "gateway AI inference" on line 168 is the repo's own label for this call site.
- `models/robustness/evaluate_ood.py:45-94` (`class Predictor`) — `_engine()` (64-70) lazily
  builds `InferenceEngine(self.model_path, use_tflite=False); e.load_model()`;
  `distribution()` (86-94) calls `self._engine().predict_batch(feats, batch_size=64)`.
  `feature_version` property (56-62) reads `self._engine().feature_dim` to decide 80- vs
  88-dim features — this is the ONLY place feature_version is auto-detected from the loaded
  model, and `v5rs_bridge.py` / `v5rs_raw_eval.py` both reuse it via `Predictor(MODEL)`.
- `vlsi/sca/v5rs_bridge.py:122,129,148-166` — `batch_power_features` imported at call site
  (not top-level), `Predictor(MODEL)` used identically to A.2/A.4 harnesses.

### 2.2 `core/ai_defense/inference_engine.py` — the frozen, real-time engine
- `class InferenceEngine` (56-266). Constructor (60-78):
  `__init__(self, model_path="models/trained/zerotrust_ai_v1.tflite", use_tflite=True,
  confidence_threshold=0.5)`. **Model path defaults to v1**, not v5 — nothing in `core/`
  currently points at v5 by default; any v5 usage is explicit (`Predictor(MODEL)` with
  `MODEL = str(ROOT/"models"/"trained"/"zerotrust_ai_v5.h5")`).
- `load_model()` (81-99): loads TFLite (primary) with H5/Keras fallback; sets
  `self.feature_dim` from the loaded model's input shape (`_load_tflite` line 110:
  `self.feature_dim = int(self._inp["shape"][-1])`; `_load_keras` line 115:
  `self.feature_dim = int(self._model.input_shape[-1])`). This is **model-driven**, not
  config-driven — 80 for v1/v2/v3, 88 for v4/v5 (feature_version=2).
- `_to_sequence(features)` (129-134): takes an **already-extracted 1-D feature vector**
  (80 or 88 dims) and tiles it into the model's `(100, feature_dim)` window — the frozen
  model NEVER sees a raw trace, only a feature vector, single-trace-tiled. This is the hard
  boundary: **the affine front-end cannot go inside `InferenceEngine` at all** — by the time
  a caller reaches `predict()`/`predict_batch()`, the raw amplitude information (mean ~2859
  vs ~1.6) is already baked into 88 scalar features (FFT bins, DWT energies, 8 raw stats,
  spectral extras) and cannot be un-mixed. The front-end MUST run on the raw trace, strictly
  BEFORE `batch_power_features` is called — i.e., it is a pre-processing stage that sits
  in front of `InferenceEngine`, not inside it.
- `predict(features)` (180-190) / `predict_batch(features_batch, batch_size=32)`
  (192-209): entry points every call site above uses; `features` is a `(feature_dim,)`
  or `(B, feature_dim)` array — confirms the boundary above.
- `_build_prediction` (159-177): maps `argmax(probs)` to class name/risk/action; the
  frozen 8-class head + open-set UNKNOWN extra head (line 164 `extra = len(probs) -
  len(ATTACK_CLASSES)`) is untouched by anything in this plan.

### 2.3 `core/ai_defense/attack_classifier.py` — one layer above `InferenceEngine`
- `class AttackClassifier` (110-185). `classify(feature_vector)` (130-146) takes a
  **feature vector** (not raw trace) and calls `engine.predict(...)` — same boundary as
  §2.2: the front-end must run further upstream than `AttackClassifier`, wherever raw
  sensor samples are first produced/ingested. `_ensure_engine()` (120-127) lazily builds
  a v1-default `InferenceEngine` unless one is injected — confirms there is no existing
  raw-sample ingestion function in `core/ai_defense/` to modify; a NEW thin wrapper stage
  is required (§4).

### 2.4 Feature extraction
- `models/training_data/generate_dataset.py:206-247` — `batch_power_features(X, feature_version=1)`.
  `X` is `(B, n)` float; internally: FFT (64 bins, peak-normalised), DWT db4 level 3 (8
  energy/entropy cols), 8 raw stats (mean/std/skew/kurt/rms/peak/crest/shape — **these 8 are
  amplitude-sensitive, the direct cause of the RAW-regime failure**), and (feature_version>=2)
  8 spectral-extra descriptors (`_spectral_extra_features`, lines ~150-203). Returns
  `float32`, NaN/Inf-sanitised. `feature_version=2` is what v4/v5 (88-dim) expect;
  `feature_version=1` (80-dim) is v1/v2/v3's shape. **This function is NOT to be modified** —
  the plan's HARD CONSTRAINT ("no feature-extractor change") is enforced by construction:
  the front-end only ever touches its `X` argument before the call, never its body.
- `models/robustness/real_trace_ood.py:33` — `TRACE_LEN = 2000`; `resample_to(raw, n=TRACE_LEN)`
  (line 39) does `np.interp`-based length normalisation — this is the resample stage that
  the affine front-end's docstring says commutes with (raw_frontend.py:120-123 note; also
  restated in `v5rs_raw_eval.py:134-142` `frontend_cohorts`, which explicitly runs
  "front-end FIRST (native length), then resample").
- `models/robustness/evaluate_ood.py` — `Predictor.feature_version` (56-62) is the only
  runtime auto-detection of 80 vs 88 dim; this plan's new stage must NOT duplicate or
  hardcode `feature_version` — it stays orthogonal (front-end changes trace *amplitude*,
  not *length* or *dimensionality*).

### 2.5 Assumption flagged (could not fully verify)
I could not find a genuine "gateway ingests raw ADC/RO samples from a live device" module
anywhere under `gateway/` — every real-time-shaped call site in the repo (`hil_runner.py`,
`evaluate_ood.Predictor`, `v5rs_bridge.py`) is either a simulation/demo or an offline
evaluation harness that GENERATES or LOADS raw traces itself, then calls
`batch_power_features` + `InferenceEngine` directly in the same process. There is no
message-queue/HTTP endpoint in `gateway/api/routes/*.py` observed to accept a raw trace
payload (a scan of `gateway/api/routes/{monitoring,devices,dashboard}.py` would confirm this
before Stage 2 — **do this check first**, since if such an endpoint exists it is the true
integration point and takes priority over the generic wrapper module proposed in §4).

---

## 3. THE CENTRAL DESIGN HAZARD — synthetic-vs-real scale, and its resolution

### 3.1 The hazard, precisely
- The affine transform is calibrated for REAL SILICON RO-count amplitude: `mu_dev≈2859`,
  `sd_dev≈1.48-2.06`, i.e. inputs at scale **~2860 ± 2**.
- V5's 10 gates (`verify_v5_gates.py` / the amended G3/G5/G10 closures) and essentially
  every offline evaluation (`evaluate_robustness.py`, `evaluate_ood.py`,
  `deployment_readiness.py`, `spread_spectrum_eval.py`, `pjdl_eval.py`, …) run entirely on
  **synthetic traces already at the model's native scale**: `gen_normal`/`gen_dpa`/etc.
  produce benign substrate at mean **~1.6**, std **~0.18** (`models/training_data/
  generate_dataset.py`; confirmed again by `synthetic_reference_moments` in
  `raw_frontend.py:132-140`, which reads these exact moments and freezes them as the
  transform's TARGET, `ref_mean=1.6004`, `ref_std=0.1762`).
- If the affine map `x' = (x - 2859.0) * 0.118844 + 1.6004` is applied to a synthetic trace
  already at `~1.6 ± 0.18`, the result is catastrophic: `(1.6 - 2859.0) * 0.118844 + 1.6004
  ≈ -338.3`. Every synthetic gate (V5's 10 gates, RF-1..RF-8's own `raw`/`domain_matched`
  reference regimes, all of `tests/unit/test_ai_*.py`, `tests/security/test_penetration.py`,
  `verify_phase6.py`, `verify_phase7.py`) would regress catastrophically if this transform
  were applied unconditionally in `InferenceEngine`, `AttackClassifier`, or
  `batch_power_features`.
- Conversely, if real silicon traces reach the model WITHOUT the transform, benign FP
  reverts to 1.0 (the exact failure this whole track fixed).
- Therefore the engine MUST know, per call, whether its input is "real silicon, needs the
  affine map" or "synthetic/already-scaled, must NOT be touched" — and get it right every
  single time, because there is no way to auto-recover from a wrong decision in either
  direction (silent detector blindness one way, silent gate regression the other).

### 3.2 Candidate resolution schemes, trade-offs

| # | Scheme | How it decides | Failure mode |
|---|--------|-----------------|---------------|
| A | **Explicit mode/flag at construction (RECOMMENDED)** | Caller passes `frontend: AffineFrontEnd \| None` (or `frontend_calibration_path: str \| None`) to a new wrapper explicitly, at the point where the raw-vs-synthetic distinction is already known (it's a property of the *deployment*, not the data) | Caller forgets to set it → falls back to the SAFE default (`None` = no-op = today's behaviour, i.e. real-silicon benign FP regresses to 1.0, but NO synthetic path is ever touched by mistake). Fails safe toward "no silent corruption of synthetic evaluation," fails loud toward "still need the RAW deployment path wired up," which is visible immediately (benign FP=1.0 is a very loud, very testable failure). |
| B | Auto-detect by input scale (e.g. `if raw.mean() > 100: apply transform`) | Heuristic threshold on the trace's own statistics | Silent and data-dependent: a real device recalibrated to a different DC (drift, different board, different RO ring count) could sit *below* the threshold and silently skip normalization (real benign FP → 1.0 with no warning); conversely a pathological synthetic augmentation with an accidentally large offset could silently get "corrected" into wrong territory. Worse: any future synthetic generator change could cross the threshold and start silently mis-normalizing every gate — an invisible time-bomb for the whole evaluation suite. REJECTED. |
| C | Presence of a calibration file on disk (`if Path("vlsi/reports/frontend_calibration.json").exists(): apply`) | Ambient global file-system state | Implicit and non-local: importing `raw_frontend` in a test environment that happens to have the checked-in calibration JSON on disk (it IS committed to the repo) would silently start transforming EVERY caller's traces, including all synthetic gate re-runs done from a full repo checkout. This is the most dangerous option — it makes correctness depend on cwd/repo-layout rather than on an explicit, auditable decision. REJECTED as the sole mechanism (see below: it MAY be layered on top of A as a resolver, not as the gate itself). |
| D | Bypass sentinel value (e.g. reserved `NaN`/magic mean to mean "skip me") | In-band signalling in the data | Fragile, indistinguishable from real numerical edge cases (a genuinely degenerate/flat capture), and undocumentable for the patent/paper (an in-band sentinel is not how a deployed embedded sensor pipeline should signal domain). REJECTED. |

**Recommendation: A, explicit mode, with two structural safeguards on top:**
1. **Default is always "off" (no-op).** The new wrapper function/class defaults its
   `frontend` parameter to `None`; `None` must be a literal identity pass-through, verified
   byte-for-byte against not calling the wrapper at all (see FD-6 in §7). This guarantees
   every existing synthetic call site (`hil_runner.py`, `evaluate_ood.Predictor`,
   `deployment_readiness.py`, all `tests/*`, all `verify_*.py`) is untouched unless it is
   EXPLICITLY edited to pass a `frontend=` argument — which none will be, per the additive
   constraint.
2. **The ONLY caller that is ever wired to pass a non-`None` frontend is a new, clearly
   named real-silicon entry point** (§4), never `InferenceEngine`, `AttackClassifier`, or
   `batch_power_features` themselves. This makes the on/off decision a property of *which
   function you called*, which is auditable in a code review and in the patent write-up
   ("the classifier itself is domain-agnostic; the real-silicon deployment wrapper is the
   only caller that supplies device calibration"), rather than a property of runtime data
   inspection that could silently misfire.

Scheme C (calibration-file presence) is explicitly REJECTED as the top-level gate, but its
existence is still load-bearing in a secondary, narrower way: once scheme A has decided
"yes, apply a front-end," *which* calibration file to load for *which device* is resolved
from an explicit `--frontend <path>` / `frontend_calibration_path=` argument (never an
ambient default path), so file *content* errors (missing/malformed/wrong-board — §3.3) are
still fully bounded by an explicit, named argument the caller supplied on purpose.

### 3.3 Missing / malformed / wrong-board calibration file
- **Missing file**: `AffineFrontEnd.from_calibration_file` (raw_frontend.py:90-96) calls
  `Path(path).read_text()`, which raises `FileNotFoundError` if the path does not exist.
  The new wrapper (§4) must NOT swallow this — a missing calibration file means "we do not
  know this device's amplitude," and defaulting silently to no-op would reproduce the
  benign-FP-1.0 failure with zero signal. **Decision: fail loud (raise), never silently
  fall back to the identity transform**, because a silent fallback here is operationally
  indistinguishable from a correctly-configured "off" device and would be undetectable in
  production telemetry until someone manually audits false-positive rates.
- **Malformed file** (missing keys, non-numeric values, truncated JSON): `json.loads` /
  the `float(d["mu_dev"])` etc. casts (lines 92-96) raise `KeyError`/`ValueError`/
  `json.JSONDecodeError` naturally — same fail-loud policy applies; do not add a
  try/except that downgrades to no-op.
- **Wrong board's calibration file** (e.g. board A's `mu_dev=2859` applied to board B whose
  true DC is, say, 2920): this is the hardest case because it does NOT raise — the
  transform runs, produces numbers, and the model scores them. This is precisely what the
  `CALIB_DRIFT` flag is for (raw_frontend.py `drift_flags`, lines 75-78): if
  `|window.mean() - mu_dev| > drift_k * sd_eff` (default `drift_k=8.0`), the flag fires.
  **But `CALIB_DRIFT` is advisory only — it never alters the transform (by design, to stay
  non-adaptive/attack-blind) and it never touches the model's decision.** A wrong-board
  file can therefore silently degrade detection quality (shifted/mis-scaled input →
  degraded but not obviously broken predictions) while `CALIB_DRIFT` merely logs a warning
  that an operator must act on. This is a genuine, currently-unmitigated operational risk;
  §4.4 specifies the minimum required handling (log at ERROR not DEBUG, surface the flag
  rate in every prediction batch's metadata, and require the calibration file's
  `board_serial` field to be checked against a caller-supplied expected board id whenever
  one is available — a NEW, additive check, not present in `raw_frontend.py` today).
- **Stale calibration (temperature/voltage drift over time)**: same mechanism —
  `CALIB_DRIFT` will fire increasingly often as drift accumulates past `8*sd_eff`, but the
  transform keeps using the stale `mu_dev`/`sd_dev` until a human recalibrates
  (`calibrate_frontend.py` is a manual, versioned, checked-in artifact — there is no
  automatic recalibration path, deliberately, per `RAW_AMPLITUDE_OFFSET_FIX_PLAN.md`
  §5.5 "recalibrate only on CALIB_DRIFT flags or board/bitstream change"). This plan does
  not add auto-recalibration (that would reintroduce Option D from
  `RAW_AMPLITUDE_OFFSET_FIX_PLAN.md`'s original candidate table — an attacker-poisonable,
  non-deterministic online estimator) — it only makes the drift signal impossible to ignore
  operationally (§4.4, §8).

---

## 4. Design

### 4.1 Integration point (exact)
A **new, additive module** `core/ai_defense/raw_ingest.py` (name chosen to sit next to
`inference_engine.py`/`attack_classifier.py` without touching either) exposing:

```python
def features_from_raw(raw: np.ndarray,
                       feature_version: int = 2,
                       frontend: "AffineFrontEnd | None" = None,
                       expected_board_serial: str | None = None,
                       ) -> tuple[np.ndarray, dict]:
    """raw (B, n) or (n,) RO-count / power-proxy samples -> (B, feature_dim) features.

    frontend=None (default): byte-identical to calling
      models.training_data.generate_dataset.batch_power_features(raw, feature_version)
      directly -- NO-OP, used by every synthetic/offline call site unchanged.

    frontend=<AffineFrontEnd>: applies frontend.transform(raw) BEFORE resample/feature
      extraction (real-silicon deployment path only). Returns (features, meta) where
      meta = {"calib_drift_flags": ndarray[bool], "calib_drift_rate": float,
              "frontend_meta": frontend.meta(), "board_serial_match": bool | None}.
    """
```
This function is the ONLY new call-graph edge into `raw_frontend.py` from production code
(`core/ai_defense/`). It sits strictly between "raw trace acquisition" and
`batch_power_features` (§2.2's boundary finding) — i.e. exactly where `hil_runner.py:166-168`
and `evaluate_ood.Predictor` currently call `batch_power_features` directly. It NEVER calls
`InferenceEngine` or `AttackClassifier` itself — those stay 100% unaware that a front-end
exists, preserving "no change to the model's decision boundary" and "no feature-extractor
change" literally (the extractor function itself is called with unmodified signature; only
its input array differs).

Ordering inside `features_from_raw`, when `frontend` is not `None`:
```
raw (native length, e.g. per-encryption RO sequence)
  -> frontend.transform(raw)                      # affine, native length
  -> models.robustness.real_trace_ood.resample_to(., TRACE_LEN=2000)   # length norm
  -> batch_power_features(., feature_version)      # UNCHANGED function, UNCHANGED signature
```
This matches `v5rs_raw_eval.py:134-142` (`frontend_cohorts`) exactly, which already
establishes and documents this ordering ("front-end FIRST (native length), then resample —
deployment order"). §8 covers why order does not matter mathematically but does matter for
which native length the drift check operates on.

### 4.2 Config / calibration loading — no ambient defaults
- A **new, thin CLI/config loader** `core/ai_defense/raw_frontend_config.py` (or a
  function inside `raw_ingest.py` if kept to one file — decide at implementation time,
  default to one file for the smaller footprint) reads an EXPLICIT path (constructor
  argument, CLI flag, or env var **only if explicitly passed to a constructor by the
  caller — never read from `os.environ` implicitly at import time**, to avoid the
  ambient-file hazard of Option C in §3.2) and returns `AffineFrontEnd.from_calibration_file(path)`.
- No default calibration path is ever assumed. Every entry point that wants the real-silicon
  behavior must be handed a concrete path (or an already-constructed `AffineFrontEnd`) by
  its caller — e.g. a new `hil_runner.py`-style demo function
  `hil_attack_detection_real_silicon(calibration_path=...)` (additive, alongside the
  existing synthetic `hil_attack_detection`, never replacing it).
- Multi-device / multi-board: `frontend_calibration.json` already carries `board_serial`
  (calibrate_frontend.py:89 `"board_serial": "Digilent 210292B578F2A (…)"`). The new loader
  requires callers that know their target board to pass `expected_board_serial=` to
  `features_from_raw`; if the loaded calibration's `board_serial` does not match, this is
  logged at **ERROR** (not silently ignored, not a hard failure — some deployments may
  intentionally share a calibration across nominally-identical boards, so this is a WARN-tier
  operational signal, `board_serial_match: False` in the returned meta, not an exception).
  For genuinely MULTIPLE distinct boards in one fleet, the calling deployment code (not this
  module) is responsible for maintaining a `{board_serial: calibration_path}` registry and
  selecting the right `AffineFrontEnd` per device before calling `features_from_raw` — this
  plan does NOT build a fleet-wide calibration registry service (out of scope; flag as an
  open question, §11).

### 4.3 Error handling (restated precisely from §3.3)
- Missing/malformed calibration file → **raise**, at load time (fail fast, before any
  traces are processed), never inside the per-window hot path.
- `frontend=None` → identity no-op, always succeeds, always available (this is what keeps
  every existing test/gate/harness untouched — see FD-6).
- Divide-by-near-zero (`sd_dev` collapsing near 0 on a degenerate calibration capture) is
  already handled inside `raw_frontend.py` by `sd_floor` (`sd_eff = max(sd_dev, sd_floor)`,
  default `0.5`) — this plan does not touch that logic, only surfaces the RF-8 sweep
  evidence in its own gate list (FD-9).
- `CALIB_DRIFT` flags are attached to `meta["calib_drift_flags"]` on every call and MUST be
  logged via `loguru.logger.warning` (matching `inference_engine.py`'s existing `logger`
  usage style) whenever `flags.any()` is true, with the flagged rate — never only returned
  silently in the dict for a caller who doesn't check it.

### 4.4 Logging
- Reuse the existing `loguru` logger already imported in `inference_engine.py` (line 22)
  and `attack_classifier.py` (line 15) for consistency; `raw_ingest.py` adds its own
  `from loguru import logger`.
- On `CALIB_DRIFT` fire: `logger.warning(f"CALIB_DRIFT: {n_flagged}/{n} windows exceed "
  f"drift threshold (board={frontend.meta().get('board_serial','?')}); recalibration "
  f"recommended")`.
- On board-serial mismatch: `logger.error(...)` — one-time per `features_from_raw` call,
  not per-window (avoid log-flooding).
- Never log raw calibration constants at DEBUG-flood volume inside a hot per-window loop
  (mirrors the known `inference_engine.py:188-189` "latency >10ms" DEBUG-log gotcha already
  documented in `vlsi/ENG_NOTES.md`'s A.2/A.3 GOTCHAS section — 1k+ log lines from a
  per-trace loop is a known nuisance in this repo).

### 4.5 Multi-device / multi-board handling
Summarized from §4.2/§3.3: (a) one calibration JSON per physical board, versioned and
checked in per-device (never overwritten in place — already stated in
`RAW_AMPLITUDE_OFFSET_FIX_PLAN.md` §5.5); (b) `board_serial` field is the identity anchor;
(c) this plan's new code checks but does not enforce that identity (WARN-tier, not a hard
gate) because some fleets may deliberately share one calibration across identical boards
from the same fab lot; (d) a fleet-wide registry mapping device IDs → calibration file paths
is explicitly OUT OF SCOPE and listed as an open question (§11).

---

## 5. File-by-file change list

| File | NEW / TOUCHED | Additive or behavior-changing |
|------|----------------|-------------------------------|
| `core/ai_defense/raw_ingest.py` | **NEW** | Additive (nothing imports it by default) |
| `core/ai_defense/raw_frontend_config.py` (or folded into the above) | **NEW** (optional, decide at impl time) | Additive |
| `hw_sim/hil_runner.py` | **TOUCHED** | Additive only: add a new function e.g. `hil_attack_detection_real_silicon(calibration_path)` alongside the existing `hil_attack_detection` (untouched); do not alter `main()`'s default call graph |
| `vlsi/sca/v5rs_bridge.py` | none (already done in STEP 2) | n/a |
| `vlsi/sca/raw_frontend.py` | none | n/a — reused as-is, not modified |
| `models/training_data/generate_dataset.py` | **none** | Explicitly NOT touched (hard constraint) |
| `core/ai_defense/inference_engine.py` | **none** | Explicitly NOT touched (hard constraint) |
| `core/ai_defense/attack_classifier.py` | **none** | Explicitly NOT touched |
| `models/robustness/evaluate_ood.py` | **none** | Explicitly NOT touched |
| `models/trained/zerotrust_ai_v5.h5` | **none** | FROZEN, verified every stage |
| `tests/unit/test_raw_ingest.py` | **NEW** | Additive — new unit tests only, no existing test file edited |
| `vlsi/ENG_NOTES.md` | **TOUCHED** | Additive (append-only new section, per existing convention) |
| `FRONTEND_DEPLOYMENT_EXECUTION_REPORT.json` (or similar, under `vlsi/reports/` or `models/robustness/reports/`) | **NEW** | New evidence artifact for the FD gates |

No file under `models/trained/`, `models/training_data/`, `core/ai_defense/inference_engine.py`,
`core/ai_defense/attack_classifier.py`, or `models/robustness/evaluate_ood.py` is modified at
any stage of this plan.

---

## 6. Staged execution order

Each stage is independently verifiable and independently revertible (`git revert` /
`git checkout -- <file>` for uncommitted work, since nothing is committed until all gates
pass per the HARD CONSTRAINTS).

### Stage 0 — Freeze check (before touching anything)
```powershell
$md5Before = (Get-FileHash "models\trained\zerotrust_ai_v6.h5" -Algorithm MD5).Hash.ToLower()
if ($md5Before -ne "9379447d2f3aad9d366f64db994389df") { throw "FD-0 FAIL: model md5 mismatch before start" }
python vlsi\sca\model_fingerprint.py models\trained\zerotrust_ai_v6.h5
```
Expect the sha256 `2d5e3fde8a029b30edf620084f323531dd27739537176666bd05560aad7d7e65`,
408,277 params, 24 layers.

**CANONICAL WEIGHT-FINGERPRINT METHOD (fixed 2026-07-26, C2.2).** FD-2 is only a
gate if it is reproducible, so the method is now code, not prose —
`vlsi/sca/model_fingerprint.py`:

    load_model(path, compile=False)   # StopGradient registered via core.ai_defense.sg_layer
    h = sha256(); for w in m.get_weights(): h.update(w.tobytes())

Note this is exactly the snippet the pre-C2.2 version of this plan specified, and
it does NOT reproduce the old pinned v5 value — see the CORRECTION in the header.
Any future TF/Keras upgrade that changes `get_weights()` ordering will change this
digest **without the file md5 changing**; that is a method drift to re-pin, not an
integrity failure. The file md5 is the authoritative anchor.

Rollback: n/a (read-only stage).

### Stage 1 — `core/ai_defense/raw_ingest.py` skeleton + unit tests, no wiring yet
> **EXECUTED 2026-07-26 — `core/ai_defense/raw_ingest.py` + `tests/unit/test_raw_ingest.py`,
> 20 tests, all PASS.** Two deliberate departures from the literal spec, both tightening it:
> (a) `feature_version` defaults to `None` → `active_feature_version()` rather than a
> hardcoded `2`, per Workstream §1 invariant 11 — the plan predates that invariant;
> (b) `frontend=` also accepts a calibration *path*, which is what makes the FD-10
> `board_serial` check reachable at all (an `AffineFrontEnd` instance does not carry the
> serial). `raw_frontend_config.py` was folded into the one file, as §4.2 allows.
> The module never reads `os.environ` — asserted by a test, so the §3.2-scheme-C
> ambient-switch-on hazard cannot creep back in.
Write `features_from_raw` (§4.1) and unit tests in `tests/unit/test_raw_ingest.py` proving:
(a) `frontend=None` output is byte-identical (`np.array_equal`) to calling
`batch_power_features` directly on the same raw input; (b) `frontend=<AffineFrontEnd>`
reproduces `v5rs_raw_eval.py`'s `frontend_cohorts` numbers on the same fixture data;
(c) missing-file / malformed-file raise; (d) `CALIB_DRIFT` meta surfaces correctly.
```powershell
python -m pytest tests\unit\test_raw_ingest.py -v
```
Rollback: delete the two new files; nothing else references them yet.

### Stage 2 — demo/integration wiring in `hw_sim/hil_runner.py`
> **EXECUTED 2026-07-26 — `hil_attack_detection_real_silicon(calibration_path,
> expected_board_serial=None)` added; `hil_attack_detection` and `main()` untouched, so the
> default HIL run is unchanged.** It runs the held-out REAL captures (run06/08/11, 91 windows)
> through `features_from_raw` → v6, and deliberately reports the **uncalibrated control**
> beside the calibrated result — the FP=1.0 failure is the reason this stage exists and a
> demo that hid it would be worthless as evidence:
> `benign_fp 0.011 · dpa_any_attack_recall 1.0 · uncalibrated_control_fp 1.0 ·
> calib_drift_rate 0.0 · board_serial_match true`.
>
> Note (not a regression, pre-existing): single-trace latency on this path is ~87 ms because
> `InferenceEngine` is loaded from the **Keras h5**, not TFLite. The p99 SLO of 10 ms is met
> by the TFLite path that `verify_v5_gates.py` G7 measures (2.54 ms). Serving v6 on real
> hardware needs the TFLite artefact — and **never an fp16 conversion** (§1 invariant 10).
Add `hil_attack_detection_real_silicon(calibration_path)` alongside the existing function.
```powershell
python -m pytest tests\integration\ -k hil -v
python hw_sim\hil_runner.py     # existing default main() must be byte-identical in output shape
```
Rollback: `git diff hw_sim/hil_runner.py` should show only additive new function + its call
in `main()` guarded so default behavior (without the new function invoked) is unchanged;
revert the file if not additive.

### Stage 3 — synthetic-path no-regression proof (the scale-hazard gate, FD-6/FD-7)
> **EXECUTED 2026-07-26 — `pytest tests/ -q` → 365 passed / 0 failed** (320 baseline
> + 25 from C2.1 + 20 from Stage 1); `verify_v5_gates.py` → **10/10 PASS, unchanged**;
> `v5rs_raw_eval.py` re-run on v6 → RF-1..RF-8 + unit_tests all PASS. The committed v5
> evidence (`v5rs_raw_frontend.json` `d57aeabb…`, `v5rs_realsilicon.json` `0dddd6e5…`,
> `frontend_calibration.json` `75708a2b…`) was verified untouched: the v6 run writes to
> `v5rs_raw_frontend_zerotrust_ai_v6.json`, so no run can clobber another model's evidence.
```powershell
python -m pytest tests\ -q
python verify_v5_gates.py         # must still report the same 10-gate result as committed
python vlsi\sca\v5rs_raw_eval.py  # must still reproduce vlsi/reports/v5rs_raw_frontend.json byte-for-byte (diff against committed copy)
```
Compare `Get-FileHash` of the regenerated `vlsi\reports\v5rs_raw_frontend.json` against the
committed one; if TEXT differs only in a `created`/timestamp field, diff field-by-field
instead of file-hash (see §8, "eval reruns are not byte-identical when they embed a
timestamp" pitfall).
Rollback: if any regression appears, the wiring in Stage 2 is reverted; Stage 1's module
stays (it caused no regression by construction, since nothing calls it yet by default).

### Stage 4 — real-silicon path re-verification through the new wrapper
> **EXECUTED 2026-07-26 — the held-out eval windows (run06/08/11, never used for
> calibration) go through `features_from_raw` and land byte-identical to the offline
> bridge ordering** (`transform` at native length → `resample_to(2000)` → extract),
> asserted with `np.array_equal` in `test_frontend_matches_the_offline_bridge_ordering`
> so a future reordering fails in CI rather than in the field. FD-7 re-measured through
> the NEW wrapper: **benign FP 0.011 ≤ 0.02**, DPA recall 1.0.
```powershell
python -c "
from core.ai_defense.raw_ingest import features_from_raw
from vlsi.sca.raw_frontend import AffineFrontEnd
import json, numpy as np
fe = AffineFrontEnd.from_calibration_file('vlsi/reports/frontend_calibration.json')
# use the SAME held-out eval windows v5rs_raw_eval.py uses, not calibration windows
"
python vlsi\sca\v5rs_raw_eval.py    # re-run; RF-1..RF-8 must still ALL PASS
```
Rollback: revert `raw_ingest.py`'s transform-invocation code only; the calibration JSON and
`raw_frontend.py` are untouched read-only dependencies.

### Stage 5 — model integrity re-verification + commit gate
> **EXECUTED 2026-07-26 — all five frozen artefacts md5-identical before and after
> every stage** (v1 `9a2f8f4b…`, v5 `ed267812…`, v5 tflite `faf9e423…`, v6
> `9379447d…`, v6 tflite `764bee4e…`), and the v6 weight sha256 re-reproduced under
> the canonical method: `2d5e3fde…`, 408,277 params, 24 layers. Local commit only.
```powershell
$md5After = (Get-FileHash "models\trained\zerotrust_ai_v6.h5" -Algorithm MD5).Hash.ToLower()
if ($md5After -ne "9379447d2f3aad9d366f64db994389df") { throw "FD-1 FAIL: model md5 changed" }
```
Guard v1 and v5 in the same sweep (Workstream §1 invariant 3): v1
`9a2f8f4b…`, v5 `ed267812…`, v5 tflite `faf9e423…`, v6 tflite `764bee4e…`.
Re-run the Stage-0 weight-sha256 snippet; compare. Only after Stage 5 passes AND all FD gates
(§7) are green does this plan authorize a commit (still LOCAL ONLY, no push).

---

## 7. Acceptance gates (FD-1..FD-11)

> **ALL ELEVEN PASS, 2026-07-26.** Machine-readable evidence:
> `vlsi/reports/frontend_deployment_execution.json`.

| Gate | Requirement | Pass threshold |
|------|-------------|-----------------|
| FD-1 | Model file integrity | md5(`zerotrust_ai_v6.h5`) == `9379447d2f3aad9d366f64db994389df` before AND after every stage; v1/v5 artefacts unchanged in the same sweep |
| FD-2 | Model weight fingerprint | `vlsi/sca/model_fingerprint.py` reports sha256 == `2d5e3fde8a029b30edf620084f323531dd27739537176666bd05560aad7d7e65`, 408,277 params, 24 layers, before AND after (canonical method — see Stage 0) |
| FD-3 | v6's gate set still passes | v6's committed gate evidence (10/10 + PJDL 12/12 + AM blockers, `V6_AUX_GATE_LEDGER.md`) reports identical pass/amendment status — no new failures. **Re-pointed from "V5's 10 gates" in C2.2.** |
| FD-4 | RF-1..RF-8 still pass **against v6** | `vlsi/sca/v5rs_raw_eval.py` (defaults to v6) reports `gates` all `True` → `vlsi/reports/v5rs_raw_frontend_zerotrust_ai_v6.json`. **RE-MEASURED 2026-07-26, not re-asserted (§1.5.5): ALL 9 PASS.** |
| FD-5 | Synthetic path byte-identical / no-op proof | For every existing synthetic call site (`hil_attack_detection`, `Predictor.distribution`, every `tests/unit/test_ai_*.py`), output with the new module either unused, or used with `frontend=None`, is `np.array_equal`/deep-equal to pre-change output on a fixed seed **PASS 2026-07-26: 365 passed / 0 failed** (320 baseline + 25 C2.1 + 20 C1); no existing call site was edited, so every synthetic path is unchanged by construction. |
| FD-6 | `features_from_raw(raw, fv, frontend=None)` == `batch_power_features(raw, fv)` | exact array equality, not just close — this is the hazard-mitigation proof from §3 **PASS 2026-07-26**, `np.array_equal` — asserted in `test_raw_ingest.py::test_frontend_none_is_byte_identical` AND re-proved out-of-pytest in a fresh process for the execution report. |
| FD-7 | Real path FP holds on v6 | `v5rs_raw_eval.py`'s `raw_frontend.NO_ATTACK.false_positive_rate` `<= 0.02` (RF-2 bar) on the same held-out eval runs, through the NEW wrapper path. **RE-MEASURED on v6 2026-07-26: `0.011`, DPA recall `1.0`, switching FP `0.0` — identical to v5, which is expected since v6 is frozen-v5 + an aux gate, but it was MEASURED, not assumed.** |
| FD-8 | Determinism | Two consecutive runs of Stage 4 with the same calibration file and same input produce bit-identical `features_from_raw` output and identical `calib_drift_flags` **PASS 2026-07-26** on the real held-out windows: features and `calib_drift_flags` both bit-identical across consecutive calls. |
| FD-9 | Missing/corrupt-calibration behavior | Passing a nonexistent path raises `FileNotFoundError`; a malformed JSON (e.g. missing `mu_dev` key) raises `KeyError`/`ValueError`; NEITHER silently returns a no-op result — asserted by a dedicated unit test (`test_raw_ingest.py::test_missing_calibration_raises`, `::test_malformed_calibration_raises`) **PASS 2026-07-26** — 4 tests: missing path, missing `mu_dev`, truncated JSON, and an explicit `test_a_broken_calibration_never_degrades_to_a_no_op`. |
| FD-10 | Board-serial mismatch surfaced | Loading a calibration file with a `board_serial` different from `expected_board_serial=` returns `meta["board_serial_match"] == False` and logs at ERROR — never raises, never silently passes **PASS 2026-07-26** — 4 tests, including that a mismatch still transforms (WARN-tier, shared-lot fleets keep working) and that the ERROR log actually fires. |
| FD-11 | No regression in full test suite | `python -m pytest tests\ -q` passes the pre-change baseline plus only newly added tests. **Baseline recorded 2026-07-26 at commit `1862ad2`: 320 passed.** (After C2.1: 345 passed = 320 + 25 new, 0 regressions.) |

---

## 8. Problems you will hit and how to fix them

**(1) Applying the affine map to already-normalized synthetic data.**
Symptom: any offline gate/test that generates synthetic benign traces (`gen_normal`, etc.,
mean~1.6) suddenly reports garbage predictions (huge negative feature values, everything
classified as one class) after this change lands.
Root cause: `frontend` was accidentally set to non-`None` on a call site that should stay
synthetic (violates §3's central hazard).
Fix: audit every call site touched in Stage 2/3; `frontend` must default to `None` and be
threaded explicitly only through the new real-silicon demo function. Add FD-6 as an
automated regression test, not a manual check.
Detect early: run the full `pytest` suite (FD-11) immediately after Stage 1, before Stage 2
wiring — if it's still green with the new module merely IMPORTED but unused, you know the
default is safe; only Stage 2's wiring can introduce this bug.

**(2) float32/float64 precision loss on a large DC subtract.**
Symptom: sub-LSB structure in the real trace (the actually informative ripple, std <2 LSB
riding on DC ~2860) disappears after the transform — `transform()` output has anomalously
low variance or looks quantized.
Root cause: computing `(x - mu_dev)` in float32 loses precision because float32 has ~7
significant decimal digits; `2859.001 - 2859.0` in float32 can round to 0 or a coarse
multiple, destroying the very information the transform exists to preserve.
Fix: `raw_frontend.py:72` already does `np.asarray(raw, dtype=np.float64)` before the
subtract, and only casts to float32 at the very end (`.astype(np.float32)` line 73) — this
is CORRECT and must NOT be "simplified" to float32 throughout during integration.
Verify: `v5rs_raw_eval.py`'s `unit_tests` (`f64_ok` check, lines 93-97 of `raw_frontend.py`'s
companion test) already asserts sub-LSB structure survives; re-run it as part of FD-4/FD-8
and do not touch this dtype path when wiring `raw_ingest.py`.
Detect early: a quick manual check — feed a trace with a synthetic 1e-3 LSB alternating
perturbation through the NEW wrapper and confirm `xt.std() > 0` (mirrors
`v5rs_raw_eval.py::unit_tests`'s `fine`/`ft` check).

**(3) The `run*.csv` glob trap in `v5rs_bridge.py` (window-count drift).**
Symptom: re-running `v5rs_bridge.py` (flagless or with `--frontend`) after this plan's work
reports a DIFFERENT `n_windows` (e.g. 213 instead of the committed 183), and a naive diff
against the committed report looks like a regression.
Root cause: `v5rs_bridge.py:65` does `glob.glob(str(FACTOR3 / "run*.csv"))` — an
undocumented later capture (`run20.csv`, confirmed present in `vlsi/reports/
factor3_runs/`) silently joins the glob and changes window
counts. This is a DATA change, not a code regression.
CORRECTION (2026-08-02, §4.8 L6): `run20.csv` is **TRACKED** — committed in f16c5be. This
paragraph and `vlsi/ENG_NOTES.md` both called it untracked; the glob hazard itself is
unchanged. `load_real_sequences(files=...)` can now pin an explicit set (§4.8 L2), and the
directory holds 11 captures as of 2026-08-02.
Fix: before comparing any bridge/eval rerun against a committed baseline, first check
`git status --porcelain vlsi/reports/factor3_runs/` for untracked `run*.csv` files and
either (a) move them out of the directory temporarily for the comparison, or (b) diff only
the CALIB_ALLOWLIST/EVAL_RUNS-scoped runs (`v5rs_raw_eval.py` already restricts itself to
`load_eval_sequences()` over the fixed `EVAL_RUNS` list, not a glob — prefer comparing
against THAT script's output for regression purposes, not the glob-based bridge).
Detect early: run `git status --porcelain vlsi/reports/factor3_runs/` as a standing
pre-check in every stage's verification command; treat any output as a stop-and-look signal
before drawing regression conclusions.

**(4) Windows PowerShell 5.1 pitfalls.**
- No `&&`/`||` — chain commands with `;` or `if ($?) { ... }` (see the environment note).
  Any verification "command list" copy-pasted from Linux docs (this repo's own
  `RAW_AMPLITUDE_OFFSET_FIX_PLAN.md` examples are Python, safe; but ad hoc `cmd1 && cmd2`
  snippets are NOT) must be rewritten.
- `2>&1` on a native exe (e.g. `python foo.py 2>&1`) wraps stderr lines as
  `NativeCommandError` objects and can flip `$?` to `$false` even on exit code 0 — never
  redirect stderr this way when checking a script's exit status; let stderr print
  naturally and check `$LASTEXITCODE` instead.
- `Set-Content`/`Add-Content` default to the system ANSI codepage, not UTF-8 — any new
  report-writing code in `raw_ingest.py` must use `Out-File -Encoding utf8` if written from
  PowerShell, or (preferred, matching the existing Python convention already used
  throughout `raw_frontend.py`/`calibrate_frontend.py`/`v5rs_raw_eval.py`, e.g.
  `OUT.write_text(json.dumps(doc, indent=2), encoding="utf-8")`) always pass
  `encoding="utf-8"` explicitly to Python's `Path.write_text`. Omitting it on Windows lets
  Python fall back to the locale encoding (often `cp1252`), silently mangling any em-dash or
  non-ASCII character in report text into mojibake — this repo's own docs use em-dashes
  extensively (see this very file), so this WILL bite if a new report-writer forgets
  `encoding="utf-8"`.
- Detect early: `Get-Content <newfile.json> -Encoding Byte -TotalCount 3` and check for a
  UTF-8 BOM/absence-of-BOM consistent with the other committed JSON reports; or simply
  `python -c "import json; json.load(open('file.json', encoding='utf-8'))"` — if it raises
  `UnicodeDecodeError`, the encoding was wrong at write time.

**(5) TensorFlow/Keras reload nondeterminism and `compile=False`.**
Symptom: re-loading `zerotrust_ai_v5.h5` twice (e.g. once in Stage 0's freeze check, once in
`Predictor`/`InferenceEngine`) prints different warnings, or a naive `tf.keras.models.load_model`
without `compile=False` tries to rebuild an optimizer state that doesn't matter for inference
and can be slow or emit spurious warnings.
Root cause: `InferenceEngine._load_keras` (line 113-116) calls `tf.keras.models.load_model(path)`
WITHOUT `compile=False` today — this is existing behavior, not something to "fix" as part
of this plan (out of scope; do not touch `inference_engine.py`). For the plan's OWN
freeze-check snippets (Stage 0, Stage 5), always pass `compile=False` (as shown in §6) since
those are read-only integrity checks that must not depend on optimizer reconstruction
succeeding.
Fix/detect early: weight-fingerprint checks (`get_weights()` + sha256) are order-stable
across reloads because Keras preserves layer order deterministically from the H5 file; if a
fingerprint check ever produces a DIFFERENT hash across two consecutive loads with no file
change, that is a genuine red flag (broken environment), not expected TF nondeterminism —
report it, don't paper over it with a "close enough" comparison.

**(6) Calibration/eval leakage.**
Symptom: FD-7's `0.011` FP number looks suspiciously perfect, or improves when re-measured.
Root cause: accidentally evaluating `features_from_raw`'s wiring on the SAME runs used to
build `frontend_calibration.json` (`run01/02/03`) instead of the disjoint `EVAL_RUNS`
(`run06/08/11`).
Fix: reuse `vlsi/sca/calibrate_frontend.py`'s `CALIB_ALLOWLIST`/`EVAL_RUNS` constants (import
them, do not re-type the run names) in any new Stage-4 verification script, and keep the
`assert not (set(CALIB_ALLOWLIST) & set(EVAL_RUNS))` pattern already present in
`calibrate_frontend.py:58`.
Detect early: log which run files were used in every new report and cross-check against
the constants at gate-check time (mirrors RF-6).

**(7) Divide-by-near-zero when `sd_dev` collapses.**
Symptom: gain (`ref_std / sd_eff`) explodes if a future recalibration is run on a nearly
constant (near-zero-variance) capture.
Root cause: already mitigated by `sd_floor` (default 0.5) in `raw_frontend.py`; this is only
a risk if a FUTURE recalibration script bypasses `calibrate()`/`robust_scale()` and computes
`sd_dev` some other way.
Fix: this plan's new code never recomputes `sd_dev`; it only ever LOADS an already-calibrated
`AffineFrontEnd` via `from_calibration_file`. No new divide-by-zero surface is introduced.
Detect early: the existing RF-8 sd_floor sweep (`v5rs_raw_eval.py`) already covers this; rerun
it as part of FD-4 rather than writing a new test.

**(8) Drift after temperature/voltage change.**
Symptom: `CALIB_DRIFT` flag rate creeps up over a deployment's lifetime; eventually benign FP
starts rising even though `raw_frontend`'s gate numbers looked perfect at calibration time.
Root cause: RO ring frequency is temperature/voltage-sensitive (documented extensively in
`vlsi/ENG_NOTES.md`'s V8.4 real-silicon notes — "the fast 16x 3-stage (~800MHz) rings…").
Fix: this plan does NOT auto-recalibrate (§3.3) — it only guarantees the drift signal is
loud (ERROR-tier log, `meta["calib_drift_rate"]` surfaced to every caller). Operationally,
a deployment must monitor this rate and trigger a manual recalibration campaign
(`calibrate_frontend.py`) when it crosses a threshold — this plan stops at "surface the
signal," per the non-adaptivity design constraint; automating the recalibration trigger is
future work (§11).
Detect early: include `calib_drift_rate` in whatever telemetry/report the deployment path
emits from day one, even if nothing consumes it yet — retrofitting telemetry after a
silent-degradation incident is much harder than shipping the field unused.

**(9) Ordering: affine before resample vs after.**
They mathematically COMMUTE (affine map + linear interpolation `resample_to` commute
because `resample_to` is itself a linear operator on the samples, and an affine map is
linear-plus-constant — applying the constant shift before or after a linear resampling
produces the same result up to the interpolation's own boundary effects, which are
identical either way since the transform doesn't change trace length). This plan follows
"front-end FIRST, native length, then resample" (§4.1) to match `v5rs_raw_eval.py`'s already
-validated and gate-tested ordering exactly — but be aware `CALIB_DRIFT`'s `drift_flags`
must run on the NATIVE-length raw window (before resample), because `mu_dev`/`sd_dev` were
calibrated on native-length per-encryption RO sequences, not on 2000-sample resampled ones;
running `drift_flags` on a resampled trace would silently change its false-fire rate (more
resample points if native length < 2000, e.g. `WIN_LEN=128` → `TRACE_LEN=2000`, changes the
window mean's variance under CLT, subtly shifting when the `K*sd_eff` threshold fires).
Detect early: `v5rs_raw_eval.py:152` (`eval_frontend_regime`) already calls
`fe.drift_flags(raw_windows)` on the pre-resample `raw_windows` — copy this exact call
order into `raw_ingest.py`, do not refactor it to run post-resample "for convenience."

**(10) Silently loading the wrong board's calibration file.**
Already covered in depth in §3.3/§4.5/FD-10. Restated here as an operational checklist item
because it is the single easiest mistake to make when a fleet grows past one board: always
pass `expected_board_serial=` explicitly at every real-silicon call site, never rely on "we
only have one calibration file so it must be right."

**(11) Report-rerun non-determinism from embedded timestamps.**
Symptom: Stage 3's "byte-for-byte" comparison of `v5rs_raw_frontend.json` fails even though
nothing meaningful changed.
Root cause: some reports (not `v5rs_raw_frontend.json` itself, which has no timestamp field
today, but any NEW report this plan adds) may embed a wall-clock `created` timestamp field
that differs on every run by construction.
Fix: any NEW report this plan writes should either omit wall-clock timestamps from the
byte-compared subset, or the verification script should diff the JSON with that one field
stripped/normalized before comparing (`json.load` both, pop the `created`/timestamp key,
then `json.dumps(..., sort_keys=True)` compare) — do not chase spurious "regressions" that
are just a timestamp.

---

**(12) You executed the deployment before the loophole fixes landed and now the model md5
no longer matches.**
Symptom: Stage 0's freeze check (§6) raises `FD-0 FAIL: model md5 mismatch before start`, or
a later stage's FD-1 check fails, even though nobody touched `raw_ingest.py` or any file
this plan owns.
Root cause: a p-e strict-closure candidate (`V5_PE_CONTRAST_STRICT_PLAN.md`) or an AM-CPA
hardening candidate (`AMCPA_HARDENING_PLAN.md`) was adopted in a parallel/later session and
`models/trained/zerotrust_ai_v5.h5` was legitimately updated to new weights — this is
EXPECTED once either loophole fix lands, per §1.5's dependency analysis; it is not a bug in
this plan's own code.
Fix: do NOT try to force the old fingerprint to "still pass" by loosening the check. Follow
§1.5.5's contingency exactly: pull the new md5/weight-sha256 from the adopting session's
own verification output (or recompute with the Stage-0 snippet), update the pinned
constants in this document (header, FD-1, FD-2) and in `vlsi/sca/v5rs_raw_eval.py:49`
(`MODEL_MD5`), then re-run Stages 0/3/4/5 in full against the new artifact — do not assume
partial results still hold (FD-5/FD-6/FD-9/FD-10 are the only gates that survive untouched,
per §1.5.5).
Detect early: before starting ANY stage of this plan, check whether either
`V5_PE_CONTRAST_STRICT_PLAN.md` or `AMCPA_HARDENING_PLAN.md` has moved from "PLAN ONLY" to
an adopted/promoted state (check `vlsi/ENG_NOTES.md`'s latest entries and
`models/trained/*_backup/` directories for a newer promoted checkpoint) — this is exactly
why §1.5.3 recommends sequencing the loophole fixes BEFORE this plan's execution, so this
failure mode is structurally avoided rather than merely detected quickly.

---

## 9. Honesty / labelling rules for any report the new code emits

Carried forward verbatim from `RAW_AMPLITUDE_OFFSET_FIX_PLAN.md` §7 and `v5rs_raw_eval.py`'s
`regime_notes` (already-established convention in this repo — do not invent a new
convention):
- Every new report block includes a `data_provenance` field distinguishing REAL SILICON
  benign substrate from SYNTHETIC training leakage superimposed on a real substrate (DPA
  cohort), matching `real_trace_ood`/`v5rs_bridge` wording exactly.
- `domain_matched` (per-window z-score) must NEVER be described as deployable in any new
  text this plan produces — it stays labelled an EVALUATION ORACLE only. The deployable
  claim rests exclusively on the `raw_frontend` regime run through the NEW
  `features_from_raw` wrapper.
- The front-end is described as a "deterministic, benign-calibrated, attack-blind affine
  sensor calibration" — never as model adaptation, retraining, or attack-aware
  preprocessing, in any docstring/log/report this plan adds.
- State explicitly wherever the new wrapper's results are reported that `CALIB_DRIFT` is
  advisory-only and never alters the transform (non-adaptivity is a scientific claim, not
  an implementation detail — restate it every time the drift mechanism is surfaced).
- Calibration file provenance (`board_serial`, calib run list + md5s) must be echoed into
  any new report exactly as `v5rs_raw_eval.py`'s `front_end` block already does — do not
  strip this metadata when threading it through the new wrapper.

---

## 10. Rollback plan

Purely additive: two new files (`core/ai_defense/raw_ingest.py`, optionally
`raw_frontend_config.py`), one new test file, one new `hil_runner.py` function (additive,
existing function untouched), and one append-only `ENG_NOTES.md` section. Rollback =
`git checkout -- core/ai_defense/raw_ingest.py hw_sim/hil_runner.py` (or delete the untracked
new files, since nothing is committed until all FD gates pass per the HARD CONSTRAINTS) — the
frozen model, `raw_frontend.py`, `calibrate_frontend.py`, `v5rs_bridge.py`,
`v5rs_raw_eval.py`, `InferenceEngine`, `AttackClassifier`, and `batch_power_features` are
never modified at any stage, so rollback cannot regress anything already committed
(`916174a`, `688dbf2`, etc.). No trained artifact is ever at risk.

---

## 11. Open questions for the user

1. Does a genuine raw-trace ingestion endpoint exist under `gateway/api/routes/*.py` that
   I could not find via static grep (message broker payload schema, MQTT topic, etc.)? If
   so, that endpoint — not the proposed `hw_sim/hil_runner.py` demo wiring — should be the
   real Stage 2 integration point, and this plan's Stage 2 should be redirected there before
   execution begins.
2. Should `core/ai_defense/raw_frontend_config.py` be a separate file, or folded into
   `raw_ingest.py`? (No functional difference; purely an organizational call.)
3. Is a fleet-wide `{device_id: calibration_path}` registry service in scope for a LATER
   phase, or is per-call explicit path-passing (this plan's scope) the permanent design?
4. What should the operational threshold be for `calib_drift_rate` to trigger a **required**
   (not just logged) recalibration — a fixed percentage of flagged windows per campaign, a
   rolling rate over N campaigns, or a manual/human-triggered-only policy (matching the
   existing "new stimulus needs a human BTNU press" real-silicon workflow constraint)?
5. Should FD-7's target be the exact `0.011` figure, or the RF-2 hard bar `<=0.02`? (This
   plan defaults to citing both; the user may want a stricter locked number for the paper.)

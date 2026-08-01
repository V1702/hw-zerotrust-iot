# V4 HARDENING PLAN — Broadband / Spread-Spectrum Evasion Defense

> **HISTORICAL RECORD — banner added 2026-08-01. Do not follow this file's deployment statements.**
> V4 was completed 2026-07-12 and has since been superseded by v5 (2026-07-19) and v6 (2026-07-21).
> The live stack has served **`zerotrust_ai_v6`** since the Workstream B cutover (2026-07-26, `ZT_MODEL_VERSION=v6`, rollback `=v1`), with `ZT_WINDOW_ALERT=10:3` armed.
> Every "the live pipeline stays on v1" / "vN is gate-only" statement below was **true when written** and is kept unedited on purpose — this file is evidence, not documentation of the current system.
> For current state read `current_state.md`, `README.md` and `FUTURE_WORK.md`.


> **STATUS: APPROVED PLAN — START HERE NEXT SESSION (no re-planning needed).**
> Decisions locked with the user 2026-07-09. Skip A.1–A.4 / re-discovery; go straight to
> the Execution order (bottom). Self-contained handoff brief (mirrors PHASE_B_TRAINING_BRIEF.md).
> Companion: transient copy at `~/.claude/plans/yes-lets-try-it-fluffy-hamming.md`.

## Context

The 2026-07-09 live re-test of the accepted detector `zerotrust_ai_v2` showed:
- **In-distribution:** excellent (single-trace 0.9794, bag-N=100 1.000).
- **Real ASCAD silicon:** benign specificity 1.0; DPA transfers after domain-match.
- **Custom novel zero-day (SSEM-PN — spread-spectrum EM comb + 1/f pink-noise camouflage + OOK
  exfil):** **it evades.** v1 detect 0.00, v2 detect 0.0425 single-trace, and the deployed
  sliding-window campaign detector barely fires (2 alerts only at the highest injection strength).
  Detection stays at the noise floor across the whole amplitude sweep (0.10→0.60).

Real, reproducible blind spot (memory `ssem_pn_zeroday_eval.md`). Must (1) document why/where it fails,
(2) fix by teaching the model the missing morphology + giving the feature front-end and head the ability
to represent and flag it — without regressing the 8 known classes or ASCAD (never-regress / patent bar).

Eval artifacts this plan builds on:
- `models/robustness/reports/custom_attack_eval.{txt,json}` (3-stage eval)
- `models/robustness/reports/custom_attack_sweep.{txt,json}` (stealth-vs-detectability sweep)
- scratchpad generator `custom_attack_eval.py::gen_ssem_pn` (the eval-only zero-day). NOTE: currently in
  the session scratchpad; **re-materialise `gen_ssem_pn` + `custom_attack_eval.py`/`custom_attack_sweep.py`
  into `models/robustness/` (e.g. `spread_spectrum_eval.py`) at execution start** so they are repo-tracked
  and re-runnable with `--model`.

---

## Part 1 — WHERE IT FALLS APART (root-cause analysis, exact locations)

### RC-A — Feature representation discards total spectral energy (PRIMARY)
`models/training_data/generate_dataset.py:160`
```python
fft_bins /= (fft_bins.max(axis=1, keepdims=True) + _EPS)   # 64 FFT bins PEAK-normalised
```
The 64-bin FFT vector is **peak-normalised per trace**, so only the shape relative to the strongest bin
survives; absolute/total energy is thrown away. A spread-spectrum comb spreads energy across many bins so
**no single bin dominates** → after peak-normalisation it looks flat = indistinguishable from the benign
noise floor. The model cannot see "lots of energy spread thinly" — exactly SSEM-PN's design.

### RC-B — The 8 statistical features don't encode spectral structure
`models/training_data/generate_dataset.py:173-183` (mean/std/skew/kurt/rms/peak/crest/shape). None
measures **spectral flatness**, **spectral slope (1/f colour)**, **band-energy distribution**, or
**harmonic-comb periodicity** — the cues separating a comb under pink-noise camouflage from benign white
capture noise. Even the raw energy bump is uninterpretable to the classifier.

### RC-C — The noise-robustness curriculum trained the model to IGNORE broadband energy
`models/training_v2/data.py:122-124` — benign augmentation injects **white** gaussian noise
`sigma ~ U(0, 0.5)` labelled NO_ATTACK. SSEM-PN's broadband energy lands inside the "benign noisy
capture" region the model was *explicitly taught to tolerate*. Untaught discriminator: benign capture
noise is spectrally **flat/white**, SSEM-PN is **comb-structured + 1/f-coloured**. Augmentation noise is
only ever white (`rng.standard_normal`), so **coloured (pink/flicker) noise is fully out of distribution**.

### RC-D — Closed-set softmax has no "none-of-the-above" region
`core/ai_defense/inference_engine.py:24` (8-class) — SSEM-PN is forced into the nearest class; RC-A/B/C
make that NO_ATTACK. v3's 9th UNKNOWN head (`models/training_v2/data.py:329 fam_faint_timing`) only owns
the faint-TIMING band, not a generic broadband-anomaly region.

**One-line summary:** SSEM-PN wins because our features normalise away total energy (RC-A), never encode
spectral colour/comb structure (RC-B), our augmentation taught "broadband energy = benign" (RC-C), and
the head has nowhere to route "unknown broadband anomaly" (RC-D).

---

## Part 2 — THE FIX (train `zerotrust_ai_v4`, gate-only)

Three coordinated layers, one per root cause, then retrain + measure. Everything **additive and
versioned** so v1/v2/v3 stay byte-reproducible.

### Fix-1 — Energy-preserving spectral features (RC-A, RC-B)
Add versioned `batch_power_features(X, feature_version=2)` in
`models/training_data/generate_dataset.py`. `feature_version=1` (default) = current 80-dim vector,
**unchanged & still default**. `version=2` appends ~8 dims → **88-dim**:
- `total_log_energy` — log Σ|FFT|² (the value peak-norm destroys)
- `spectral_flatness` — geo-mean/arith-mean of PSD (white≈1, tonal/comb≪1)
- `spectral_slope` — log-log PSD regression slope (detects 1/f pink colour; white≈0)
- `spectral_centroid`, `spectral_spread`
- `low/mid/high band-energy ratios` (2 dims)
- `spectral_comb_score` — peak autocorrelation of the PSD (evenly-spaced comb → high)

### Fix-2 — Spread-spectrum training family + coloured-noise augmentation (RC-C)
In `models/training_v2/data.py`:
- Add `fam_spread_spectrum(B, n, rng)` to `ANOMALY_FAMILIES` — **parametric** multi-tone comb (random K,
  spacing, amplitudes) + optional coloured noise + random OOK/AM envelope. Per the existing honesty
  discipline (`data.py:11-18`), parameter ranges are **deliberately different** from the eval
  `gen_ssem_pn` script, which stays **eval-only** so the custom-eval measures generalisation, not
  memorisation.
- Add **coloured-noise (pink/flicker) injection** as an augmentation option in `randomize_raw`; benign
  keeps white noise, the spread family gets coloured camouflage → teaches the flat-vs-coloured
  discriminator.

### Fix-3 — Broadband-anomaly routing in the head (RC-D)
Build v4 on the **9-class UNKNOWN scaffolding already in the repo** (`train_model_v3.py`,
`data.build_unknown_pool`, `verify_v3_gates.py`, UNKNOWN-aware `inference_engine._build_prediction`
lines 156-161 which already map a 9th head → UNKNOWN → MEDIUM → fires a response). Extend the UNKNOWN
pool so it **also** covers the spread-spectrum/broadband-anomaly region (not just faint-TIMING). SSEM-PN
then routes to UNKNOWN → MEDIUM → ResponseEngine block fires — correct "flag + block an unrecognised
anomaly" behaviour for zero-trust.

### Retrain + emit (mirrors v2/v3 flow, no existing artifact touched)
New driver reuses `models/train_model_v3.py` recipe with `feature_version=2` + the extended UNKNOWN pool
→ emits `models/trained/zerotrust_ai_v4.{h5,tflite}` + `model_metadata_v4.json` +
`training_report_v4.json`. **v4 is gate-only**; live pipeline stays on v1. v4 changes FEATURE_DIM
(80→88), so make `InferenceEngine.FEATURE_DIM` model-driven (read from model input shape) rather than the
hard-coded `80` at `core/ai_defense/inference_engine.py:30`, backward-compatible (default 80).

---

## Part 3 — VERIFICATION (acceptance gate)

Re-run the eval harness on v4; require **no regression + blind-spot closed**:
1. `spread_spectrum_eval.py --model v4` (held-out SSEM-PN parameterisation): **campaign detection ≥ 0.90**,
   single-trace open-set materially up from 0.0425.
2. **No regression:** 8-class single-trace acc ≥ 0.97; ASCAD benign specificity 1.0, DPA recall ≥ 0.9
   (domain-matched); `verify_v2_gates.py` + `verify_v3_gates.py` still green; `verify_ml_ood.py` PASS.
3. **Generalisation honesty:** eval `gen_ssem_pn` NEVER trained on; report distinguishes "trained
   spread-spectrum family (random params)" vs "held-out SSEM-PN parameterisation."
4. Full regression: `pytest` + `verify_phase12_FINAL.py` (Docker up) 11/11 unaffected (v4 additive).

Deliverables: `zerotrust_ai_v4.*`, `training_report_v4.json`, refreshed
`custom_attack_eval_v4.{txt,json}` + sweep, `vlsi/ENG_NOTES.md` "v4 broadband hardening" section, memory
update.

---

## Confirmed decisions (user, 2026-07-09)
- **Fix scope:** FULL 3-layer v4 — 88-dim spectral features (Fix-1) + spread-spectrum family &
  coloured-noise aug (Fix-2) + broadband UNKNOWN head (Fix-3). All root causes addressed.
- **Deployment:** v4 **gate-only** (like v2/v3); live pipeline stays on v1 until a later deliberate promotion.
- **Acceptance gate:** SSEM-PN **campaign detection ≥ 0.90 on a HELD-OUT parameterisation**, single-trace
  open-set materially up from 0.0425, AND **no regression** (8-class acc ≥ 0.97; ASCAD spec 1.0 / DPA ≥ 0.9;
  v2+v3 gate suites green).

## Execution order (START HERE)
1. **Fix-1** — add `feature_version=2` (88-dim) to `generate_dataset.batch_power_features`; keep v1 path
   default + reproducible. Unit-check v1 path byte-identical.
2. **Fix-2** — add `fam_spread_spectrum` (params ≠ eval script) to `ANOMALY_FAMILIES` + coloured-noise
   option in `randomize_raw`; extend `build_unknown_pool` to cover the broadband region.
3. **Fix-3 + retrain** — v4 driver from `train_model_v3.py` recipe with `feature_version=2`; make
   `InferenceEngine.FEATURE_DIM` model-driven (default 80). Emit `zerotrust_ai_v4.*` + reports.
4. **Verify** — re-materialise the eval harness into `models/robustness/spread_spectrum_eval.py`, run on
   v4 (held-out SSEM-PN) + regression suites; iterate family/feature params if ≥0.90 or no-regression misses.
5. **Document** — ENG_NOTES "v4 broadband hardening" + memory update; leave v1/v2/v3 artifacts untouched.

## Working on a branch
Do this on a fresh branch off `main` (e.g. `phase-v4-broadband-hardening`), mirroring the
`phase-ml-hardening-eval` pattern. Local-only, NO push (pre-patent).

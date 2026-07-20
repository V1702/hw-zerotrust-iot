# RAW Amplitude/Offset Fix Plan — Deterministic Normalization Front-End for V5-RS

Status: PLAN ONLY (2026-07-20). Nothing implemented. Model `models/trained/zerotrust_ai_v5.h5`
is FROZEN — md5 MUST remain `ed267812f9e67ba38bb8923175a4759e` before and after this work.

## 1. Problem statement

V5-RS real-silicon validation (Nexys A7-50T, `vlsi/sca/v5rs_bridge.py`) shows:

- RAW regime (real device scale untouched): benign FP rate = **1.0** — every real benign
  window is misread as TIMING.
- DOMAIN-MATCHED regime (per-window z-score to synthetic benign moments, done inside
  `models/robustness/real_trace_ood.domain_match`): benign FP ~ **0** (measured 1.09%),
  DPA recall 0.99, switching-stress FP 0.

The detector itself generalises fine on trace SHAPE; the raw failure is purely a
DC-amplitude/scale mismatch: real RO counts sit at mean ~2860–2863 with std ~1.85–2.06 LSB,
while the synthetic training benign substrate has mean ~1.6 / std ~0.18. The FFT/DWT/stats/
spectral features (feature_version=2, 88-dim) are amplitude-sensitive, so a ~1800x DC offset
saturates them into the TIMING signature.

The domain-matching currently lives inside the *evaluation* harness (`real_trace_ood`),
which is an honesty device, not a deployment component. A real deployment feeding raw RO
counts to the frozen model has no such stage. We need a principled, documented, deterministic
**normalization front-end** that maps raw silicon captures into the model's expected
amplitude domain BEFORE feature extraction, and validate that it reproduces the
domain-matched numbers on raw captures.

## 2. Root cause

- Training data (`models/training_data/generate_dataset.gen_normal`) generates benign
  substrate with moments ~ (1.6, 0.18). The model + calibration (T=0.25) are conditioned on
  that scale.
- Real capture = 16-bit RO edge count per encryption: large DC (~2860, set by RO frequency
  and count window) + tiny informative ripple (std < 2 LSB). None of the 88 features is
  scale-invariant enough to absorb a 3-orders-of-magnitude offset.
- `v5rs_bridge.py` routes raw windows through `rto.battery`, which builds both regimes; the
  raw regime is intentionally the "honest worst case" and the domain-matched transform is
  applied per-window with *oracle knowledge inside the eval script*, not as a front-end.

## 3. Proposed design: normalization front-end

### 3.1 Candidate schemes

| # | Scheme | Description | Pros | Cons |
|---|--------|-------------|------|------|
| A | **Fixed affine calibration (RECOMMENDED)** | One-time benign calibration campaign measures device DC mean `mu_dev` and std `sd_dev` (robust estimators); deploy constant transform `x' = (x - mu_dev) / max(sd_dev, sd_floor) * ref_std + ref_mean` with `ref_*` = synthetic benign moments | Deterministic, stateless at inference, cannot adapt to (and thus mask) an attack, trivially documented for patent/paper, preserves *relative* amplitude changes between windows (an attack that raises variance still raises variance after the transform) | Needs a per-device calibration step; drifts if RO DC drifts with temperature/voltage (mitigate: recalibration policy + drift guard, §5) |
| B | Per-window z-score (what `domain_match` does) | Each window normalized by its own mean/std | No calibration campaign; matches existing domain-matched numbers by construction | **Leaks amplitude information away**: an attack that manifests as a global amplitude/variance shift is normalized out per-window; divide-by-tiny-std risk on quiet windows; the normalizer "adapts" to attack traffic — weakest story for the paper |
| C | Robust per-window (median/MAD) | Like B but median/MAD | Outlier-robust | Same adaptivity/leakage objection as B; MAD of a <2-LSB quantized signal is often 0 or 1 LSB → severe quantization of the scale factor |
| D | Online running stats (EMA of mean/std) | Front-end tracks moments online | Tracks drift automatically | An attacker can slowly poison the running stats (normalizer learns the attack as baseline); non-deterministic across runs; hardest to defend scientifically |

**Recommendation: A (fixed affine from a one-time benign calibration campaign), with robust
estimators (median for DC, a percentile/MAD-derived sigma with a floor for scale) and a
cheap drift guard.** Rationale: it is the only option that is simultaneously deterministic,
attack-blind (stats acquired only from labelled benign calibration data — no attack info can
leak into the normalizer), numerically safe, and honest to describe. Option B is retained
*only* as the evaluation-side reference it already is.

### 3.2 Transform specification (Option A)

```
x'[t] = (x[t] - mu_dev) / sd_eff * REF_STD + REF_MEAN
sd_eff = max(sd_dev, SD_FLOOR)          # SD_FLOOR = 0.5 LSB: never divide by near-zero
mu_dev = median of pooled benign calibration samples (robust to strobe glitches)
sd_dev = 1.4826 * MAD, cross-checked against plain std; if MAD-sigma < 0.25*std use std
REF_MEAN, REF_STD = pooled synthetic benign moments from gen_normal with a FIXED seed,
                    computed once and FROZEN into the calibration file (not re-sampled
                    at inference — determinism requirement)
```

Numerical-robustness rules:

- All arithmetic in float64 until after the affine map, then cast float32 for features.
  (Raw counts ~2860 with sub-LSB structure: float32 subtraction of a large DC is fine, but
  compute `mu_dev` in float64 to avoid accumulation error over 12k+ samples.)
- `SD_FLOOR` guards the tiny-std case (std < 2 LSB); document the chosen floor and show a
  sensitivity sweep (0.25/0.5/1.0 LSB) in the eval report.
- Global (per-device) stats, NOT per-window: preserves inter-window amplitude relationships
  and the SHAPE of every trace exactly (affine map is shape-preserving).
- Saturation clamp: after transform, clip to [REF_MEAN - 10*REF_STD, REF_MEAN + 10*REF_STD]
  only if features are proven to blow up otherwise; default is NO clamp (report both).

### 3.3 Drift guard (deployment honesty, not adaptation)

At inference, the front-end computes the window's raw mean and compares to `mu_dev`:
if |mean - mu_dev| > K*sd_eff (K=8 default), emit a `CALIB_DRIFT` flag alongside the model
output. The flag NEVER changes the transform (no online adaptation); it tells the operator
recalibration is needed. This keeps the normalizer strictly non-adaptive while addressing
temperature/voltage RO drift.

## 4. Files / functions (all NEW or additive; no model change, no edit to frozen eval history)

1. **NEW `vlsi/sca/raw_frontend.py`** — the deliverable.
   - `class AffineFrontEnd`: `from_calibration_file(path)`, `transform(raw: (B,n)) -> (B,n)`,
     `drift_flags(raw) -> (B,) bool`, `to_json()/meta`.
   - `calibrate(benign_raw: (N,) or (B,n), ref_mean, ref_std, sd_floor=0.5) -> AffineFrontEnd`
     — robust estimator per §3.2.
   - `synthetic_reference_moments(seed) -> (ref_mean, ref_std)` — thin wrapper over
     `real_trace_ood.synthetic_benign_stats` with a pinned seed; values written into the
     calibration file so inference never re-samples.
2. **NEW `vlsi/reports/frontend_calibration.json`** — per-device calibration artifact:
   `{board_serial, calib_runs: [...], n_samples, mu_dev, sd_dev, sd_eff, sd_floor,
   ref_mean, ref_std, ref_seed, method: "median/MAD affine", created, provenance: "REAL
   SILICON benign-only"}`. Generated by the calibration script, checked into the repo.
3. **NEW `vlsi/sca/calibrate_frontend.py`** — calibration-campaign script (§5): reads
   designated benign runs from `vlsi/reports/factor3_runs/`, produces the JSON above,
   prints the estimator cross-checks.
4. **NEW `vlsi/sca/v5rs_raw_eval.py`** — evaluation script (§6). Reuses `v5rs_bridge`
   loaders (`load_real_sequences`, `window`) and `real_trace_ood.battery`-style metrics but
   adds a third regime `raw_frontend` = AffineFrontEnd applied to raw windows before
   `resample_to` + `batch_power_features`. Writes `vlsi/reports/v5rs_raw_frontend.json`.
5. **TOUCH (additive only) `vlsi/sca/v5rs_bridge.py`** — optional flag `--frontend
   <calib.json>` adding the `raw_frontend` regime next to the existing two; the existing
   `raw` and `domain_matched` outputs remain byte-compatible when the flag is absent.
   (Alternative: leave the bridge untouched and keep the new regime solely in
   `v5rs_raw_eval.py`; decide at implementation time — default is DO NOT touch the bridge.)
6. **NOT touched**: `models/robustness/real_trace_ood.py` (it stays the eval-side honesty
   reference), anything under `models/trained/`, feature extraction, `InferenceEngine`.

Ordering note: the front-end applies to the raw per-encryption sequence at native length
(before `resample_to(2000)`); affine + linear-interp commute, so this matches the
domain-matched pipeline's effective geometry while reflecting real deployment order
(sensor -> normalize -> window -> resample -> features -> frozen model).

## 5. Calibration-stats acquisition procedure

1. **Data**: benign-only, REAL silicon. Use held-out benign captures — designate a subset of
   existing `factor3_runs/run*.csv` (e.g. runs 1–3) as CALIBRATION runs and the rest (4–6)
   as EVALUATION runs, documented in the calibration JSON. Preferred (when board access is
   next available): capture 2–3 fresh dedicated benign calibration campaigns (AES running,
   no attack stimulus, both phases) so calibration and evaluation data are fully disjoint;
   note that new stimulus requires a human BTNU press (see V5-RS notes) — if no human is
   available, the held-out-split fallback is acceptable and must be labelled as such.
2. **Estimation**: pool all strobed `dbg_sample[15:0]` values from calibration runs
   (float64); `mu_dev` = median; `sd_dev` = 1.4826*MAD with the std cross-check of §3.2;
   `sd_eff = max(sd_dev, 0.5)`. Record per-run means to bound run-to-run DC spread (~2860 to
   2863 = ~3 LSB observed; verify this spread is << K*sd_eff drift threshold).
3. **Reference moments**: compute (`ref_mean`, `ref_std`) once via
   `synthetic_benign_stats(default_rng(PINNED_SEED))`, freeze into the JSON.
4. **Attack-blindness rule**: the calibration script must refuse any input file not on the
   declared benign-run allowlist; the JSON records the exact file list + their md5s.
5. **Recalibration policy**: recalibrate only on `CALIB_DRIFT` flags or board/bitstream
   change; each calibration file is versioned, never overwritten in place.

## 6. Evaluation & acceptance protocol

Run `v5rs_raw_eval.py` on RAW evaluation windows with the front-end applied. All metrics
via the deployed `Predictor` on `zerotrust_ai_v5.h5`.

Acceptance gates (ALL must pass):

| Gate | Requirement |
|------|-------------|
| RF-1 | Model file untouched: md5(`zerotrust_ai_v5.h5`) == `ed267812f9e67ba38bb8923175a4759e` before and after all runs |
| RF-2 | raw_frontend benign FP rate <= 2% on evaluation windows (target parity with domain-matched 1.09%; hard bar 2%) |
| RF-3 | raw_frontend DPA recall (any-attack) >= 0.98 (domain-matched reference 0.99) |
| RF-4 | raw_frontend switching-stress (masked-phase) benign FP = 0 (parity with domain-matched) |
| RF-5 | Determinism: two consecutive eval runs with the same calibration file produce identical JSON metrics |
| RF-6 | Calibration/evaluation disjointness: no run file appears in both sets (asserted by script) |
| RF-7 | Existing regimes unchanged: re-running the untouched bridge path reproduces `vlsi/reports/v5rs_realsilicon.json` numbers (do-not-regress) |
| RF-8 | Sensitivity: sd_floor sweep {0.25, 0.5, 1.0} LSB all satisfy RF-2..RF-4, or the chosen floor is justified in the report |

Do-not-regress bars (from V5 closure — none of these are re-run targets, but nothing in
this work may modify code paths they depend on): all 10 V5 gates remain valid because the
model, features, and inference engine are untouched; only new files + an optional additive
bridge flag are added. If the bridge is touched, re-run it flagless and diff against the
committed report (RF-7).

## 7. Honesty / labelling rules (patent + paper)

- Every report block carries `data_provenance`: benign substrate = REAL SILICON; DPA cohort
  = SYNTHETIC training leakage superimposed on REAL substrate (cross-domain recall), same
  convention as `real_trace_ood` / `v5rs_bridge`.
- The front-end is described as a **deterministic, benign-calibrated, attack-blind affine
  sensor calibration** — never as model adaptation, retraining, or attack-aware
  preprocessing. State explicitly in the paper that per-window z-score (regime
  `domain_matched`) remains an *evaluation oracle*, and the deployable claim rests on the
  fixed affine front-end (regime `raw_frontend`).
- Report the pre-fix raw FP=1.0 number alongside the fixed number — the failure mode is
  part of the scientific story (scale mismatch, not shape mismatch).
- Calibration data list + md5s embedded in the calibration JSON; no attack traces may enter
  calibration (enforced by allowlist, §5.4).
- Limitation to state: recall is validated for superimposed training-DPA leakage on real
  substrate; native real attacks remain future silicon work.

## 8. Rollback

The front-end is purely additive: new files `vlsi/sca/raw_frontend.py`,
`vlsi/sca/calibrate_frontend.py`, `vlsi/sca/v5rs_raw_eval.py`,
`vlsi/reports/frontend_calibration.json`, plus (optionally) one opt-in flag in
`v5rs_bridge.py`. Rollback = `git revert` of the feature commit(s); with the flag absent the
bridge, the frozen model, and all committed V5/V5-RS reports are bit-identical to today.
No trained artifact, feature extractor, or inference-engine file is modified at any point.

## 9. Staged execution order (for the implementer)

1. Stage 0 — freeze check: record model md5; commit this plan.
2. Stage 1 — `raw_frontend.py` + unit tests (shape preservation: transform is affine ⇒
   Pearson r(x, x') = 1 per window; sd_floor guard; float64 path; drift flag).
3. Stage 2 — `calibrate_frontend.py` + generate `frontend_calibration.json` from the
   declared calibration split; sanity-print estimator cross-checks.
4. Stage 3 — `v5rs_raw_eval.py`; run gates RF-1..RF-8; write
   `vlsi/reports/v5rs_raw_frontend.json` (+ .txt summary).
5. Stage 4 — optional bridge flag + RF-7 regression diff; docs paragraph in ENG notes;
   commit with results.

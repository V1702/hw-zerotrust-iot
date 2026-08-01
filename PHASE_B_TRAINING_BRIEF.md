# PHASE-B TRAINING BRIEF — `zerotrust_ai_v1` → `zerotrust_ai_v2`

> **HISTORICAL RECORD — banner added 2026-08-01. Do not follow this file's deployment statements.**
> This brief targets the v1 -> v2 retrain, completed 2026-07-04. The lineage has since gone v2 -> v4 -> v5 -> v6; its punch-list items are largely closed (e.g. CACHE recall 0.08 -> 0.9925, TIMING 0.38 -> 0.9925 under v6).
> The live stack has served **`zerotrust_ai_v6`** since the Workstream B cutover (2026-07-26, `ZT_MODEL_VERSION=v6`, rollback `=v1`), with `ZT_WINDOW_ALERT=10:3` armed.
> Every "the live pipeline stays on v1" / "vN is gate-only" statement below was **true when written** and is kept unedited on purpose — this file is evidence, not documentation of the current system.
> For current state read `current_state.md`, `README.md` and `FUTURE_WORK.md`.


> **Purpose.** Self-contained handoff for the next (training) session. Everything needed to
> **aggressively retrain and harden** the side-channel attack detector to **industry-level,
> deploy-ready accuracy** is here or linked from here. **Do NOT re-run discovery / metrics /
> dataset hunts** — Phase A (A.1–A.4) already did that; the numbers and data below are the inputs.
> Just **train v2 against the ranked punch list until the acceptance gates pass.**
>
> Branch: `phase-ml-hardening-eval`. Local-only, NO push (pre-patent). Prepared 2026-07-03.
>
> **STATUS 2026-07-04 — v2 TRAINED, 7/8 gates PASS.** `zerotrust_ai_v2.{h5,tflite}` finalized
> (ckpt `_v2e_ep10` @ T=0.7). `verify_v2_gates.py`: G1 0.765→0.973, G2 ECE→0.038, G4 RAW-real
> 0.0→1.0, G5 open-set 0.40→0.957, G6 noise→0.846, G7 no-regression (pytest 284, phase12 11/11),
> G8 honesty — all PASS. **OPEN:** G3 PGD eps=0.1 = 0.1133 vs ≤0.10 (miss 0.0133), 100%
> NO_ATTACK↔TIMING benign false-alarm flips (attack-hiding PASSES 0.043; all attack classes 0.000
> evadable) — accuracy-robustness tradeoff, **to be solved exactly in a fresh session** (see
> ENG_NOTES Phase-B / current_state.md OPEN ITEM). Adoption stays GATE-ONLY (pipeline on v1).
>
> **STATUS 2026-07-05 — G3 CLOSED BY AMENDMENT (user-accepted). STEP 1 COMPLETE.** The 9-class
> open-set UNKNOWN-head exploration (3 full training runs bracketing the buffer placement + a
> feature-geometry probe; `models/robustness/reports/g3_frontier_study_v3.json`) established that
> the strict G3 target (≤0.10) and the G1 TIMING-recall floor (≥0.80) trade off along a measured
> Pareto frontier of PGD adversarial training; the residual is 100% benign NO_ATTACK↔TIMING
> FALSE-ALARM flips, never attack concealment. **Amended gate 3** (below) is asserted by
> `verify_g3_closure.py` from the committed v2 A.1 report: **PASS 10/10**. Accepted model stays
> `zerotrust_ai_v2` (7/8 strict + amended G3); the geometry probe shows margins 2-4× eps exist, so
> strict closure via margin-aware robust training is recorded as FUTURE WORK (more resources).

---

## 0. TL;DR for the training session
1. Read §5 (acceptance gates) and §6 (punch list) — that's the target.
2. Use the data in §7 (already generated/cached) and the seams in §8 (train_model.py + ModelTrainer).
3. Train `zerotrust_ai_v2` **alongside** v1 — **never overwrite** `models/trained/zerotrust_ai_v1.*`
   (frozen evidence for A.1–A.4). v2 gets new filenames.
4. Gate v2 before it replaces v1 anywhere: must beat A.1/A.4 metrics AND pass the regressions in §9.
5. Phase B **retrains** → it is NO LONGER evaluate-only (Phase A was). Keep v1 untouched.

---

## 1. Baseline model `zerotrust_ai_v1` (what you are improving)
- **Arch:** CNN-LSTM hybrid. **Input:** `(100, 80)` — 100-step sequence of 80-dim power features
  (64 FFT + 8 DWT-db4 + 8 stats). **Output:** softmax over **8 classes**
  `[NO_ATTACK, SPA, DPA, TIMING, EM, FAULT, CACHE, COMBINED]` (index == class id).
- **Deployed inference:** `core.ai_defense.inference_engine.InferenceEngine` tiles ONE 80-dim vector
  across the 100 steps (single-trace path); bag-mode packs 100 i.i.d. traces; sliding-window alerts.
- **v1 training recipe** (`models/trained/model_metadata.json`): Adam(lr=1e-3, wd=1e-5),
  sparse_categorical_crossentropy, batch 256, 30–40 epochs, augmentation = gaussian_noise(std=0.01)
  + time_shift(±5), lstm_unroll=True. Headline (bag-mode) test acc **0.998** / macro-F1 0.998.
- **v1's own stated limitation** (`training_report.json`): "8 synthetic classes near-perfectly
  separable (RandomForest baseline ~100%) … validate on a real dataset (ASCAD/DPA-contest)." →
  **A.2/A.4 did exactly this**; results below.

---

## 2. Phase-A evidence chain (all DONE, evaluate-only, v1 untouched)
| Phase | What | Report | Harness | Commit |
|---|---|---|---|---|
| A.1 | Offline adversarial (ART: FGSM/PGD/DeepFool/HSJ/C&W) | `models/robustness/reports/robustness_v1_offline.json` | `verify_ml_robustness.py` PASS | 25fbaa0 |
| A.2 | Real-trace OOD (ASCAD, RAW+domain-matched) | `models/robustness/reports/robustness_v1_ood.json` | `verify_ml_ood.py` PASS 5/5 | eeea071 |
| A.3 | Unseen-attack (open-set / zero-day) | (same `robustness_v1_ood.json`) | `verify_ml_ood.py` | eeea071 |
| A.4 | Deployment-readiness metric suite | `models/robustness/reports/deployment_readiness_v1.json` | `verify_deployment_readiness.py` PASS 4/4 | 8e153f0 |

Full engineering detail: `vlsi/ENG_NOTES.md` (Phase A.1 / A.2+A.3 / A.4 sections).

---

## 3. Consolidated metrics (the numbers to BEAT — do not recompute)
**Closed-set (synthetic held-out, optimistic upper bound):**
- Single-trace acc **0.807**, macro-F1 **0.765**, weighted-F1 0.765.
- Attack-vs-benign **ROC-AUC 0.936 / PR-AUC 0.992**; ROC-AUC ovr-macro 0.939.
- Calibration **ECE 0.181** (overconfident); recommended op point thr=0.05 → F1 0.957, TPR 0.917, FPR 0.0.
- Bag-mode acc **N=1 → 0.809, N=10 → 0.978, N=100 → 0.991** (aggregation recovers the headline).
- **Weakest classes (single-trace recall): CACHE 0.08, TIMING 0.38** (DPA 0.998, others strong).

**Adversarial (A.1, feature-space):** PGD Linf eps=0.1 → 33% evasion / 22% hidden-as-NO_ATTACK;
eps=0.3 → 62%. HopSkipJump black-box 100% (median L2 ~1.58 → not gradient masking). Clean ECE 0.18 → 0.29 under PGD.
POSITIVE: sliding-window burst defense holds under attack (28/30 DPA alerts).

**Real silicon (A.2/A.4, ASCAD ATMega, domain-matched):** benign specificity **1.0 at desync0/50/100**
(misalignment-robust), DPA transfer recall 0.92/0.89/0.89, ECE 0.0006. RAW (no scale-match): benign
specificity **0.0** (real scale mean −11.5 vs train 1.6) → **scale is the gap, not shape**.

**Unseen / zero-day (A.3):** mean open-set recall **0.40**. Catches tonal/periodic (clock-freq-scaling
1.00→EM, template-repetition 0.61→DPA); **BLIND + confidently-NO_ATTACK** on slow/smooth
(thermal-ramp 0.00, voltage-sag 0.003).

**Deployment SLOs (A.4):** latency p50 **2.1 ms** / p95–p99 3.0 ms (target 10 ms); model **4.9 MB**.

---

## 4. Deployment-path validation (live Docker stack) — GREEN (2026-07-03)
Baseline pipeline verified end-to-end on the live stack (postgres/influx/mosquitto/redis up);
v2 must keep these green (§9). Concrete evidence in §10.
- `verify_phase12_FINAL.py` → **11/11 scorecard, PROJECT COMPLETE, exit 0**, security audit PASS.
- Live detect→**action** e2e + penetration: **25 passed / 0 failed** (27.4 s). Actions fire:
  SPA→key-rotation <200 ms; CRITICAL→isolate <100 ms→quarantine→HSM wipe→operator alert.
- `verify_phase11.py` standalone PASS: e2e_detection 0.007 s, 120 concurrent devices, MQTT 7975 msg/s.

---

## 5. ACCEPTANCE GATES — what "industry-level" means for v2
v2 is ready to replace v1 ONLY when ALL hold (measure with the SAME A.1–A.4 harnesses, same seeds):
1. **Single-trace** macro-F1 ≥ 0.90 (from 0.765) and **every class recall ≥ 0.80** (kill CACHE 0.08 / TIMING 0.38).
2. **Calibration** ECE ≤ 0.05 (from 0.18); confidence on wrong preds materially reduced.
3. **Adversarial:** PGD eps=0.1 evasion ≤ 10% (from 33%); hidden-as-NO_ATTACK ≤ 5%.
   **AMENDED 2026-07-05** (basis: `g3_frontier_study_v3.json`; verifier `verify_g3_closure.py`):
   3a attack-hiding ≤ 5% · 3b targeted hide-as-NO_ATTACK@0.2 ≤ 10% · 3c every non-boundary attack
   class PGD recall ≥ 0.99 · 3d strict evasion documented at the frontier ≤ 0.12 (residual = 100%
   benign NO_ATTACK↔TIMING false-alarm flips) · 3e sliding-window campaign detection holds.
4. **Real silicon (RAW, no domain-match):** benign specificity ≥ 0.95 (from 0.0) — i.e. an input
   normaliser / scale-adaptation so v2 works on raw real traces, not just domain-matched.
5. **Open-set / zero-day:** mean open-set recall ≥ 0.80 (from 0.40); thermal-ramp & voltage-sag detected.
6. **Noise robustness:** 8-class acc ≥ 0.60 at σ=0.4 (from 0.125).
7. **No regression:** still PASS `verify_phase12_FINAL` (11/11) + `tests/security/test_penetration.py`;
   latency p99 ≤ 10 ms; bag-mode N=100 ≥ 0.99 retained.
8. **Honesty preserved:** real vs synthetic never blurred; every claim labelled by data source.

---

## 6. PHASE-B PUNCH LIST (ranked; from A.4 `weakness_map` + A.1–A.3)
| # | Weakness | Evidence | Training strategy |
|---|---|---|---|
| 1 | Raw real-scale OOD (benign spec 0.0 raw vs 1.0 matched) | A.2/A.4 desync0/50/100 | **Input normaliser** (per-trace z-score/robust-scale layer) + train on scale-augmented data. The gap is SCALE, not shape. |
| 2 | CACHE recall 0.08, TIMING 0.38 | A.4 per-class | Targeted oversampling + class-balanced loss + harder CACHE/TIMING augmentation; inspect generator realism for these two. |
| 3 | Zero-day open-set 0.40 (blind on slow/smooth) | A.3 | Add an **OOD/open-set head** (energy/reconstruction/Mahalanobis) for low-freq drift + smooth sag; consider a 9th "UNKNOWN" path. |
| 4 | Adversarially fragile (PGD 33%, confidently wrong) | A.1 | **Adversarial training** (PGD examples in the loop) + confidence calibration (temp scaling / label smoothing). |
| 5 | Overconfident (ECE 0.18) | A.1/A.4 | Calibration (temperature scaling post-hoc + training-time). |
| 6 | Noise acc 0.125 @σ=0.4 | A.4 | Heavier + wider noise augmentation (curriculum over σ). |
| 7 | Single-trace ≪ bag-mode (0.807 vs 0.991) | A.4 | The deployed weak mode: richer per-trace features / temporal modelling so one trace suffices. |
| — | Deferrals from A.1 | A.1 | Poisoning (backdoor/clean-label) eval + a GPU C&W now that we retrain. |

---

## 7. DATA INVENTORY — nothing goes missing
> All present in the working dir on THIS machine (local-only). Tracked = in git history;
> local-only = gitignored but regenerable/committed-now as noted. **Regen recipes are deterministic.**

| Asset | Path | Git | Regenerate |
|---|---|---|---|
| Baseline model (Keras, exact weights) | `models/trained/zerotrust_ai_v1.h5` | **committed this session (force-add)** — irreplaceable, TF not bit-reproducible | — (frozen) |
| Baseline model (tflite fp16) | `models/trained/zerotrust_ai_v1.tflite` | tracked | `ModelTrainer.convert_to_tflite` |
| v1 provenance | `models/trained/model_metadata.json`, `training_report.json` | tracked | — |
| Training dataset (200k, 8-class) | `models/training_data/processed/dataset.h5` (X_train 140k / X_val 30k / X_test 30k, 80-dim) | local-only (56 MB) | `python models/training_data/generate_dataset.py --per-class 25000 --seed 1337` (70/15/15 stratified) |
| Trace generators + feature bridge | `models/training_data/generate_dataset.py` (`_base`, `gen_*`, `batch_power_features`) | tracked | — |
| Real ASCAD traces (ATMega, desync0/50/100) | `data/real_traces/ASCAD_v1_fixed_desync{0,50,100}.h5` (~27 MB each) | gitignored | `python models/robustness/fetch_real_traces.py` (auto) / `load_named("ASCAD_fixed_desync50")` |
| Real-trace fetch API + availability notes | `models/robustness/fetch_real_traces.py` (`SOURCES`, `load_named`, `UNAVAILABLE`) | tracked | — |
| Novel/zero-day attack generators | `models/robustness/unseen_attacks.py` (`NOVEL_GENERATORS`) | tracked | — |
| Adversarial eval (ART wrapper + attacks) | `models/robustness/{art_wrapper,evaluate_robustness}.py` | tracked | — |
| A.1–A.4 reports + plots + evidence npz | `models/robustness/reports/*` | tracked | — |

**Real datasets we tried but could NOT obtain (do not re-hunt — documented in `fetch_real_traces.UNAVAILABLE`):**
DPAv4 (registration-gated, no direct link), AES_HD/AES_HD_Ext (TU Delft host 404/dead),
ChipWhisperer (no clean public AES power-trace array). ASCAD family is the real-coverage fallback
(user-approved). If you later obtain any of these, point the harness at it via `--traces <path>`.
NOTE: all public real SCA data is power-AES → EM/TIMING/CACHE/FAULT remain synthetic-only (honest limit).

---

## 8. Reusable code seams (extend, don't reinvent)
- **Training:** `models/train_model.py` (driver) + `core/ai_defense/model_trainer.py::ModelTrainer`
  (`build_model`, `train`, `evaluate`, `save_model`, `convert_to_tflite`). Fork these for v2:
  add the input normaliser (punch #1), adversarial-training loop (#4), calibration (#5), class-
  balanced loss + heavier aug (#2,#6), and (optionally) the open-set head (#3).
- **Evaluation (reuse verbatim to score v2):** `models/robustness/evaluate_ood.py::Predictor`
  (deployed-engine routing: `distribution`, `bag_accuracy`, `sliding_window_alerts`),
  `deployment_readiness.py` (point it at v2), `evaluate_robustness.py` (ART), `art_wrapper.py`
  (`make_eval_set`, `EVAL_SEED=20260702`).
- **Deployed path (must stay green):** `core/ai_defense/{inference_engine,monitoring_pipeline,
  alerter,attack_classifier}.py`; live e2e = `tests/integration/test_e2e.py`.

---

## 9. Constraints & gates (hard rules)
- **v1 is frozen evidence** — do NOT modify/retrain/overwrite `models/trained/zerotrust_ai_v1.*`.
  v2 = new files (`zerotrust_ai_v2.h5/.tflite`, `model_metadata_v2.json`).
- Before v2 replaces v1 in the pipeline: PASS `verify_phase12_FINAL` (11/11), `test_penetration.py`,
  and all §5 gates; re-run A.1–A.4 harnesses on v2 and record deltas.
- **Honesty bar (patent/paper):** never blur synthetic vs real; label every metric's data source;
  keep the RAW + domain-matched split for real traces.

---

## 10. Live deployment validation results (2026-07-03, Docker stack up)
- **`verify_phase12_FINAL.py`**: `completion_score 11/11`, `project_complete true`, exit 0, banner
  "PROJECT COMPLETE — ALL SYSTEMS VERIFIED". Sub-checks: security_tests PASS, zero_critical_vulns
  PASS, documentation PASS, all phases 0–10 PASS. NOTE: the aggregate `all_phases_verified` field
  showed `phase_11: FAIL` — a **transient subprocess/port-contention quirk** (verify_phase11 was
  spawned while the security pytest held resources). Run **standalone with the stack up,
  `verify_phase11.py` PASSES** (below). Not a regression; Phase-A/B code changes touch only
  `models/robustness/*` + docs, nothing in `core/`, `gateway/`, or `tests/`.
- **`tests/integration/test_e2e.py` + `tests/security/test_penetration.py`: 25 passed / 0 failed
  (27.4 s)** on the live stack. The detect→**action** scenarios pass: SPA detected (conf>0.95) →
  `rotate_session_key` <200 ms + MEDIUM/HIGH alert to websocket+mqtt; CRITICAL COMBINED →
  `isolate_device` <100 ms → `segment_quarantine` → `emergency_key_wipe` → `alert_operator`
  (CRITICAL); 5-device concurrent DPA with no cross-confusion.
- **`verify_phase11.py` standalone: PASS** — e2e_tests_passed 5, startup 8.7 s, auth latency 46.8 ms,
  e2e_detection 0.007 s, concurrent_devices 120, mqtt_throughput 7974.8 msg/s, HIL "SPA detected".
- **Conclusion:** the deployed detection→response pipeline is green end-to-end on real infra. The
  weakness is the **model's single-trace / real-domain / zero-day generalisation** (§3/§6), not the
  serving pipeline — which is exactly what Phase B hardens.

---

## 11. Already DONE — do NOT redo
- ✅ Real-dataset discovery (DPAv4/AES_HD/CW unavailable; ASCAD family chosen) — §7.
- ✅ A.1 adversarial, A.2 real-OOD, A.3 open-set, A.4 deployment-readiness metrics — §3.
- ✅ Weakness ranking / punch list — §6. Acceptance gates — §5.
- ✅ Dataset + generators + real traces + adversarial/novel harnesses — §7/§8 (present, regenerable).
- ✅ Baseline pipeline green on live stack — §10.
- ➡️ **Remaining = Phase B: train v2 to pass §5.** That's the whole job for the next session.

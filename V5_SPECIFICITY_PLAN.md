# V5 SPECIFICITY PLAN — Benign Supply-Noise Rejection Without Regressing V4

> **HISTORICAL RECORD — banner added 2026-08-01. Do not follow this file's deployment statements.**
> Executed and closed 2026-07-18/19.
> The live stack has served **`zerotrust_ai_v6`** since the Workstream B cutover (2026-07-26, `ZT_MODEL_VERSION=v6`, rollback `=v1`), with `ZT_WINDOW_ALERT=10:3` armed.
> Every "the live pipeline stays on v1" / "vN is gate-only" statement below was **true when written** and is kept unedited on purpose — this file is evidence, not documentation of the current system.
> For current state read `current_state.md`, `README.md` and `FUTURE_WORK.md`.


> STATUS: PLAN ONLY. No training, no eval, no artifact writes. Another engineer +
> the reviewer execute and check this against the thresholds in §6.
> Companion history: V4_HARDENING_PLAN.md, V4_SESSION_HANDOFF.md, vlsi/ENG_NOTES.md
> ("V4 BROADBAND HARDENING"). All training data is SYNTHETIC and labelled as such;
> real vs synthetic are never blurred.

## 1. Context (established; do not re-litigate)

v4 (`zerotrust_ai_v4` = iter-25 g3fix ep5, 88-dim feature_version=2, +UNKNOWN 9th
head, calib T=0.70) closes the broadband blind spot: SSEM-PN campaign=1.0
(verify_v4_gates G9), and a NEW held-out phase attack PJDL detects 1.0 single-trace
/ 1.0 campaign (models/robustness/reports/pjdl_zeroday_eval_v4.txt).

But v4 FALSE-ALARMS on benign supply fluctuation. Graded VRIPPLE sweep
(models/robustness/reports/vripple_specificity_sweep.txt):

| severity | v4 FP | dominant | v1 FP |
|---|---|---|---|
| 0.00 | 0.0325 | NO_ATTACK | 0.0000 |
| 0.10 | 0.0700 | NO_ATTACK | 0.0000 |
| 0.25 | 0.1675 | NO_ATTACK | 0.0000 |
| 0.50 | 0.7400 | UNKNOWN | 0.0000 |
| 0.75 | 0.9850 | UNKNOWN | 0.0000 |
| 1.00 | 0.9975 | UNKNOWN | 0.0025 |

Component isolation (each benign fluctuation alone, full strength, v4):
ripple 0.20, load 0.40, drift 0.14, **noise 0.90** (dominant UNKNOWN). The elevated
broadband NOISE term alone drives the failure.

ROOT CAUSE: v4's UNKNOWN head learned "broadband ENERGY = suspicious" instead of
"broadband STRUCTURE (comb / non-flat colour) = suspicious", because the training
set contains NO benign broadband-noise negatives. "Loud + spectrally-flat" was never
labelled safe, so v4 routes it to UNKNOWN.

Why an ensemble with v1 CANNOT fix this: v1 (80-dim, no UNKNOWN head) has 0% benign-
noise FP but is BLIND to both broadband attacks (calls SSEM-PN and PJDL NO_ATTACK,
detect 0.00). v1 cannot disambiguate benign-loud from attack-loud, so it provides no
usable veto. A single retrained model is required.

The separating signal already exists in the 88-dim vector: spectral flatness
(`generate_dataset.py:170`, white≈1), spectral slope/colour (`:178`), and comb score
(`:191-200`). Benign supply noise is spectrally FLAT/white; SSEM-PN/PJDL are
comb-structured / phase-locked. v5 must teach the model to key on structure, not
energy, by supplying the missing benign broadband-noise negatives.

## 2. Goal

A SINGLE v5 model (`zerotrust_ai_v5`) that:
1. Keeps ALL v4 attack performance (SSEM-PN G9 CLOSED, PJDL held-out ≥0.95/1.0).
2. Rejects benign supply fluctuation (new G10 specificity gate).
by ADDING a benign supply-noise negative family (VRIPPLE-like) labelled NO_ATTACK to
v4's training recipe, and retuning UNKNOWN temperature/oversample ONLY if needed.
v5 is GATE-ONLY: the live pipeline stays on v1 until v5 passes every gate.

## 3. Training data augmentation

### 3.1 New benign supply-fluctuation TRAINING family (labelled NO_ATTACK)

Add to `models/training_v2/data.py`, alongside the existing BENIGN_FAMILIES
(`ben_bursts`/`ben_rounds`/`ben_wander`, `data.py:239-292`), a new generator
`ben_supply(B, n, rng)` built on the same benign substrate `_base(B,n,rng,1.6,0.35)`.
It superposes FOUR physically-motivated benign supply terms, each drawn from RANDOMISED
ranges DELIBERATELY DISJOINT from the eval VRIPPLE (§3.2):

- Ripple: 1-3 slow sinusoids (v4 has NONE benign; eval has fixed 2). Random count,
  period band, amplitude, phase.
- Load-step transients: 2-6 smooth sigmoid level shifts, random count/width/level/sign.
- Thermal drift: small signed linear + mild quadratic term (kept SMALL and TREND-
  BEARING; note this overlaps morphologically with `fam_drift` (FAULT) and the A.3
  `thermal_trojan_ramp` zero-day — see §3.3 for the disjointness argument: benign
  drift magnitude must stay strictly below `fam_drift`'s 0.6-1.8 range).
- Elevated broadband WHITE noise: sigma drawn UP TO a benign ceiling ABOVE v4's
  current NOISE_SIGMA_MAX=0.5 (this is the load-bearing term — the FP driver). The
  key label lesson: this noise is WHITE (flat spectrum), so the model learns
  "flat broadband energy at high sigma = NO_ATTACK" while the UNKNOWN spread family
  keeps "comb-structured / coloured broadband = anomaly".

Register it in BENIGN_FAMILIES with a share (proposed ~0.15-0.20) so it draws from
the NO_ATTACK class budget. Because BENIGN_FAMILIES are wired into
`build_feature_pool` via `fam_by_class.setdefault(NO_ATTACK, ...)` (`data.py:583-584`),
NO structural change to the pool builder is needed — only the family list grows.

CRITICAL COLOUR DISCIPLINE: `ben_supply`'s noise term must remain WHITE
(`rng.standard_normal`), NOT routed through `_pink_noise`. The whole point is to
plant a FLAT-spectrum broadband negative so `spectral_flatness`/`spectral_slope`
become the discriminator against the coloured/comb UNKNOWN spread family. Feeding it
pink noise would re-collide with `fam_spread_spectrum`.

### 3.2 Train/eval disjointness proof (mirror fam_spread_spectrum vs gen_ssem_pn)

The eval generators are held-out and NEVER imported by the training pipeline:
- `pjdl_eval.py::gen_vripple` and `vripple_specificity.py::gen_vripple` (scratchpad;
  to be re-materialised into `models/robustness/` at execution as EVAL-ONLY, exactly
  as `spread_spectrum_eval.gen_ssem_pn` was — `spread_spectrum_eval.py:16-19,72-108`).
- `pjdl_eval.py::gen_pjdl` (held-out phase attack).

Disjointness (training `ben_supply` ranges MUST differ on every axis):

| axis | EVAL gen_vripple (held-out) | TRAINING ben_supply (proposed, disjoint) |
|---|---|---|
| ripple count | fixed 2 | random 1 or 3 (never exactly 2) |
| ripple period | U(120,400) | disjoint band, e.g. U(60,110) ∪ U(430,900) |
| ripple amp | U(0.05,0.15) | U(0.03,0.09) ∪ U(0.16,0.28) |
| load-step count | fixed 4 | random {2,3,5,6} |
| load-step width | U(n/12,n/4) | disjoint, e.g. U(n/20,n/13) ∪ U(n/3.5,n/3) |
| load-step level | U(-0.30,0.30) | U(-0.22,0.22) with different sign mix |
| drift slope | U(-0.30,0.30)·(t/n) | U(-0.20,0.20) linear + small quadratic |
| noise sigma | fixed 0.12 | random U(0.06, ceiling) EXCLUDING a guard band around 0.12 |
| severity model | single continuous `sev` scalar scaling ALL terms | per-term independent draws (NO global severity scalar) |
| seed | eval SEED 20260714 (+offsets) | TRAIN_SEED 20260711 (+offsets) |

The eval sweep also scales a global `severity` 0..1 (`vripple_specificity.py:32-52`);
`ben_supply` deliberately has NO global-severity parameterisation, so a v5 pass on the
graded sweep measures GENERALISATION to a parameterisation and a scaling model the
model never saw, not memorisation. Honesty block in the training report must state
this table explicitly (mirror `train_model_v4.py:396-400`).

Guard: add a one-line assertion / code comment in `data.py` that no
`models.robustness.*` eval generator is imported by the training path, and keep the
eval generators in `models/robustness/` (import direction is eval → training utils
only, never the reverse), exactly as today.

### 3.3 Drift disjointness caveat (highest data-design risk)

`ben_supply`'s benign drift term overlaps morphology with `fam_drift` (mapped to
FAULT, `data.py:298-313,443`) and the A.3 held-out `thermal_trojan_ramp` zero-day
(`unseen_attacks.py:53-61`, which G5 REQUIRES the model to flag). To avoid teaching
the model to wave through a real thermal-trojan ramp (which would silently drop G5):
- Benign drift magnitude ceiling MUST stay strictly BELOW `fam_drift`'s mag range
  (0.6-1.8) and below `thermal_trojan_ramp`'s slope (0.6-1.0) — cap benign |drift|
  at ~0.20 (matches the eval VRIPPLE's own small drift, which contributed only
  FP=0.14 alone, i.e. the benign drift regime is genuinely low-energy).
- Benign drift is BIDIRECTIONAL (signed) whereas `fam_drift`/`thermal_trojan_ramp`
  are MONOTONIC POSITIVE early-onset — preserve that separation.
- Measurement: G5 per-attack open-set recall on `thermal_trojan_ramp` must stay
  ≥0.80 individually (not just the mean), checked every iteration (§7).

### 3.4 Oversampling / label balance

v4 uses `OVERSAMPLE = {CACHE:3.0, TIMING:6.75, NO_ATTACK:4.0, UNKNOWN:0.20}`
(`train_model_v4.py:104`), seed 20260711. Adding `ben_supply` mass INSIDE the
NO_ATTACK class budget (as a family share, not a new class) means NO_ATTACK's total
count is unchanged — the new negatives displace a slice of base/other-benign draws.
This is deliberate: it does NOT swamp the 8 attack classes or dilute UNKNOWN, and it
keeps the fragile NO_ATTACK/TIMING/UNKNOWN three-way boundary (the entire v4 iteration
war, V4_SESSION_HANDOFF.md) at its tuned ratios.

Proposed v5 delta and justification:
- START byte-identical to v4 OVERSAMPLE (do not move oversample on iteration 1).
  The v4 handoff proved this axis is BISTABLE (below NO_ATTACK 3.5 the smooth basin
  flips wholesale to UNKNOWN; iter-20/-22). Changing family composition AND oversample
  simultaneously would be un-diagnosable.
- If G10 passes but G1 TIMING recall or G4 benign specificity regress, the
  handoff's hard-won rule applies: move CLASS WEIGHT, not augmentation volume
  (iter-17 lesson). Only then consider a small NO_ATTACK oversample bump (e.g.
  4.0→4.5) coupled with the TIMING anchor to preserve the ~1.6875 TIMING/NO_ATTACK
  ratio (the only ratio that held both sides, iter-23).
- UNKNOWN stays 0.20 unless §7 shows the benign broadband negatives are being
  annexed by UNKNOWN rather than NO_ATTACK; if so, the lever is TEMPERATURE (§6 G10),
  not UNKNOWN oversample (raising UNKNOWN oversample would re-widen the anomaly basin
  onto benign — the exact v4 failure).

## 4. Recipe delta vs v4

### KEEPS BYTE-IDENTICAL
- 88-dim feature_version=2; `generate_dataset.batch_power_features` UNCHANGED
  (v1/v2/v3 stay byte-identical under feature_version=1 — do NOT touch the shared
  extractor).
- CNN-LSTM + LayerNorm architecture, 9-class UNKNOWN head.
- PGD adversarial-train stage (`train_model_v4.fit_adversarial`, eps set, adv_fraction).
- Mixed-bag sequence builder, clean-pool sub-pool, KNOWN_COLOR_PROB=0.20,
  BENIGN_LOWPASS_PROB=0.25, TIMING/benign lowpass ranges, FAINT band, SPREAD_FRAC 0.7.
- Temperature-calibration stage (v4 folded T=0.70).
- TRAIN_SEED 20260711 (reproducibility rule; never "retry for variance").

### CHANGES
| item | v4 | v5 | rationale |
|---|---|---|---|
| BENIGN_FAMILIES | bursts/rounds/wander | + `ben_supply` (WHITE broadband + ripple + load + small signed drift), share ~0.15-0.20 | plant the missing "flat-broadband=benign" negative (§1 root cause) |
| NOISE ceiling seen by NO_ATTACK | eff. ≤0.5 | `ben_supply` samples up to a higher benign white-noise ceiling | benign high-energy white must be in-distribution as NO_ATTACK |
| spectral-structure emphasis (optional) | — | MAY up-weight loss/aug on flatness/slope/comb SEPARABILITY only by adding more `ben_supply` vs `fam_spread_spectrum` CONTRAST pairs — never remove/alter features | teach structure-not-energy boundary |
| temperature | T=0.70 | retune ONLY if G10 needs it (raising T softens UNKNOWN over-firing on benign) | last-resort lever, measured on the calib set |
| oversample | as v4 | as v4 initially; conditional NO_ATTACK bump per §3.4 | preserve the bistable boundary |

New training driver: `models/train_model_v5.py` = copy of `train_model_v4.py` with
(a) the new family enabled, (b) H5_PATH `zerotrust_ai_v5.{h5,tflite}`, reports
`training_report_v5.json` / `model_metadata_v5.json`. It MUST NOT overwrite any
v1/v2/v3/v4 artifact. Emphasise in the honesty block the flat-broadband(benign) vs
structured-broadband(attack) boundary and the §3.2 disjointness table.

## 5. Integration fix (must ship with v5)

Problem: `attack_classifier.classify()` (`attack_classifier.py:121`) does
`AttackType(int(pred["attack_index"]))`. `AttackType` has only 0-7 (`:20-28`), so a
v4/v5 UNKNOWN (index 8) raises ValueError — v4/v5 are NOT wire-compatible with the
deployed classifier. `response_engine._attack_type` (`:312-323`) likewise maps an
int 8 through `AttackType(at)` → ValueError, and `handle_attack` (`:130-152`) has no
UNKNOWN branch (would fall through to zero actions).

Fix (non-destructive, ABSTAIN/escalate — never key-wipe/isolate on UNKNOWN):
1. `AttackType` enum: add `UNKNOWN = 8`.
2. `attack_classifier._SEVERITY[AttackType.UNKNOWN] = "MEDIUM"`; add an explicit
   UNKNOWN → `ResponseAction.ALERT_OPERATOR` (monitor+alert, an abstain/escalate
   path), NOT REVOKE/ISOLATE/ROTATE. Keep the `classify()` construction otherwise
   unchanged so index 8 no longer raises.
3. `response_engine.handle_attack`: add an `elif atype == AttackType.UNKNOWN:` branch
   that does `alert_and_escalate` + `monitor` ONLY (actions = ["alert_operator",
   "log_event", "monitor"]) — explicitly NOT `_emergency_key_wipe` / `_isolate_device`.
   Severity MEDIUM. This is the "flag an unrecognised anomaly for human review"
   zero-trust behaviour, safe against a benign-noise false alarm.
4. `response_engine._attack_type`: guard the `isinstance(at,int)` path so an out-of-
   range int returns AttackType.UNKNOWN rather than raising.
5. Tests: extend the existing classifier/response-engine unit tests to assert index-8
   input yields UNKNOWN → ALERT_OPERATOR/monitor and triggers NO destructive action.

Rationale for non-destructive: G10 accepts a residual benign FP up to 0.15 at
severity 1.0. Any UNKNOWN that IS a false alarm must be recoverable (operator review),
never a key-wipe. Attack UNKNOWNs (SSEM-PN/PJDL) are caught at CAMPAIGN level by the
sliding-window detector, where a burst of alerts escalates — single benign traces do
not.

## 6. Acceptance gates — v5 must pass ALL (produce verify_v5_gates.py extending v4)

`verify_v5_gates.py` extends `verify_v4_gates.py`: preserve every v4 gate at ≥ its v4
value, add G10. Strict scoring retained (UNKNOWN on a labelled 8-class sample = ERROR).

| Gate | Threshold (v5) | v4 value | How the recipe PROTECTS it | How it is MEASURED |
|---|---|---|---|---|
| G1 8-class acc8 | ≥0.99 [HARD] + per-class recall ≥0.80 (watch TIMING) | 0.9944; TIMING 0.9975 | family added INSIDE NO_ATTACK budget; oversample unchanged; seed fixed | deployment_readiness_v5.json closed_set_classification.accuracy + per_class recall |
| G2 ECE | ≤0.05 | 0.0289 | temperature stage retained | deployment_readiness_v5 calibration.ece |
| G3 PGD eps=0.1 strict evasion | ≤0.21 (amended) | 0.2067 | PGD adv stage byte-identical; new family is benign-only, does not touch attack boundaries | robustness_v5_offline.json evasion_whitebox.pgd["0.1"] |
| G4 benign specificity (ASCAD raw + domain-matched) | ≥0.95 | pass | benign broadband negatives REINFORCE benign region; watch it does not steal TIMING lowpass band | robustness_v5_ood.json real_trace_ood regimes raw/domain_matched NO_ATTACK.specificity |
| G5 mean open-set recall (A.3 4 zero-days) | ≥0.80 AND thermal_trojan_ramp per-attack ≥0.80 | 0.9925 | benign drift kept small/signed & below fam_drift (§3.3) so ramp stays flagged | robustness_v5_ood.json unseen_attacks mean + per_attack |
| G6 8-class acc @ sigma=0.4 | ≥0.60 | 0.8229 | higher benign white-noise ceiling improves noise robustness, not hurts | deployment_readiness_v5 accuracy_vs_noise_sigma["0.4"] |
| G7 latency p99 ≤10ms; bag N=100 acc ≥0.99 | pass | 2.54ms; 1.0 | architecture unchanged | deployment_readiness_v5 latency + decision_mode_sweep |
| G9 SSEM-PN single-trace=1.0 AND campaign=1.0 [HARD, CLOSED] | =1.0/=1.0 | 1.0/1.0 | UNKNOWN spread family + comb features unchanged; new benign family is WHITE (flat), so it cannot bury the comb cue | custom_attack_eval_v5.json (spread_spectrum_eval --model v5) campaign_detection_rate + stage3 single-trace |
| G10 (NEW) benign supply-noise specificity on HELD-OUT VRIPPLE | FP ≤0.05 @ sev≤0.5; FP ≤0.15 @ sev=1.0; pure-benign FP ≤0.05; campaign-FP on benign burst low; AND held-out PJDL detect ≥0.95 single-trace & campaign=1.0 | v4: 0.74@0.5, 0.9975@1.0 (FAIL) | `ben_supply` plants flat-broadband=benign; structure features separate it from comb attacks | new verify harness runs vripple_specificity.py (graded sweep + component isolation + sliding-window on a benign burst) AND pjdl_eval.py --model v5; parse vripple_specificity_sweep_v5.json + pjdl_zeroday_eval_v5.json |

G10 measurement detail: reuse the EVAL-ONLY scratchpad scripts re-materialised into
`models/robustness/vripple_specificity.py` and `models/robustness/pjdl_eval.py`
(parameterised by `--model`, like `spread_spectrum_eval.py`). G10 asserts, from
`vripple_specificity_sweep_v5.json`: severity_sweep FP at sev∈{0.0,0.10,0.25,0.50}
all ≤0.05, sev=1.0 ≤0.15, sanity pure-benign ≤0.05; and a benign-burst sliding-window
campaign-FP check (feed a benign VRIPPLE burst through `sliding_window_alerts`,
require campaign_detected rate low). From `pjdl_zeroday_eval_v5.json`: stage1
flagged_as_attack ≥0.95 and pjdl_campaign_detection_rate =1.0.

### Highest-risk trade-off (flag explicitly)
Pushing benign-noise FP down must NOT reopen G9 (SSEM-PN) or drop G1 acc8 below 0.99.
The danger: if `ben_supply` noise ceiling is set so high, or its share so large, that
the model learns "broadband energy = benign" too strongly, it will start waving
through the SSEM-PN comb (G9 reopens) — the mirror image of v4's failure. Detection &
stop: on EVERY candidate, run G9 (spread_spectrum_eval) and G1 (deployment_readiness
acc8) FIRST, before declaring a G10 win. If G9 campaign <1.0 OR G1 acc8 <0.99, STOP
and reduce the benign noise ceiling / family share — do not trade attack detection
for specificity. The WHITE-vs-COLOURED/comb discipline (§3.1) is the structural
guard: because `ben_supply` is flat-white and `fam_spread_spectrum` is comb+coloured,
the flatness/slope/comb features (which exist and are unchanged) should let both
coexist — but this must be VERIFIED per run, never assumed.

## 7. Iteration / stop rules

Adoption: GATE-ONLY. Live pipeline stays on v1 until v5 passes ALL gates. Do not touch
v1/v2/v3/v4 artifacts. Back up any candidate checkpoints under
`models/trained/v5_iterN_backup/` before overwriting (v4 handoff rule: the H5 is
overwritten every run and holds the LATEST, not the BEST).

Lesson from v4 (binding): small PGD-probe deltas (300-sample) are NOISE — iter-25
showed a probe advantage (0.1806 / 0.1718) that vanished under the full battery
(identical 0.2067). Confirm EVERY checkpoint pick with the FULL gate battery, never a
300-sample probe. Likewise confirm G10 FP with the full 400-trace sweep, not a spot
check.

Ordered iteration loop (each iteration = one full train + full gate battery):
1. Iter-1: v4 recipe + `ben_supply` (share ~0.15, white-noise ceiling ~0.8), all
   oversample/temperature byte-identical to v4. Train (seed 20260711, ~35-40 min).
2. Quick pre-gate diagnostics (seconds, before the full battery):
   - G10 FP proxy: run vripple_specificity.py --model v5 (graded sweep).
   - G9 proxy: spread_spectrum_eval.py --model v5 (campaign).
   - G4 proxy: the ASCAD dm benign check (V4_SESSION_HANDOFF §"quick G4 check").
3. Go/no-go after each run:
   - If G9 <1.0/1.0 OR G1 acc8 <0.99 → NO-GO: reduce benign noise ceiling or family
     share; the structure boundary is not holding. Never proceed on a G10 win alone.
   - If G10 fails (FP still high) but G9/G1 intact → increase benign-noise coverage:
     first RAISE the noise ceiling / add contrast, then (only if annexation to
     UNKNOWN is observed in the class breakdown) raise calibration T; move oversample
     LAST, per §3.4.
   - If G4/G1-TIMING regress → the new benign family stole the TIMING lowpass band;
     move class weight (TIMING/NO_ATTACK ratio), do not add augmentation volume.
   - If G5 thermal_trojan_ramp <0.80 → benign drift too aggressive; tighten §3.3 cap.
4. Full battery (mandatory before any adoption claim), in the v4 verification-chain
   order: deployment_readiness_v5 (G1/G2/G6/G7) → spread_spectrum_eval (G9) →
   evaluate_ood (G4/G5) → evaluate_robustness (G3) → vripple_specificity + pjdl_eval
   (G10) → verify_v5_gates.py → pytest + verify_phase12_FINAL (regression, v5 additive).
5. Repeat until a single checkpoint passes the FULL battery.

"v5 ACCEPTED" means: one checkpoint (backed up, reproducible from its recorded
config + seed 20260711) for which verify_v5_gates.py returns all_pass=True — every v4
gate at ≥ its v4 value AND G10 met — AND pytest + verify_phase12_FINAL are green
(unaffected, v5 additive) AND the integration fix (§5) unit tests pass. Then document
in vlsi/ENG_NOTES.md ("v5 specificity hardening" + iteration ledger), leave
v1/v2/v3/v4 untouched, LOCAL ONLY (pre-patent, no push).

## 8. Risk / rollback

- Rollback is trivial: v5 is a new artifact set; if it fails or regresses, discard
  `zerotrust_ai_v5.*` and the live pipeline (v1) is unaffected. The integration fix
  (§5) is additive and backward-compatible (index 8 handling) — safe to keep even if
  v5 is not adopted, since it also makes v4 wire-compatible.
- Biggest risk: the G9/G10 tension (§6). Mitigation: white-vs-comb discipline +
  G9-first gating on every run.
- Second risk: G5 thermal-ramp erosion from benign drift overlap (§3.3). Mitigation:
  per-attack G5 check + small signed benign drift cap.

## 9. Thresholds flagged as potentially unrealistic (reviewer note)
- G10 "FP ≤0.05 at severity ≤0.5" is aggressive given v4 sits at 0.74 there and the
  benign noise term at full strength alone caused 0.90 FP. It is achievable in
  principle (the discriminating features exist), but expect it to be the binding gate
  and possibly to need 3-6 iterations; if the flatness/comb features cannot fully
  separate at the deepest severity, a small relaxation at sev≤0.5 (e.g. ≤0.08) may be
  warranted — to be decided empirically, not pre-conceded.
- G1 acc8 ≥0.99 (HARD) simultaneously with G10 is tight: v4 reached 0.9944 only after
  25 iterations of NO_ATTACK/TIMING/UNKNOWN boundary tuning, and adding a new benign
  family perturbs exactly that boundary. Keeping oversample fixed on iter-1 is the
  hedge, but this pairing is the second-most-likely stall point after G10.
- All other gates (G3 amended 0.21, G4 0.95, G5 0.80, G6 0.60, G7, G9 1.0/1.0) are
  inherited at their v4-passing values and are realistic since the recipe changes are
  benign-only and additive.

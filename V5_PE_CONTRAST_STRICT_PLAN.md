# V5 P-E CONTRAST STRICT-CLOSURE PLAN — lift PJDL stage-3 VRIPPLE contrast 0.9075 → >=0.95

> **HISTORICAL RECORD — banner added 2026-08-01. Do not follow this file's deployment statements.**
> Executed as iterations 17/18/19 and closed as a **NEGATIVE result** (`FUTURE_WORK.md` §5 — do not re-run without a new mechanism).
> The live stack has served **`zerotrust_ai_v6`** since the Workstream B cutover (2026-07-26, `ZT_MODEL_VERSION=v6`, rollback `=v1`), with `ZT_WINDOW_ALERT=10:3` armed.
> Every "the live pipeline stays on v1" / "vN is gate-only" statement below was **true when written** and is kept unedited on purpose — this file is evidence, not documentation of the current system.
> For current state read `current_state.md`, `README.md` and `FUTURE_WORK.md`.


> STATUS: PLAN ONLY (written 2026-07-19). Nothing has been trained, no model or
> code has been modified. Executes as **iter-17 (+18/19)** of the v5 lineage.
> Companions: `V5_FORWARD_PLAN.md`, `V5_SPECIFICITY_PLAN.md`,
> `vlsi/ENG_NOTES.md` ("V5 G10-PJDL CLOSURE"), memory `v5_iteration_state.md`.
> LOCAL ONLY — no git remote/push (pre-patent).

---

## 0. HARD CONSTRAINT — READ FIRST, APPLIES TO EVERY STEP BELOW

**MAINTAIN EVERY CURRENT PARAMETER / METRIC AT ANY COST — NO COMPROMISE.**
The deployed gate-only model `models/trained/zerotrust_ai_v5.h5`
(**iter-16b ep6**, ckpt `_v5i16b_g3fz_ep6.keras`, calib **T=0.25**, h5 **md5
ed267812**) took 16+ iterations across three axes (specificity, PJDL, G3/G5)
to reach. It passes **ALL 10 gates** (`verify_v5_gates.py` all_pass +
`verify_g10_pjdl_closure.py` 12/12). The ONLY open flag is the user-accepted
p-e amendment (0.95 → 0.89, accepted 2026-07-19). This plan lifts p-e back to
strict **>= 0.95** and moves NOTHING else. Every candidate must clear the full
DO-NOT-REGRESS table (§2) before any promotion talk. Known landmines, each of
which has already destroyed an iteration and MUST be guarded:

- **"ANY unfrozen-CNN movement re-opens VRIPPLE"** — proven three times
  (iter-11 uniform low-LR, iter-13/13b differential LR {0.02, 0.05}, iter-15
  uniform 5e-5). Therefore: **the CNN stays frozen in every training step of
  this plan.** No `--cnn-lr-scale`, no unfrozen `--stage adv`.
- **acc8 erosion** — head movement that learns new boundaries eats G1
  (iter-16 ep3/4 failed acc8 alone). Hard screen acc8 >= 0.99 first.
- **latest-vs-best trap** — `train_model_v5.py --stage adv` exports the LATEST
  epoch into `zerotrust_ai_v5.h5` at run end, clobbering the promoted h5
  (this bit iter-13; restore procedure in §5.1). **Back up the h5 BEFORE any
  training run.**
- **T is folded into the final Dense; frame argmax is T-invariant** — do not
  attempt a calibration-only fix of p-e; it cannot work (iter-2 finding).

---

## 1. Objective and success criterion

**One-line success criterion:** on the promoted-candidate model,
`models/robustness/pjdl_eval.py` stage-3
(`stage3_vripple_specificity.called_NO_ATTACK`, the p-e check of
`verify_g10_pjdl_closure.py`) **>= 0.95 strict**, while EVERY row of the
DO-NOT-REGRESS table (§2) holds at its stated bar — then revert the p-e bar in
`verify_g10_pjdl_closure.py` from the amended 0.89 back to 0.95 and re-verify
12/12 PASS + `verify_v5_gates.py` all_pass.

What p-e actually measures (read `models/robustness/pjdl_eval.py::stage3`,
lines 166–177): 400 held-out `gen_vripple(..., severity=1.0)` benign
supply-noise traces (from `models/robustness/vripple_specificity.py`, eval
seed `SEED+33` with `SEED=20260714`) pushed through the deployed
`Predictor`; p-e = fraction called NO_ATTACK. Current value **0.9075**
(363/400; misses: TIMING 11, FAULT 14, UNKNOWN 12 — see
`models/robustness/reports/pjdl_zeroday_eval_v5i16bep6.json`). 0.95 needs
<= 20 misses out of 400, i.e. recover ~17 traces. Note p-e is a stricter
redundant restatement of the G10 sweep bar (fp@sev1.0 <= 0.15, currently
0.1075 — passing); only p-e is short.

---

## 2. DO-NOT-REGRESS TABLE (exact current values, iter-16b ep6 battery)

Sources: `models/trained/v5_iter16b_backup/verify_v5_gates_result.json`,
canonical `*_v5.json` reports under `models/robustness/reports/`,
`current_state.md` ITER-16b block. A candidate that misses ANY row is a
**hard no-go** — discard, do not "trade".

| Gate | Metric | Current value | Bar (keep) |
|---|---|---|---|
| G1 | 8-class single-trace acc (HARD) | **0.9978** | >= 0.99 |
| G1 | min per-class recall | **0.9925** | >= 0.80 (hold ~current) |
| G2 | ECE | **0.0028** | <= 0.05 |
| G3 | PGD eps=0.1 strict evasion (amended v4 bar) | **0.1967** | <= 0.21 |
| G4 | ASCAD raw spec / dm spec / dm DPA recall | **1.0 / 1.0 / 0.987** | >= 0.95 / 0.95 / 0.80 |
| G5 | thermal_trojan_ramp open-set recall | **0.95** | >= 0.80 |
| G5 | mean open-set recall | **0.9842** | >= 0.80 |
| G6 | 8-class acc @ sigma=0.4 | **0.8229** | >= 0.60 |
| G7 | latency p99 / bag N=100 acc | **1.5 ms / 1.0** | <= 10 ms / >= 0.99 |
| G9 | SSEM-PN campaign / single-trace (HARD) | **1.0 / 1.0** | == 1.0 / 1.0 |
| G10 | VRIPPLE FP @ sev {0,.10,.25,.50} | **0.0025 / 0.0 / 0.005 / 0.0075** | <= 0.05 each |
| G10 | VRIPPLE FP @ sev 1.0 | **0.1075** | <= 0.15 |
| G10 | pure-benign FP | **0.0025** | <= 0.05 |
| G10 | benign-burst campaign @ sev 0.5 & 1.0 | **False / False** | must stay False |
| G10-PJDL (amended) | single-trace detect | **0.71** | >= 0.54 |
| G10-PJDL (amended) | campaign rate | **0.857** | >= 0.857, misses pinned to exactly (0.4, 0.15) |
| p-e (TARGET) | PJDL stage-3 VRIPPLE contrast | **0.9075** | lift to **>= 0.95** |
| p-f | SSEM-PN campaign / open-set (closure script) | **1.0 / 1.0** | == 1.0 / 1.0 |

Also hold: acc8 >= 0.99 in the fast deployment-readiness proxy used for
per-epoch screening; `_v5i16b_g3fz_ep6` was 0.9988 on that proxy.

---

## 3. Root cause — why p-e sits at ~0.91

1. **It is a head-only PGD side-effect, not a data/architecture flaw.**
   iter-12 ep2 (pre-G3-hardening) had p-e = **0.96**
   (`g10_pjdl_frontier_study_v5.json::accepted_profile.vripple_specificity_stage3`).
   The freeze-CNN head-only PGD fine-tune that closed G3 (PGD 0.4033 →
   0.2733 → 0.1967) and G5 (thermal 0.54 → 0.95) dragged p-e down
   **monotonically with adversarial epochs**: i16b ep1..ep6 =
   0.9425 / 0.925 / 0.9125 / 0.895 / 0.905 / 0.9075
   (reports `pjdl_zeroday_eval_v5i16bep{1..6}.json`), while PGD fell
   0.2567 → 0.1967. Adversarial margin-sharpening of the LSTM/head pulls
   high-severity benign supply noise (sev=1.0, mean_confidence 0.8638)
   across the TIMING/FAULT boundaries — the ep6 misses are mostly
   **labelled-class flips (TIMING 11 + FAULT 14), not UNKNOWN (12)**,
   i.e. a boundary-sharpness artifact, not the v4-style "broadband =
   suspicious" UNKNOWN blind spot.
2. **A 1-D frontier along the adv-epoch axis:** no i16b epoch satisfies both
   (ep1: p-e 0.9425 but PGD 0.2567 > 0.21; ep6: PGD 0.1967 but p-e 0.9075).
   The plan must *bend* this frontier (benign-anchored objective or
   weight interpolation), not slide along it.
3. **Why NOT the (0.4,0.15) channel-capacity story:** that argument
   (`g10_pjdl_frontier_study_v5.json::failing_cell`) explains the *campaign*
   floor 0.857 — the faint PM cell sits inside benign clock-energy in 88-dim
   magnitude features, proven in optimizer-space (iters 11/13/13b, ceiling
   scale-invariant) and head-space (iter-14 aux probe, faint-cell recall
   0.000 at every FP-viable tau). p-e is a *different*, easier problem:
   benign-side specificity at high severity, which the model already achieved
   (0.96) before the G3 push. **This is why strict p-e closure is plausible
   without touching the PJDL amendment.** Note the campaign floor itself
   stays amended — this plan does NOT attempt strict PJDL (that is future-work
   item 2, feature_version=3).
4. **feature_version=3 phase-coherence channel is NOT the lever here** —
   it addresses the faint PM cell (phase structure), not benign supply-noise
   specificity, at the cost of a from-scratch retrain that restarts the
   25-iteration NO_ATTACK/TIMING/UNKNOWN boundary war (V5_FORWARD_PLAN §4.3)
   and would put every row of §2 at risk. It is ranked last (§4.4).

---

## 4. Candidate approaches, ranked

All candidates start from checkpoints in
`models/trained/v5_iter16b_backup/` (ep6 = `_v5i16b_g3fz_ep6.keras`) or
`models/trained/v5_iter12_backup/` (`_v5i12_fz_ep2.keras`, p-e 0.96 anchor).
Crucial structural fact: **both lineages share BYTE-IDENTICAL frozen CNN
weights** (every checkpoint since iter-12 was trained with Conv1D/BN
`trainable=False`; the freeze persists in the .keras files — the iter-13
trainer.py fix confirmed this). Anything done only to LSTM/head inherits the
iter-12/16 structural VRIPPLE protection.

### 4.1 RANK 1 — Weight-space interpolation ep6 ↔ iter-12 ep2 (zero training)

- **Hypothesis.** ep6 (PGD 0.1967, p-e 0.9075) and iter-12 ep2 (PGD 0.4033,
  p-e 0.96) differ ONLY in LSTM/head weights on a shared frozen CNN. Linear
  interpolation W(a) = (1-a)·W_ep6 + a·W_ep2 traces a low-loss path (same
  basin — ep6 descends from ep2 via 12 small head-only adv epochs at 5e-5).
  PGD margin degrades slowly near a=0 while benign specificity recovers
  faster; a point a* in ~[0.1, 0.3] may give PGD <= 0.21 AND p-e >= 0.95.
- **Commands.** New scratchpad-only script (do NOT commit into models/ unless
  promoted), `interp_v5i17.py`: load both .keras via
  `tf.keras.models.load_model`, assert per-layer weight-shape equality and
  CNN (Conv1D/BatchNormalization) weight equality (`np.allclose` — abort if
  not identical), set interpolated weights, save
  `models/trained/_v5i17_interp_a{a}.keras` for a in
  {0.10, 0.15, 0.20, 0.25, 0.30, 0.40}. NOTE both source ckpts carry folded
  T (ep6 T=0.25 lineage; ep2 also finalized T=0.25) — interpolation of the
  final Dense is well-defined; finalize survivors with
  `--stage calib --temperature 0.25` anyway (re-checks G2 on the battery).
- **Files touched:** none in-repo until promotion (scratchpad script +
  `_v5i17_interp_*.keras` artifacts, backup dir `v5_iter17_backup/`).
- **Expected effect:** p-e recovers toward 0.96 roughly linearly in a; PGD
  rises from 0.1967 — headroom to 0.21 is small (~0.013), so viable a may be
  narrow or empty. Cheap to find out (one afternoon, no training).
- **Risk to §2:** LOW (CNN untouched ⇒ VRIPPLE/G9 structurally protected;
  G1/G5/PJDL floor to be screened). Main risk: **G3 headroom** — screen PGD
  on every survivor with the FULL A.1 battery, not a probe (v4 iter-25
  lesson: 300-sample probes are noise).
- **Hard no-go screen:** per §5.4. Additionally, discard any a where PGD
  full-battery > 0.21 or p-e < 0.95 — no partial credit, no bar-shopping.

### 4.2 RANK 2 — Benign-anchored freeze-CNN head-only fine-tune (iter-18)

- **Hypothesis.** The p-e loss is concentrated in high-severity benign
  supply noise flipping to TIMING/FAULT. One-to-two additional **freeze-CNN**
  adv epochs at LOW lr from ep6, with the benign anchor strengthened in the
  batch mix, re-pins those traces without giving back the PGD margin
  (adversarial examples still present at `adv_fraction 0.9`; only the benign
  emphasis changes).
- **Exact commands** (flags verified against `models/train_model_v5.py`):
  ```powershell
  $env:PYTHONPATH="."
  python models/train_model_v5.py --stage adv --freeze-cnn `
      --ckpt "models/trained/v5_iter16b_backup/_v5i16b_g3fz_ep6.keras" `
      --adv-lr 2e-5 --adv-epochs 4 --adv-ckpt-prefix _v5i18_pe_ep
  ```
  (`--freeze-cnn` and `--cnn-lr-scale` are mutually exclusive by argparse
  guard; the ckpt already persists trainable=False, consistent with the flag.)
  Variant knob if the plain run moves p-e < ~0.94 by ep2: add a
  **correlated-severity high-sev `ben_supply` emphasis** — a small,
  reviewed code change in `models/training_v2/data.py` raising the
  correlated-severity mode probability for `ben_supply` draws in the ADV pool
  only (iter-3 already added the correlated mode; reuse it, do NOT touch
  eval-side `gen_vripple`, do NOT move ripple bands — the iter-1/iter-2
  disjointness discipline in the `train_model_v5.py` honesty block, lines
  408–422, is load-bearing).
- **Files touched:** none for the plain run (existing flags only);
  `models/training_v2/data.py` only for the variant (flag-gated, default-off,
  RNG-stream-identical when off — same standard as `pm_prob` in iter-14).
- **Expected effect:** p-e 0.9075 → 0.94–0.96 within 1–2 epochs; PGD drifts
  up slightly per epoch (the i16b trajectory rose ~0.01–0.03/epoch in
  reverse) — pick the earliest epoch clearing both.
- **Risk to §2:** MEDIUM-LOW. CNN frozen ⇒ VRIPPLE protected (proven under
  adv pressure in iter-16). Risks: G3 gives back the 0.013 headroom
  (screen full PGD every survivor); acc8 erosion (screen first); PJDL single
  0.71 drifting below 0.54 (screen); G5 thermal 0.95 (battery-only — run it
  on the finalist).
- **Hard no-go screen:** §5.4, PGD full battery mandatory per survivor.

### 4.3 RANK 3 — Interpolate 4.1 within the i16b trajectory (ep1 ↔ ep6)

Same mechanics as 4.1 but anchored at `_v5i16b_g3fz_ep1.keras`
(p-e 0.9425, PGD 0.2567). Only worth trying if 4.1's a-sweep shows the
PGD/p-e trade is favorable but the ep2 anchor's PGD 0.4033 is too costly;
the ep1 anchor gives less p-e headroom (max 0.9425 < 0.95 at a=1, so it only
works combined with 4.2's fine-tune). Treat as a refinement, not a primary.

### 4.4 RANK 4 — feature_version=3 phase-coherence channel (DO NOT USE for p-e)

Recorded for completeness because it is V5 future-work item (2): a 92-dim
extractor branch (clock-bin energy, sideband shoulders, sideband-to-carrier
ratio, period-64 phase-coherence statistic; V5_FORWARD_PLAN §4.3). It targets
**strict PJDL** (the (0.4,0.15) cell), not p-e; requires from-scratch retrain,
forfeits the iter-7/12/16b lineage, and puts EVERY §2 row back in play.
**No-go for this plan.** If 4.1–4.3 all fail, STOP and report to the user —
options then are (a) keep the accepted 0.89 amendment (it is documented,
user-accepted, and above the sweep-equivalent 0.85), or (b) schedule fv3 as
its own phase where strict p-e and strict PJDL are closed together. Never
self-approve either path.

---

## 5. Execution ladder (verbatim-runnable)

### 5.0 Environment and invariants

- Windows 11, PowerShell, repo root
  `C:\Users\rajan\Documents\PROJECTS\VLSI\Hardware Zero-Trust IoT with Side-Channel AI Defense`.
- Always `$env:PYTHONPATH="."` before any models/ script.
- **Train seed 20260711** (default in `train_model_v5.py`); eval seed
  20260714 is baked into the harnesses. Never retry a run "for variance".
- v5 is GATE-ONLY; live pipeline stays on v1. Never overwrite v1–v4 artifacts.

### 5.1 Backup FIRST (before anything else)

```powershell
New-Item -ItemType Directory -Force models/trained/v5_iter17_backup
Copy-Item models/trained/zerotrust_ai_v5.h5     models/trained/v5_iter17_backup/zerotrust_ai_v5_pre_i17_ed267812.h5
Copy-Item models/trained/zerotrust_ai_v5.tflite models/trained/v5_iter17_backup/zerotrust_ai_v5_pre_i17.tflite
Get-FileHash -Algorithm MD5 models/trained/v5_iter17_backup/zerotrust_ai_v5_pre_i17_ed267812.h5
# MUST print ED267812... — if not, STOP: the on-disk h5 is not the adopted model.
```

**Restore procedure** (established; used after iters 13/14/15) if any run
clobbers `zerotrust_ai_v5.h5`:
1. Preferred (byte-identical): `Copy-Item models/trained/v5_iter16b_backup/zerotrust_ai_v5_ADOPTED_i16bep6_ed267812.h5 models/trained/zerotrust_ai_v5.h5`
   (or the §5.1 copy), verify md5 == ed267812, then regenerate the tflite via
   re-calib OR copy `zerotrust_ai_v5_ADOPTED_i16bep6.tflite` back.
2. Fallback (re-calib):
   `python models/train_model_v5.py --stage calib --ckpt models/trained/v5_iter16b_backup/_v5i16b_g3fz_ep6.keras --temperature 0.25`
   — md5 may DIFFER (h5 serialization nondeterminism, iter-13 precedent
   4ef8de1d→6f7eeb32); then verify EXACT profile match: `pjdl_eval.py`
   verdict {0.71, 0.8571, 0.9075} + `spread_spectrum_eval.py` 1.0/1.0.
   Note: re-calib also rewrites `training_report_v5.json` /
   `model_metadata_v5.json` (cosmetic; verify_v5_gates reads neither).

### 5.2 Step 1 — baseline re-confirm (fast, optional but recommended)

```powershell
$env:PYTHONPATH="."
python models/robustness/pjdl_eval.py --model models/trained/zerotrust_ai_v5.h5 --out-prefix pjdl_zeroday_eval_v5i17base
# expect verdict {'pjdl_singletrace': 0.71, 'pjdl_campaign': 0.8571, 'vripple_specificity': 0.9075}
python verify_v5_gates.py            # expect all_pass
python verify_g10_pjdl_closure.py    # expect 12/12 PASS (p-e at amended 0.89)
```

### 5.3 Step 2 — iter-17: interpolation sweep (approach 4.1)

1. Write `interp_v5i17.py` in the scratchpad (spec in §4.1: shape assert +
   CNN-equality assert + a-sweep {0.10,0.15,0.20,0.25,0.30,0.40} →
   `models/trained/_v5i17_interp_a{a}.keras`).
2. For EACH a, run the screen of §5.4 on the raw .keras (screens accept
   `--model` paths to .keras via the same Predictor loader used for epochs
   in iters 13–16; if a screen insists on h5, calib the single candidate
   first with `--temperature 0.25`).
3. Kill-order: if a=0.40 still has p-e < 0.95, the trade is unfavorable →
   abandon 4.1, go to §5.5. If small a already breaks PGD, try 4.3's ep1
   anchor once, then §5.5.
4. Move all `_v5i17_interp_*.keras` + screen logs into
   `models/trained/v5_iter17_backup/` when done. Screen reports named
   `*_v5i17a{a}` under `models/robustness/reports/`.

### 5.4 The hard no-go screen (EVERY candidate, in this order — stop at first fail)

```powershell
$env:PYTHONPATH="."
# (1) G9 + acc8 gate-first (HARD):
python models/robustness/spread_spectrum_eval.py --model <CAND> --out-prefix custom_attack_eval_v5i17aXX
#     -> campaign 1.0 AND single-trace open-set 1.0, else DISCARD
#     acc8 proxy (deployment-readiness) >= 0.99, else DISCARD
# (2) PJDL + p-e (the objective) + VRIPPLE:
python models/robustness/pjdl_eval.py --model <CAND> --out-prefix pjdl_zeroday_eval_v5i17aXX
#     -> stage3 called_NO_ATTACK >= 0.95 (TARGET), single >= 0.54,
#        campaign >= 0.857 with misses ⊆ {(0.4,0.15)}, else DISCARD
python models/robustness/vripple_specificity.py --model <CAND> --out-prefix vripple_specificity_sweep_v5i17aXX
#     -> FP <= 0.05 @ sev<=0.5, <= 0.15 @ 1.0, pure-benign <= 0.05,
#        BOTH benign-burst campaigns False, else DISCARD
# (3) G3 FULL battery (survivors only — never a probe):
python models/robustness/evaluate_robustness.py --model <CAND> --out models/robustness/reports/robustness_v5i17aXX_offline.json
#     -> PGD eps=0.1 strict evasion <= 0.21, else DISCARD
```

### 5.5 Step 3 — iter-18: benign-anchored fine-tune (approach 4.2, only if 4.1 fails)

```powershell
# BACK UP the h5 again (the adv stage WILL clobber it at run end):
New-Item -ItemType Directory -Force models/trained/v5_iter18_backup
Copy-Item models/trained/zerotrust_ai_v5.h5 models/trained/v5_iter18_backup/zerotrust_ai_v5_pre_i18_ed267812.h5
$env:PYTHONPATH="."
python models/train_model_v5.py --stage adv --freeze-cnn `
    --ckpt "models/trained/v5_iter16b_backup/_v5i16b_g3fz_ep6.keras" `
    --adv-lr 2e-5 --adv-epochs 4 --adv-ckpt-prefix _v5i18_pe_ep
# then IMMEDIATELY restore zerotrust_ai_v5.h5 per §5.1 (the run exported ep4=LATEST),
# and screen _v5i18_pe_ep{1..4}.keras per §5.4 (reports *_v5i18ep{N}).
```
Escalate to the data.py correlated-severity variant (§4.2) only if p-e
doesn't reach 0.95 by ep2 AND PGD is still <= 0.21 at ep1–2 (i.e. the
direction is right but the dose is short). If PGD breaks by ep1, the
frontier is tight → try `--adv-lr 1e-5`, one run, then stop and report.

### 5.6 Step 4 — promotion of a winner (ALL of these, in order)

1. Finalize: `python models/train_model_v5.py --stage calib --ckpt <WINNER>.keras --temperature 0.25`
   (drop `--temperature` and let it search ONLY if G2 fails on the battery).
2. **FULL battery** (never promote on the screen alone), writing the
   canonical `*_v5` prefixes so the verify scripts read the new numbers:
   `deployment_readiness.py`, `evaluate_ood.py`, `evaluate_robustness.py`,
   `pjdl_eval.py --out-prefix pjdl_zeroday_eval_v5`,
   `vripple_specificity.py --out-prefix vripple_specificity_sweep_v5`,
   `spread_spectrum_eval.py --out-prefix custom_attack_eval_v5` — all with
   `--model models/trained/zerotrust_ai_v5.h5`. FIRST back up the current
   canonical set: copy the existing `*_v5.json/.txt` canonical reports to
   `models/trained/v5_iter1X_backup/canonical_reports_pre_i1X/`
   (precedent: `v5_iter12_backup/canonical_reports_pre_i16b/`).
3. Check EVERY row of §2 against the new battery. One miss = full rollback
   (§5.7).
4. **Only now** edit `verify_g10_pjdl_closure.py`: restore the p-e bar
   `0.89` → `0.95` (line ~86) and update the amendment comment/verdict string
   to record strict restoration (keep the historical amendment text — it is
   part of the audit trail). Run it: expect **12/12 PASS at the strict bar**.
5. `python verify_v5_gates.py` → all_pass. `python verify_g3_closure.py` /
   regression suite untouched (v5 is gate-only; no pipeline files change).
6. Record: new h5 md5 (`Get-FileHash -Algorithm MD5`), backup the adopted
   copy as `models/trained/v5_iter1X_backup/zerotrust_ai_v5_ADOPTED_i1XepN_<md5>.h5`
   (+ tflite), append terse entries to `current_state.md` (keep it SHORT) and
   a detail section to `vlsi/ENG_NOTES.md`; update memory
   `v5_iteration_state.md`. **Ask the user to confirm adoption** — the
   current ed267812 model was user-accepted; superseding it requires explicit
   user sign-off even though this is a strict improvement.

### 5.7 Rollback

Any regression discovered at ANY stage: restore per §5.1 (target md5
ed267812), re-run `verify_v5_gates.py` + `verify_g10_pjdl_closure.py`
(expect all_pass / 12/12 at the amended 0.89 bar), confirm the canonical
`*_v5` reports still carry the ep6 numbers (re-run the battery against the
restored h5 if any canonical report was overwritten), and record the failed
iteration's evidence in its backup dir. The amended state is a valid,
user-accepted resting point — never leave the repo between states.

---

## 6. Acceptance summary

- **ACCEPT** iff: p-e >= 0.95 strict AND every §2 row holds AND
  `verify_g10_pjdl_closure.py` 12/12 at the restored 0.95 bar AND
  `verify_v5_gates.py` all_pass AND user confirms adoption.
- **REJECT / STOP** if: 4.1 sweep empty AND 4.2 (plain + variant + 1e-5)
  epochs all fail the §5.4 screen. Then report; do NOT proceed to fv3
  (§4.4) or amend anything without a user decision.
- Report naming: `*_v5i17a{alpha}` (interpolation), `*_v5i18ep{N}`
  (fine-tune), canonical `*_v5` only at promotion. Backups
  `models/trained/v5_iter17_backup/`, `v5_iter18_backup/` (ckpts + train +
  screen logs + pre-run h5 copy — same convention as `v5_iter{1..16b}_backup/`).
- Honesty: all p-e / VRIPPLE / PJDL numbers are on SYNTHETIC held-out
  generators (eval seed 20260714, never trained on); real-silicon validation
  (Nexys A7-50T) remains separate future work.

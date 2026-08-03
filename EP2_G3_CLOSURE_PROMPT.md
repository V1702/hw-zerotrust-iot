# Planning-agent prompt — close the ep2 G3 near-miss

> **HISTORICAL RECORD — banner added 2026-08-01. Do not follow this file's deployment statements.**
> **The ep2 near-miss lead itself is still OPEN** (`FUTURE_WORK.md` §3.1) — only the deployment statements in this file are stale.
> The live stack has served **`zerotrust_ai_v6`** since the Workstream B cutover (2026-07-26, `ZT_MODEL_VERSION=v6`, rollback `=v1`), with `ZT_WINDOW_ALERT=10:3` armed.
> Every "the live pipeline stays on v1" / "vN is gate-only" statement below was **true when written** and is kept unedited on purpose — this file is evidence, not documentation of the current system.
> For current state read `current_state.md`, `README.md` and `FUTURE_WORK.md`.


> # ⚠️ SUPERSEDED 2026-08-03 — DO NOT EXECUTE. THE PREMISE BELOW IS FALSE.
>
> **There is no 0.0067 gap. ep2 does not fail G3.** See `EP2_G3_FINETUNE_RESULT.md`
> (commit `93e2f72`). The table below compares ep6 at `eval_seed 20260714` against ep2 at
> `20260702`, and quotes the **pre-amendment legacy** `evasion_success_rate` key. The gate
> (`verify_v5_gates.py:104`) has read `evasion_success_rate_detection` since the
> user-accepted 2026-07-21 detection-scoping amendment. Measured at the common seed on the
> real gate: **ep2 0.1100 vs deployed ep6 0.1233, bar ≤0.21 — ep2 PASSES and beats the
> deployed model.** ep2 screens 10/10 gates + PJDL 12/12 unmodified. The fine-tune this
> document plans was never run because there was nothing to recover.
>
> Kept for the record only. Do not build a plan on it.

Copy the block below verbatim to a planning agent when starting this work.

---

## TASK

Produce an executable plan to close a **0.0067 gap on one gate**.
**[SUPERSEDED — the gap does not exist. See the banner above.]**

Candidate checkpoint `models/trained/v5_iter16b_backup/_v5i16b_g3fz_ep2.keras`
is strictly better than the deployed `zerotrust_ai_v5` on four of five measured
axes and fails on exactly one. Your job is to plan how to recover that single
axis **without giving back any of the gains**, or to prove with evidence that it
cannot be done.

Real-gate measurements, 2026-07-20, full gate path (not an off-line probe):

| metric (bar) | deployed ep6 | ep2 |
|---|---|---|
| acc8 | 0.9978 | **0.9991** |
| **PGD@0.1 white-box evasion (G3, <=0.21)** | ~~0.1967 PASS~~ | ~~0.2167 FAIL~~ **← BOTH WRONG: seed-mismatched, and on the superseded legacy key. Real gate: ep6 0.1233, ep2 0.1100, both PASS** |
| p-e VRIPPLE benign specificity | 0.9075 | **0.9250** |
| PJDL single-trace recall (G10, >=0.54) | 0.7100 | **0.7150** |
| G9 spread-spectrum campaign (>=0.90) | 1.0000 | 1.0000 |

Target: **PGD@0.1 <= 0.21 on the real gate path**, while holding acc8 >= 0.9978,
p-e >= 0.9075, PJDL >= 0.7100, G9 >= 0.90, and passing all 10 gates via
`verify_v5_gates.py` + `verify_g10_pjdl_closure.py`.

## READ THIS BEFORE PLANNING — three failed approaches, do not re-propose them

`vlsi/ENG_NOTES.md`, section dated 2026-07-20, is the full record. Summary:

1. **iter-17, all-layer weight interpolation ep6 -> iter-12 ep2.** p-e reaches
   0.95 only at alpha >= 0.30, but PGD@0.1 rises ~0.167 per unit alpha, so
   G3 needs alpha <= ~0.08. No feasible alpha.
2. **iter-18, benign-anchored freeze-CNN head-only fine-tune** (4 ep, lr 2e-5).
   p-e flat to negative; miss set a strict superset of ep6's.
3. **iter-19, partial-subset interpolation** (read-out layers only, LSTM pinned).
   At full throw p-e maxes at 0.9425 while PJDL collapses to 0.5625.

**The decisive structural finding (31-checkpoint, 4-axis Pareto sweep):** p-e,
PJDL single-trace recall and PGD margin ride the **same decision boundary**.
Every checkpoint that raises p-e lowers PJDL, monotonically. No checkpoint of 31
dominates ep6 on all four axes. Deployed ep6 is the **only** one of the 31 that
clears G3 at all. Your plan must state explicitly why it expects to escape this
coupling; "fine-tune and hope" is not a plan.

**Diagnosed root cause of the coupled region:** in the frozen 88-dim feature
space the ~37 misrouted VRIPPLE traces have negative margin to attack centroids
(mean d_attack - d_NO_ATTACK = -0.127, vs +1.358 for correct traces). Genuine
feature collision, stable since epoch 1.

## HARD CONSTRAINTS — violating any of these invalidates the plan

- **The CNN stays frozen in every training step.** No `--cnn-lr-scale`, no
  unfrozen `--stage adv`. Unfrozen-CNN movement re-opens VRIPPLE — proven in
  iters 11, 13, 13b, 15.
- **Deployed `zerotrust_ai_v5` must not be compromised at any cost.** h5 md5
  `ed267812f9e67ba38bb8923175a4759e`, tflite `faf9e42389e55fb69abab881d2ef242a`.
  Verify both after every step.
- **`--stage calib` and `--stage adv` OVERWRITE the deployed artifacts** (h5,
  tflite, `training_report_v5.json`, `confusion_matrix_v5.png`, and
  `models/robustness/reports/{evasion_vs_eps,reliability}.png`). `--stage adv`
  exports the LAST epoch. Every screening step in your plan must be wrapped in
  backup + `trap restore EXIT`, and the trap must also
  `git checkout -- models/trained/zerotrust_ai_v5.tflite` (a `cp` of the h5
  backup does not cover it).
- **No bar amendment.** G3 is a security gate. 0.21 outright or no adoption.
- **No benchmark gaming.** Never touch an eval-side generator, never redefine a
  metric post-hoc, never loosen a bar to fit the model.
- **Accuracy floor: 8-class >= 99%, ideally >= 99.5%.**
- Fixed seeds: train 20260711, eval 20260714. Never re-run for variance.
- v5 is GATE-ONLY; the live pipeline stays on v1. Never overwrite v1-v4.
- Project is LOCAL ONLY — no git remote, no push (pre-patent).
- **Promotion requires explicit user sign-off.** Plan up to the decision point.

## MEASUREMENT VALIDITY — a trap that already cost one false lead

acc8 and p-e ARE temperature-invariant. **PGD evasion is NOT.** The metric is
argmax, but PGD *generates* from softmax gradients, and `--stage calib` changes
the graph twice: it folds T=0.25 into the `attack_class` Dense and folds the
open-set OR-term in-graph (`models/train_model_v5.py:316`).

Consequence, measured: candidate `_v5i19_ac_d_a0.30` scored the best off-line raw
PGD of all 31 checkpoints (0.1967) and came out **worst** on the real gate path
(0.2200). The off-line PGD number is not trustworthy even for ranking. **Every
G3 claim in your plan must come from the real gate path**
(`models/robustness/evaluate_robustness.py` after a `calib` step), not a probe.

Also: acc8 on `robustness_*_offline.json` (eval_seed 20260702, per_class 400) is
a different scale from `training_report_v5.json`, which reads 0.9981 for ep6.
Pick one scale per comparison and say which.

Related statistical caveat: p-e is seed-fragile — deployed ep6 measures
0.897 +/- 0.025 over 5 eval seeds (n=2000). Any p-e delta below ~0.025 is noise
and must not be claimed as a gain.

## STARTING HYPOTHESIS (yours to accept, sharpen, or reject with reasons)

Freeze-CNN head-only PGD-adversarial fine-tune **seeded from ep2, not ep6**, 1-2
epochs at low lr, objective = recover <=0.01 of PGD margin while holding the
p-e/acc8/PJDL gains. Rationale: ep2 starts strictly better on three axes and the
required movement is ~1/3 of the margin ep6 already holds.

Known risk you must address head-on: the Pareto sweep predicts this simply walks
ep2 back toward ep6. If your plan's mechanism is the same one that produced the
ep2 -> ep6 trajectory in the first place, it will reproduce that trajectory. Say
what is different.

Alternative levers worth evaluating rather than assuming — decide which survive:
- adversarial fine-tune restricted to a **layer subset** different from those
  already swept (`attack_class` / `dense_1` / `dense` were all tried)
- a **margin-based / logit-margin loss** rather than plain PGD-adversarial CE
- **PGD-margin-aware early stopping** across a denser epoch grid seeded at ep2
  (note: epoch selection was never performed originally — ep6 is deployed only
  because `--stage adv` exports the last epoch)
- explicit **multi-objective checkpoint selection** over all four axes, evaluated
  on the real gate path

## DELIVERABLE

A step-by-step plan containing:

1. **Mechanism** — why this escapes the p-e/PJDL/PGD coupling. Be specific.
2. **Exact commands**, with the backup/restore wrapper shown for every step that
   touches the deployed artifacts.
3. **Per-step measurement**: which script, which metric, which scale, real gate
   path vs probe, and the pass/fail number.
4. **A kill criterion** stated up front: what result means "stop, ep2 cannot be
   closed", so this does not become an open-ended search. Include the maximum
   number of training runs.
5. **Adoption checklist** ending at the user sign-off gate — all 10 gates plus
   `verify_g10_pjdl_closure.py`, with the required value for each.
6. **A negative-result write-up plan**, since the sweep says failure is the more
   likely outcome and this work targets a patent and a paper. A well-evidenced
   negative result is a valid deliverable here; a fabricated positive is not.

Read `vlsi/ENG_NOTES.md` (2026-07-20 section), `current_state.md` (V5 FUTURE
WORK item 0), and `V5_PE_CONTRAST_STRICT_PLAN.md` before writing the plan.

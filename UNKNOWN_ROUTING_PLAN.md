# UNKNOWN-HEAD ROUTING RATE — plan for FUTURE_WORK §3.2 item 3

> Opens the last ⬜ code-and-evaluation item in `FUTURE_WORK.md`. Everything else still
> open is either blocked on a measurement the user owns (§4 volume, §4.8 live traffic),
> needs procurement or hardware (§2.6–§2.8), is a retrain lead (§3.1 remainder), or is
> §2.5, which the user has scoped as LAST and only on explicit go.
>
> Posture: **industry**. Patent and paper closed at Workstream C. This is evidence work.
>
> **Status: PLANNED. Approved by the user 2026-08-02 ("proceed"). Not yet executed.**

---

## 0. The number, and what is actually wrong with it

`FUTURE_WORK.md` §3.2 item 3 and `RED_TEAM_EVALUATION_V6.md` §3 line [5] both publish:

> Out-of-Distribution UNKNOWN Routing Efficiency : **46.67%** (on novel voltage glitches)

Read from source, that figure is `unseen_attacks.gen_voltage_glitch_novel`, scored by
`evaluate_ood_v6._evaluate_novel_attack_battery`, at **`per_attack=300`**, as the plain
**argmax** rate `mean(class_id == 8)`. It carries the same two defects that both prior
§3.2 items turned out to carry, and each of those overturned its published number:

| defect | precedent |
|---|---|
| **n = 300** — under-powered per ledger trap P3 (B ≥ 4096 + Clopper–Pearson) | §3.2-2: the published 7.33% confident-miss was 22/300 and fell **outside** the B=4096 CI |
| **argmax**, but the deployed rule is argmax **and** `conf ≥ 0.5` (`inference_engine.py:191`), then 10:3 window consensus | §3.2-2: 0.8506 / **0.6562** / **0.9959** across those three rungs |
| the anecdote is **one vector**, quoted as a system-level score | §3.2-1: "blind ≤ 0.18" was v5's floor restated as v6's, wrong by ~4× in v6's favour |

**This is the last un-audited headline number in the project.**

## 0.1 What routing rate is, and what it is not — the framing that governs everything below

Routing rate is **not a detection rate.** Open-set recall on `voltage_glitch_novel` is
already **99.33%**, campaign detection 100%. A trace absorbed into `FAULT` instead of
`UNKNOWN` is still detected, still alerts, still actions.

Routing decides two other things:

1. **Telemetry.** `RED_TEAM_EVALUATION_V6.md` §5 Guardrail 3 says UNKNOWN-routed traces
   must be flagged for analyst review. A vector that routes at 0% is detected but is
   *reported as a known class*, so the operator is told the wrong thing about what hit them.
2. **The strength of the open-set claim.** The project's claim is open-set detection.
   Detection that happens by semantic absorption into an adjacent known class
   (chirps → `EM`, glitches → `FAULT`) is **incidental**; detection via the UNKNOWN route
   is the claim working as designed.

So the deliverable is a defensible **characterisation of where the aux gate is
operative**, not a bigger percentage. Two data points already contradict any simple
story and must be explained rather than averaged away:

- AM-CPA routes at **~100% at every depth** 0.20 → 0.05 (`AMCPA_LOW_DEPTH_FRONTIER_RESULT.md`).
- markov routes **non-monotonically**: 0.0112 at severity 1.0 but **0.5088** at 0.30
  (`MARKOV_CONFIDENT_MISS_RESULT.md`) — evidence the gate covers a **mid-faint band**.

**Standing rule for this study: never report a routing gain as a detection gain.**

---

## 1. Standing invariants — violate none

Carried from `FUTURE_WORK.md` §6 and `RESUME_PROMPT.md`, unchanged.

| # | Invariant |
|---|---|
| I1 | **LOCAL ONLY.** Never `git push`. |
| I2 | **Never self-promote.** This item closes at "done, not promoted". |
| I3 | **md5-guard the five frozen artefacts before AND after every step** — v1 `9a2f8f4b…`, v5 `ed267812…`/`faf9e423…`, v6 `9379447d…`/`764bee4e…`. "exit 0" is not evidence. |
| I4 | **No training.** No weights are written, no `.h5`/`.tflite` is opened for write. |
| I5 | **No benchmark gaming.** No eval-generator edit, no metric redefinition, no loosened bar, no deleted/skipped/xfailed test. New severity knobs go in an **additive** module with a bit-identity anchor gate, exactly as `markov_family.py` did. |
| I6 | **Label SYNTHETIC vs REAL** everywhere. Every cohort here is SYNTHETIC; the six real Nexys A7-50T captures contain none of these vectors. |
| I7 | **Never fp16 v6**; never touch `ZT_TRIAGE_BAND`/`setx`; run with the band unset and pass it in-process. |
| I8 | **The aux-head lead of §3.1 is CLOSED** (`AUX_TAIL_OBJECTIVE_RESULT.md`). If the answer here is "retrain the aux head", that is the KILL, not a next step. |

---

## 2. Tasks

Every task is READ-ONLY evaluation. Each has one gate; a failed gate stops the chain (§4).

| # | task | gate |
|---|---|---|
| **U0** | **Additive severity family.** New `models/robustness/glitch_family.py`: reproduces `unseen_attacks.gen_voltage_glitch_novel` with a `scale` knob on the glitch amplitude. `eval_v6_novel_attacks.py` and `unseen_attacks.py` are **NOT modified** (I5). | `verify_anchor()`: `gen_glitch(B,n,rng,scale=1.0)` is **bit-identical** (`np.array_equal`) to the published generator for the published seed. Study refuses to run if it fails. |
| **U1** | **Reproduce 46.67% exactly.** Published generator, published seed (`EVAL_SEED+100+3` = **`20260702+103`** — corrected during execution; the 46.67% comes from `robustness_v6_ood.json`, whose seed is `evaluate_ood.EVAL_SEED = 20260702`, not the novel battery's 20260726), n=300, argmax. | Measured `unknown_head_rate == 0.4667` **to the digit**. If it does not reproduce, no new number is reported off this harness (§4.2). |
| **U2** | **Re-measure all TEN novel vectors at B=4096** with Clopper–Pearson, plus a benign control at B=8192 at the same rungs. Vectors = the 4 canonical (`unseen_attacks`), the 2 extended (`evaluate_ood_v6`), the 4 new battery (`eval_v6_novel_attacks`). | Every published per-vector routing rate either falls **inside** its B=4096 CI, or the discrepancy is reported as a finding with both numbers, never silently replaced. |
| **U3** | **Rungs.** For each vector report routing at: argmax · argmax∧`conf≥0.5` (deployed) · under 10:3 consensus · routing **among detected traces only** (the conditional the guardrail actually cares about). Benign UNKNOWN-fire rate reported at every rung alongside. | The four rungs are reported as a set for every vector. No single-rung number is quoted without its benign control at the same rung (the §3.2-2 rule). |
| **U4** | **Aux-gate attribution.** Reuse `markov_confident_miss.aux_gate_probe` (read-only functional view over existing weights) to place every vector's pre-activation `z = 50·(logit−τ)` against benign `z` percentiles, `q99.8` and max. | A per-vector `z` distribution exists and each vector is classified NEAR-τ vs DEEP-inside-benign against the benign control, with the rule stated **before** the numbers are seen (§3). |
| **U5** | **The one no-training lever: the τ sweep.** τ is a calibrated threshold, not a weight. Sweep it **in-process only** and trace the frontier of *routing rate* against *benign UNKNOWN-fire rate*, anchored at the deployed τ. Carries the §3.1 correction that the deployed gate's real benign FP budget is **0.036**, not the 0.02 `TAU_Q=0.980` reads as. | The frontier is reported with the deployed point marked. **Nothing is promoted, no τ is written, no artefact changes** (I3 md5 re-check after). |
| **U6** | **Severity sweep on the glitch family** (U0's knob), testing the mid-faint-band hypothesis that markov and AM-CPA jointly suggest. | Routing-vs-severity curve reported; monotone or not, stated as measured. |
| **U7** | **Close-out.** `UNKNOWN_ROUTING_RESULT.md` + handoff; terse updates to `current_state.md`, `FUTURE_WORK.md` (STATUS AT A GLANCE + §3.2 item 3 + deployment ledger untouched), `vlsi/ENG_NOTES.md`, `RESUME_PROMPT.md`. | pytest ≥ 609 passed / 0 failed; `verify_v5_gates` 10/10; `verify_g10_pjdl_closure` 12/12; `verify_workstream_d` 4/4; five md5s identical; `git status` clean but for intended files. |

Evidence lands in `models/robustness/reports/unknown_routing_frontier.json`.

---

## 3. Pre-registered decision table — written BEFORE the numbers exist

| finding | verdict |
|---|---|
| 46.67% does not reproduce at n=300 | **STOP.** Harness is not measuring what the report measured; report that and nothing else. |
| Routing at B=4096 differs materially from published, at any rung | **Documentation finding.** Correct every file that carries it, exactly as §3.2-1 and §3.2-2 did. Do not open a retrain. |
| U4 says the un-routed vectors sit **DEEP** inside the benign `z` distribution | **CLOSE — head/feature-class limit.** The gate cannot be moved by a threshold, and moving it by retraining is §3.1, which is closed (I8). Do **not** re-open option C. |
| U4 says they sit **NEAR** τ **and** U5 shows routing rises materially at benign FP ≤ 0.036 | **Report a candidate operating point.** Not promoted (I2). Must additionally be checked not to disturb any gate before it is even called a candidate. |
| Routing rises only at benign FP > 0.036 | **Report the frontier and stop.** Do not widen the budget to make the lever look viable — that is I5, and it is the same stop V5/V6 took. |
| Any path requires new weights | **KILL** per I8. Record and stop. |

**Nothing in this table has "raise the number" as an outcome.** A measured, written-up
negative is a real result here; §5 of `FUTURE_WORK.md` exists because of them.

---

## 4. Stuck protocol

1. **A published number will not reproduce** → stop and report it. No new number is quoted
   off a harness that cannot hit a known one (this is exactly gate M2a from §3.2-2).
2. **A gate fails** → do not proceed to the next task. Restore, re-measure, report with the
   actual output, do not summarise it away.
3. **Runtime overruns** → cut B on the *sweep* cohorts first, never on the anchors, and say
   in the report which cohorts were cut. Ten vectors at B=4096 is the same order as the
   §3.2-2 run (88 s) and the §3.2-1 run (190 s); budget ~10 min, alarm at 30.
4. **The τ sweep starts to look like tuning** → it is not a tuning exercise. τ is not
   changed, only *measured against*. If the writeup starts recommending a τ, it needs the
   full gate battery, and that is a separate item requiring the user's go.
5. **Never promote**, even if everything is green.

---

## 5. Traps

| trap | rule |
|---|---|
| **Reading routing rate as detection.** | It is not. Recall on this vector is 99.33% already. Routing is telemetry + claim strength (§0.1). |
| **Averaging the ten vectors into one "routing efficiency".** | The published `mean_unknown_head_rate` hides that the distribution is bimodal (~100% on AM-CPA, 0% on four vectors). Report per vector. |
| **Assuming routing is monotone in severity.** | markov is measured non-monotone (0.0112 at s=1.0 vs 0.5088 at s=0.30). The gate appears to cover a mid-faint band. |
| **Editing an eval generator to add the knob.** | I5. Additive module + bit-identity anchor, per `markov_family.py`. |
| **Measuring a tail rate on 300 traces.** | Ledger P3: B ≥ 4096 + Clopper–Pearson. This is the entire reason the item exists. |
| **Quoting a detection rate without its benign FP at the same rung.** | The §3.2-2 rule. Every rung gets its control. |
| **Reading the aux gate's `a` instead of `z`.** | `a = sigmoid(50·(logit−τ))` saturates to {0,1}; its percentiles carry no information. Read the pre-activation `z`. |
| **fp16 on v6.** | Never. fp16 rounding is amplified ~50× and flips UNKNOWN routing on 3795/3800 traces. |
| **`predict()` on raw 88-dim features.** | The model is `(None,100,88)`. Route through `Predictor` / `InferenceEngine`. |
| **`InferenceEngine` silently falls back TFLite → Keras.** | Assert on `engine._backend`, never on the path requested. |
| **`deployment_readiness` overwrites three TRACKED plots of the deployed model.** | Not used here; if it is run, `git checkout --` them or pass `--plot-prefix`. |

---

## 6. Rollback

Nothing to roll back: no flag, no weight, no threshold, no promoted change. New files are
additive (`glitch_family.py`, the study script, one JSON report, the result doc). If the
study is abandoned mid-way, `git checkout --` the doc edits and delete the report — the
five frozen artefacts are never opened for write.

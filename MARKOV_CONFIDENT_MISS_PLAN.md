# `stochastic_markov_glitch` confident misses — PLAN (FUTURE_WORK §3.2 item 2)

> **Status: PROPOSED, awaiting user approval. No code written yet.**
> Opened 2026-08-01 per `RESUME_PROMPT.md` ("this session works the FIXABLE backlog", §3.2-2
> first). Companion result file will be `MARKOV_CONFIDENT_MISS_RESULT.md`.
>
> **This plan covers phase 2A only — MEASUREMENT. It trains nothing and promotes nothing.**
> Phase 2B (a retrain) is explicitly *not* authorized by this plan and must not be started;
> whether it is worth doing is the output of 2A, and it would then merge with §3.1 rather
> than run separately.

---

## 0. The claim under test, and why it is not yet known

`FUTURE_WORK.md` §3.2 records the project's worst number:

| published | value | source |
|---|---|---|
| open-set recall, `stochastic_markov_glitch` | **0.8567** | `RED_TEAM_EVALUATION_V6.md` §6.3, n=**300** |
| missed | 14.33% | same |
| missed **confidently** (≥0.5 on `NO_ATTACK`) | **7.33%** | same |

Three facts already in the repo say this number does not describe the deployed system:

1. **It is an argmax rate, and the deployed rule is not argmax.**
   `core/ai_defense/inference_engine.py:191` is
   `is_attack = name != "NO_ATTACK" and confidence >= self.confidence_threshold` (0.5).
   `vlsi/reports/triage_queue_rate_probe.json` measures the same cohort at B=2048:
   `attack_pred_rate` **0.8584** (reproduces 0.8567), `subthreshold_attack_rate` **0.2031**,
   `block_rate` **0.65527**. **The deployed single-trace detection rate is ≈0.655** — the
   published figure *overstates* the fielded system by ~20 points.
2. **`ZT_WINDOW_ALERT=10:3` was not implemented anywhere when 0.8567 was measured.**
   `RED_TEAM_EVALUATION_V6.md` §6.4: `enable_sliding_window()` was called from three places,
   all offline. It was promoted 2026-07-26. The deployed system has voted 3-of-10 since.
3. **The 7.33% is under-powered.** 22/300. At B=2048 the same quantity reads **4.54%**.
   Ledger `V6_AUX_GATE_LEDGER.md` P3: tail rates need B ≥ 4096 with Clopper–Pearson.

So the honest position is: **nobody knows the deployed-path markov number.** One of the three
mechanisms above makes it worse and two make it better, and they have never been composed and
measured together. This is the same defect that `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` found and
corrected for AM-CPA — except there the error was in the system's favour, and here at least
one component of it is not.

**Robustness axis this phase spends: none.** No weights are touched, no bar is amended, no
generator is modified, nothing is promoted.

---

## 1. The four questions

| Q | question | why it decides something |
|---|---|---|
| **Q1** | What is the deployed-path detection rate, decomposed into mutually exclusive buckets? | Turns one headline number into an attributable one. Determines *which* mechanism owns the loss. |
| **Q2** | How does it move across the four decision rungs — argmax → confidence threshold → 10:3 consensus → triage band? | The deployed rung is R3 today and R4 if `ZT_TRIAGE_BAND` is ever armed. Everything published is R1. |
| **Q3** | What does the severity frontier look like? | 0.8567 is a single point on an unmeasured curve, exactly as d0.18 was for AM-CPA. An `s50` is a defensible limit statement; a point is an anecdote. |
| **Q4** | For the traces still missed *confidently* at the deployed rung — is the aux gate near its threshold or nowhere near it? | Decides whether phase 2B is an aux-head-class problem (→ merges with §3.1's tail-weighted distillation, which has a proven-reachable target) or a frozen-base problem (→ v7 scale, park it). |

---

## 2. Tasks, each with its own gate

### M0 — baseline guard *(gate: all three must hold before any measurement)*

- `git status` clean; record HEAD.
- md5 of the five frozen artefacts: v1 `9a2f8f4b8f077e65ad695253a8fc908a` ·
  v5 `ed267812f9e67ba38bb8923175a4759e` · v5 tflite `faf9e42389e55fb69abab881d2ef242a` ·
  v6 `9379447d2f3aad9d366f64db994389df` · v6 tflite `764bee4e271d76384965df242c65b5b2`.
- `python -m pytest -q` = 609 passed / 0 failed.

**Already done at plan time:** tree clean, HEAD `bfc57a6`, 609 passed. Re-run md5 at M0 and
again at M6. "exit 0" is not evidence (invariant 3).

### M1 — a parameterised markov family, bit-identical at the published point

New file `models/robustness/markov_family.py`. It exposes `gen_markov(B, n, rng, scale=1.0,
p_switch=0.7, step_div=32)` reproducing `gen_stochastic_markov_glitch`'s construction with the
level vector `[-0.6,-0.2,0.3,0.8]` multiplied by `scale`.

**`models/robustness/eval_v6_novel_attacks.py` is NOT modified.** Invariant 9 / ledger I2
forbid touching an eval-side generator; a new, additive family with a bit-identity anchor is
the same pattern `models/robustness/amcpa_family.py` already set.

> **GATE M1 (hard, blocking).** With `scale=1.0, p_switch=0.7, step_div=32` and the published
> seed, `np.array_equal(gen_markov(...), gen_stochastic_markov_glitch(...))` must be **True**.
> Bit-identity, not "close". This is the anti-benchmark-gaming guard: it proves the severity
> axis is an *extension* of the published cohort, not a redefinition of it.
> **If it fails, STOP** — see §4 stuck protocol.

### M2 — the decomposition at the published operating point *(B=4096)*

Every trace lands in exactly one of five buckets, each with a Clopper–Pearson 95% interval:

| # | bucket | condition | meaning today |
|---|---|---|---|
| 1 | detected → UNKNOWN | `argmax == 8 and p1 ≥ 0.5` | open-set route fires |
| 2 | detected → known class | `argmax ∈ 1..7 and p1 ≥ 0.5` | blocked |
| 3 | **sub-threshold attack** | `argmax ≠ 0 and p1 < 0.5` | **silently discarded** by `:191` |
| 4 | missed, unconfident | `argmax == 0 and p1 < 0.5` | miss, but a band could catch it |
| 5 | **missed, confident** | `argmax == 0 and p1 ≥ 0.5` | **the 7.33% — the real defect** |

Buckets must sum to 1.0 exactly (assert).

> **GATE M2 (path validation — reproduce before believing).** Buckets 1+2+3 must land inside
> the Clopper–Pearson interval of the published `attack_pred_rate` 0.8584 (B=2048), and
> bucket 3 inside that of 0.2031. If either misses, the harness is wrong and **no new number
> is reported.** Modelled on the AM-CPA study's F-3 gate.
>
> Bucket 5 is expected near **0.0454**, *not* 0.0733. The published 22/300 has CP interval
> [0.046, 0.109]; 0.0454 sits just outside it. Settling this at B=4096 is a deliverable in
> its own right, and if it lands at 0.045 the correct write-up is *"the published 7.33% was
> an under-powered draw"* — a correction, never a claimed improvement.

### M3 — the four decision rungs, each quoted with its own benign FP

Same cohort, four nested rules. Benign control `gen_normal` at **B=8192** at every rung.

| rung | rule | status |
|---|---|---|
| R1 | `argmax ≠ NO_ATTACK` | the published convention |
| R2 | R1 **and** `p1 ≥ 0.5` | `inference_engine.py:191` — **deployed single-trace** |
| R3 | R2 under **10:3** window consensus | **deployed since 2026-07-26** |
| R4 | R3 **+** `ZT_TRIAGE_BAND=0.0:0.20`, reporting `allow / quarantine / block` | built, **unset**, not promoted |

Rules:
- R4 **calls the deployed `core.ai_defense.triage_band.decide()`**, never a reimplementation —
  the precedent `models/robustness/triage_band_verify.py` set. The flag is set **in-process
  only** (`os.environ` inside the script). **No `setx`.** Nothing is promoted by this plan.
- Window consensus uses the permutation-averaged estimator from
  `models/robustness/amcpa_low_depth_frontier.py::window_consensus` (64 permutations) so the
  rate is not an artefact of one trace ordering.
- **A detection rate is never reported without the benign FP at the same rung.**

> **GATE M3.** R4's quarantine rate must be consistent with `vlsi/reports/triage_band_verify.json`
> for the same band, within CI. R2 must reproduce `block_rate` 0.65527 within CI.

> **Honesty clause, carried from `TRIAGE_DASHBOARD_HANDOFF.md` §6.3:** the consensus estimator
> assumes i.i.d. traces. Real campaign traffic is temporally **clustered**, and the measured
> sliding-vs-tumbling ordering *inverts* under clustering. R3/R4 are therefore **upper**
> estimates for a clustered attacker and must be labelled as such in the result file.

### M4 — the severity frontier *(the thing that makes this a limit rather than an anecdote)*

Sweep `scale ∈ (1.50, 1.25, 1.00, 0.80, 0.60, 0.50, 0.40, 0.30, 0.20, 0.10)` at B=2048,
anchored at `scale=1.00` = the published cohort. Report R1–R4 and bucket 5 at each, and
interpolate `s50` / `s90` crossings per rung with `interp_crossing` (report `None` honestly
rather than extrapolating off-grid).

Deliverable sentence, in the form the AM-CPA result used:

> v6 detects `stochastic_markov_glitch` at *X* per trace under the deployed confidence rule
> and *Y* under the deployed 10:3 consensus, falling to 50% at level scale *s50*. Benign FP
> *a* per trace / *b* per window. (SYNTHETIC.)

### M5 — mechanism attribution for the residual confident misses *(Q4)*

For bucket 5 at `scale=1.0`, **read-only, no fitting**:

- Score them with the deployed **aux logit** and compare against the benign q0.998 gate
  threshold `tau`. Near-threshold ⇒ head-class problem, and §3.1's tail-weighted distillation
  from the tree score has a concrete target. Deep inside the benign distribution ⇒ the frozen
  v5 base does not represent the morphology, which is a v7 program, not an aux tweak.
- Per-dim AUC of the 88 features, bucket-5 vs benign, to say which descriptors (if any) carry
  the signal. `comb_ac` (dim 87) is the known conditional axis from
  `V6_ACCURACY_PARITY_RESULT.md` §3.1.

> **No fitting on markov.** A ceiling probe in the style of `ceiling_probe3.py` is *not* run
> here: markov is an eval-only family with no training-side counterpart, so fitting anything
> on it is eval peeking. M5 is descriptive.
>
> **GATE M5 (epistemic, from the ledger's own trap list — "believing my own root-cause
> story").** The conclusion is stated as a **hypothesis with its evidence**. No root cause is
> declared without a constructive counterexample. The word "collision" is not used.

### M6 — write-up and close-out

- `MARKOV_CONFIDENT_MISS_RESULT.md` — curve, CIs, rung table, the corrections, the honesty
  labelling, and an explicit **phase-2B recommendation** (see §3).
- Terse updates: `current_state.md`, `FUTURE_WORK.md` (STATUS AT A GLANCE + §3.2 row),
  `vlsi/ENG_NOTES.md`, `vlsi/BUGS_FIXED.md` if anything turns out to be a bug, and
  `RESUME_PROMPT.md`.
- Correct, with `RED_TEAM_EVALUATION_V6.md` §6.3 **bannered not rewritten** (the 2026-08-01
  doc-audit rule: fix present-tense claims, banner historical records).
- Re-run M0's md5 guard + `pytest -q` (must still be 609/0 — the new script adds no tests
  unless one is warranted, in which case the number rises and is stated).
- **Nothing promoted.** Per §6.2 the terminal state is "done, not promoted".

---

## 3. Decision criteria for phase 2B — written down *before* the numbers exist

| outcome at the deployed rung (R3) | conclusion | next |
|---|---|---|
| detection ≥ 0.98 **and** bucket-5 ≤ 0.02, at benign FP no worse than published | §3.2-2 closes as a **documentation + threshold finding**. The defect was in how the number was measured, not in the detector. | Do **not** open 2B. Move to §3.1. |
| detection ≥ 0.98 only once R4's band is armed | the fix is **already built and unset** — it is an `ZT_TRIAGE_BAND` admissibility question, which is §4.8's blocked cadence input | Do not open 2B. Feed the result into §4.8. |
| detection < 0.95 **or** bucket-5 > 0.02 at R3, **and** M5 puts the misses near `tau` | aux-head-class limit → **2B is justified and merges with §3.1** as one retrain | Open a joint plan; axis spent = benign specificity + aux PJDL fire rate. |
| detection < 0.95 **and** M5 puts the misses deep inside benign | frozen-base limit | Park as v7 scope; report as a §5 negative. |

**No bar is amended by any branch of this table** (invariant 9). A negative result, measured
and written up, is a real outcome.

---

## 4. Traps, each of which has cost this project time before

| trap | rule |
|---|---|
| Sequence-input model | Never `model.predict(F)` on 88-dim features — `ValueError: expected (None,100,88)`. Route through `Predictor(m).distribution(F)`. |
| Under-powered tail rates (ledger P3) | B ≥ 4096 for bucket rates, Clopper–Pearson always, never a bare point estimate. |
| `a.ptp(-1)` | numpy 2.0 removed it. `np.ptp(x, axis=-1)`. |
| Modifying an eval generator | Forbidden (invariant 9 / I2). New family + bit-identity gate M1. |
| PowerShell `2>$null` | Swallows tracebacks. stderr to a **file**. |
| PowerShell 5.1 | No `&&`/`||`, no here-string tricks. Write a real `.py` and run it by path; piping injects a UTF-8 BOM that breaks `json.load` between processes. |
| `setx` for R4 | **Never.** In-process `os.environ` only. `ZT_TRIAGE_BAND` stays unset on this host. |
| `train_model_v5.py --stage calib\|adv` | Not used here at all. This plan trains nothing. |
| Quoting detection without FP | Every rate is reported with its benign control at the same rung. |
| i.i.d. consensus assumption | R3/R4 are upper estimates under clustering. Label it. |
| Long runs | Background them; keep stderr. Expected total runtime ~5 min (AM-CPA's comparable sweep was 190 s), but the markov generator is a Python loop, so time M2 first. |

---

## 5. Stuck protocol

1. **Gate M1 fails (not bit-identical).** Do not "fix" it by relaxing the comparison. Report
   it, drop the severity axis, and run M2/M3 against `gen_stochastic_markov_glitch` directly;
   M4 is then reported as *not measurable without a generator change I am not authorized to
   make*. That is an acceptable outcome.
2. **Gate M2 or M3 fails.** Stop. Report the discrepancy with the actual output. Publish no
   new numbers off a harness that cannot reproduce a published one.
3. **Runtime > 20 min.** Cut M4's grid to five scales `(1.5, 1.0, 0.6, 0.3, 0.1)` and say so.
4. **Anything wants a bar moved, a generator tweaked, or a test skipped.** Stop and ask. That
   is benchmark gaming and it is not mine to authorize.
5. **Two failed attempts at the same sub-task.** Stop, write up where I got to, and hand back.
   Half an item finished and honestly reported beats a spilled session.

---

## 6. What this explicitly does not do

- Does not train, fine-tune, or graft anything.
- Does not promote, `setx`, or arm any flag.
- Does not close the AM-CPA low-depth floor (§3.1) or the UNKNOWN routing rate (§3.2-3).
- Does not touch `feature_version` (fv2 / 88-dim contract stands; §2.5 is last and needs an
  explicit go).
- Does not produce a single REAL-silicon number. **All cohorts are SYNTHETIC** and every
  reported figure will say so — the six real Nexys A7 captures contain no markov glitch.

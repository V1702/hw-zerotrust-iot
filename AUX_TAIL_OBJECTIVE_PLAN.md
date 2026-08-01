# FUTURE_WORK §3.1 — the tail-focused aux objective

> **Plan of record.** Opened 2026-08-01 on top of `2a48fb9`. This is option **C** from
> `V6_AUX_GATE_LEDGER.md` §5.1 — "one more retrain, the tail-focused objective" — the single
> untried lever left on the §3.1 board, designed there in §5.2 and never executed.
>
> **Read first, in order:** `V6_AUX_GATE_LEDGER.md` (the operational memory — §2.6 lists what
> must NOT be re-tested, §4 the traps, §5.2 the design this plan implements),
> `V6_ACCURACY_PARITY_RESULT.md` §3.0 + §6, `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6.
>
> **LOCAL ONLY. Nothing is promoted by this plan.** Every candidate is written to a `_`-prefixed
> path; `zerotrust_ai_v6.h5` is never overwritten. Terminal state is "measured, not promoted."

---

## 0. The one-paragraph statement of the problem

v6's aux gate is a 32-unit single-hidden-layer MLP on the frozen 88-dim feature, thresholded at a
single scalar `tau` and OR-ed into a 9th UNKNOWN class. Workstream A proved two things that must be
kept apart: (1) ✅ **a rule clearing all three bars provably exists on those same 88 dims** — an HGB
tree ensemble, `tau` on a held-out benign pool, independently re-run (`ledger §2.4`); and (2) ❌ **no
graftable dense head yet built realizes it** — not with quadratic expansion, a second hidden layer,
tail weighting, added capacity, or hard-negative mining. The gap between *demonstrated-achievable*
and *realized-in-a-graftable-head* is **OPEN**, and it is worth roughly **0.09–0.11 absolute
depth-0.10 recall**. This plan closes that gap or proves it cannot be closed by the loss.

**The mechanism hypothesis, stated as a hypothesis:** *the loss, not the architecture, is the
binding constraint.* Band-mixed BCE optimizes average separation; the bars are a threshold at the
top ~0.2% of the benign score distribution, and nothing in BCE cares about the ordering there.
`EarlyStopping` compounds it by monitoring **global** val AUC, which is structurally blind to the
low-depth tail. If the hypothesis is right, distilling a proven-good tree score with weights
concentrated at the operating threshold should transfer the tree ROC into a Dense stack.

## 1. What this spends, and what it is worth

| | |
|---|---|
| **Axis spent** | benign specificity (VRIPPLE / `ben_supply` / benign-family aux fire) and aux PJDL sensitivity. §2.4's HGB point drops aux PJDL fire to ~0.001 vs v6's ~0.90. **This is the single most likely failure and is gate T5.** |
| **Axis NOT spent** | the feature contract (stays fv2 / 88-dim), the frozen v5 CNN, `StopGradient`, the TFLite path, any bar, any eval generator. |
| **Cost** | ≤ 4 aux retrains (each ~minutes; the pools dominate), one HGB fit, one screening sweep, and **at most two** full `deployment_readiness` runs — only for a candidate that already cleared the cheap screen. |
| **What it proves if it works** | v6 gains ~0.10 depth-0.10 recall *and* benign parity at once — the first time in this project any accuracy gain was not paid for out of a robustness axis. |
| **What it proves if it fails** | the head class is genuinely the limit. That is the ledger's pre-registered permanent kill, and it converts an OPEN gap into a published, closed negative result with the tree ROC as the documented bound. |

Both outcomes are worth the run. **This item cannot fail into "inconclusive"** — see §5.

## 2. Bars — UNCHANGED, quoted from code not prose

From `models/robustness/eval_amcpa_gate.py:99-107` and the ledger §1. **Nothing in this plan
changes any bar.** Amendments require explicit user acceptance and must be labelled as such
(invariant 9).

`AM-1` d0.18 ≥ 0.90 · `AM-2` d0.10 ≥ 0.50 · **`AM-3` d0.05 ≥ 0.20 (stretch, required for
promotion)** · `AM-4a` d0.22 ≥ 0.70 · `AM-4b` d0.14 ≥ 0.40 · **`AM-5` d0.00 ≤ 0.02 (benign floor,
tightest)** · `AM-6@{0.50,0.80,1.20}` no regression vs v5 · **user kill floor d0.10 ≥ 0.90** ·
`acc8` ≥ 0.9978 · `NO_ATTACK` ≥ 0.9975.

**Promotion criteria** (ledger §5.2, unchanged, on the real build path — never a probe):
readiness benign UNKNOWN = 0 **and** d0.10 ≥ 0.90 **and** AM-3 ≥ 0.20 **and** AM-5 ≤ 0.02 **and**
VRIPPLE / benign-family aux fire ≤ 0.01. Clearing them makes a candidate *eligible*; it still needs
the full gauntlet, real-silicon and **user sign-off**, none of which this plan performs.

**Two reporting additions, per `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6 — recommendations, not bars.**
Every candidate is additionally reported at **d0.05–0.08** (the steep region, where a stronger head
actually shows up; v6 runs 0.38–0.84 there) and at the **deployed `ZT_WINDOW_ALERT=10:3` window
rate with its window benign FP**. The window rate is what the fielded system decides on. It is
reported *alongside* the trace rate, never instead of it, and always with its FP.

## 3. Tasks

### T0 — baseline guard (no code)
Five frozen md5s, `git status`, full suite. Record the numbers. Re-run identically at T7.
`9a2f8f4b…` v1 · `ed267812…` v5 · `faf9e423…` v5 tflite · `9379447d…` v6 · `764bee4e…` v6 tflite.
Suite baseline **609 passed / 0 failed**. `ZT_TRIAGE_BAND` and `ZT_RAW_FRONTEND` must be unset;
assert this in code, do not trust the shell.

### T1 — the `--square` ablation (cheapest, removes a confound)
Ledger §5.2: `--square` may be *hurting* — heavy-tailed squared features degrade the **shared**
z-scoring, and the F1 retrain that failed had it on. One retrain with `--square` off at matched FP
budget, against the recorded F1 row. Either it removes a confound or it recovers free headroom.
Both are results. Uses `--aux-ckpt` so the tau sweep afterwards is free.

### T2 — tail-aware early stopping (`--es-tail`)
Replace the `val_auc` monitor with a custom per-epoch metric computed on **validation only**:
the flag rate on held-out low-band positives at the threshold set by held-out-benign q0.998.
This is the quantity the bars measure. Training-side data only; no eval generator is imported by
the build path (`train_model_v5.py` asserts this, and the same discipline applies here).

### T3 — tail-weighted distillation from HGB (`--distill`)
The main event, and the most direct route because **the target is a score function already proven
to clear every bar**. Fit `HistGradientBoostingClassifier(max_iter=400)` on the *same* training-side
pool the aux head sees, then regress the Keras aux head onto `hgb.decision_function` under a
weighted MSE, with weights concentrated near the operating threshold (proximity in tree-score space
to the held-out-benign q0.998 point). Distillation runs **inside `build_v6_raw88.py`**, so the
winner is a real grafted `.h5` on the real build path — not an `MLPRegressor` probe like
`ceiling_probe3.py`. Sweep head shape over {(32,), (64,32)} — (64,32) is the shape §2.4 showed is
both sufficient *and* graftable.

### T4 — the cheap screen (this is what keeps the cost down)
Do **not** run `deployment_readiness` per candidate. Screen every candidate on the aux score
function alone, through the eval-side `amcpa_family.gen_amcpa`, on a **pre-registered** grid fixed
before any candidate is trained:

- depths `0.00, 0.05, 0.06, 0.07, 0.08, 0.10, 0.14, 0.18, 0.22, 0.50` — B=2048/depth
- benign control **B=8192** with a Clopper–Pearson 95% interval (**ledger trap P3**: a tail rate
  from 400 traces is noise; B ≥ 4096 always)
- specificity cohorts: VRIPPLE sev {0.5,1.0,1.5,2.0}, `ben_supply`, clean known attacks, general
  benign, **and PJDL** (T5's watch item)
- window rates via the deployed `sliding_rate` semantics from `triage_band_verify.py`

Screening is measurement only. The bars are scored on the **grafted model** at T6, never here.

### T5 — the PJDL watch (a named, pre-registered failure mode)
At the HGB operating point aux PJDL fire falls to ~0.001 (v6: ~0.90). PJDL is closed by the frozen
v5 CNN and the graft is an OR, so `G10`/`G12` *should* survive — **measure it, never assume it**
(ledger §4, last row: "believing my own root-cause story"). Any candidate that reaches T6 gets
`pjdl_eval` run against it. A candidate that clears the AM bars but breaks PJDL is a **failure**,
reported as one, not an operating point to negotiate.

### T6 — the real build path, for at most two candidates
Only for a candidate that clears the T4 screen against all of the promotion criteria. Graft via
`V2Trainer.graft_aux` (unchanged), save to `models/trained/_v6_tail_<tag>.h5`, then
`deployment_readiness --model <cand> --out …_<tag>.json` and `eval_amcpa_gate.run_gate(<cand>)`.
Both take explicit `--model`/`--out`, so neither touches a deployed artefact. **Never run
`train_model_v5.py --stage calib|adv`** — it clobbers six deployed files.

### T7 — close-out
md5 re-guard, `git status`, full suite (must still be 609/0), result doc, `FUTURE_WORK.md` /
`RESUME_PROMPT.md` / `current_state.md` / `ENG_NOTES.md` updates, memory.

## 4. Pre-registered decision table — written before any candidate is trained

Read against the **T6 grafted model**, not the T4 screen.

| # | Condition | Verdict | Action |
|---|---|---|---|
| **1** | readiness benign UNKNOWN = 0 **and** d0.10 ≥ 0.90 **and** AM-3 ≥ 0.20 **and** AM-5 ≤ 0.02 **and** VRIPPLE/benign ≤ 0.01 **and** PJDL intact | **The gap CLOSES.** | Report as an eligible candidate. **Do not promote** — hand to the user with the gauntlet + real-silicon still owed. |
| **2** | AM bars clear but benign fires > 0, or PJDL breaks | **Partial — same frontier, moved.** | Report the new frontier point honestly as a frontier point, not as a win. No promotion. |
| **3** | Tail-weighted distillation from a proven-good tree score still cannot reach d0.10 ≥ 0.90 at 0 fires | **KILL — permanent, pre-registered.** | Stop. The head class is genuinely the limit. Publish §3 of the result file with the tree ROC as the documented gap. **Never** restate it as a feature-space collision (ledger §2.3). |
| **4** | T1 shows `--square` was hurting and its removal alone clears the bars | **Confound, not a frontier.** | Report it as a confound found; the ledger's F1 row gets a correction banner, not a rewrite. |

Branch 3 is a *result*, not a failure of the session. It closes the last open lever on §3.1.

## 5. Traps — each of these cost time once

| Trap | Rule |
|---|---|
| `ndarray.ptp` | Removed in numpy 2. Use `np.ptp(x, axis=-1)`. |
| `expected shape=(None,100,88), found (32,88)` | The grafted model is **sequence-input**. Never `model.predict(F)` on raw 88-dim features — route through `Predictor(cand).distribution(F)["probs"]`. |
| Aux gate percentiles look degenerate | The gate is `sigmoid(50·(logit−τ))` and saturates to {0,1}. Read the **pre-activation** off `clock_phase_aux`. (Cost a run in the markov study.) |
| Tail rate from 400 traces | Under-powered (P3). B ≥ 4096 + Clopper–Pearson, always. |
| `TAU_Q` read as an FP budget | It is not (P2) — the legacy pool is 57% clean-carrier near-positives. Use `--tau-benign-fp`. |
| Build-to-build deltas | Confirm `tf.keras.utils.set_random_seed(SEED)` is in the path before believing any delta (P1). |
| PowerShell `2>$null` | Swallows tracebacks. Redirect stderr to a **file** and filter TF noise. |
| Backgrounding a cold TF import | Has hung in this repo. Run inline. |
| `&` + `run_in_background` | Kills an EXIT trap silently. Never pair them. |
| Believing my own root cause | Demand a **constructive counterexample** before calling any frontier fundamental (§2.3). |

## 6. What this plan explicitly does NOT do

- Does not promote anything, run `setx`, or change `ZT_MODEL_VERSION`.
- Does not touch the feature contract. Adding a modulation-index descriptor is scientifically
  legitimate and is a **v7 program** (`core/sidechannel/feature_extractor.py` hardcodes
  `POWER_DIM = 80`); it is out of scope here.
- Does not re-test the five hypotheses the ledger §2.6 already rejected.
- Does not touch `stochastic_markov_glitch`. The 189 confident misses there sit 1068–2517 aux units
  below threshold vs −172 for median benign — **no movement of the aux ROC reaches them**
  (`MARKOV_CONFIDENT_MISS_RESULT.md` §5). §3.1 and §3.2-2 are not a two-for-one.
- Does not attempt §3.2-3 (UNKNOWN-head routing) or §2.5 (fv3 / strict PJDL).

## 7. Stuck protocol

If T3 does not converge, or a result contradicts the ledger: **stop and report the contradiction**
rather than tuning past it. Specifically — if a candidate's numbers beat §2.4's HGB row, suspect
eval leakage first and re-derive the fit/measure split before believing it. If two retrains in a
row move a metric by less than its own Clopper–Pearson width, that axis is noise-dominated and is
**exhausted**: record it and go to branch 3. Do not spend retrain 5.

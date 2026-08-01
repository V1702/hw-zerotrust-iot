# FUTURE_WORK §3.1 — RESULT: the head class is the limit. Pre-registered KILL.

> Executed 2026-08-01 per `AUX_TAIL_OBJECTIVE_PLAN.md` (commit `544d51e`). All four steps the
> ledger designed — (a) `--square` ablation, (b) tail-aware early stopping, (c) tail-weighted
> distillation from the tree, (d) partial-AUC rank loss — were run. **Nothing promoted.**
> Five frozen md5s unchanged before and after; suite **609 passed / 0 failed**; tree clean.
> All data **SYNTHETIC**. LOCAL ONLY, never pushed.
>
> **Verdict: decision-table branch 3 — the permanent, pre-registered kill.** The gap between
> *demonstrated-achievable* (trees) and *realized-in-a-graftable-head* is now CLOSED as a
> negative result, with the teacher measured on the same axis as the students.

---

## 1. Headline

The ledger has said since 2026-07-23 that a rule clearing all three bars **provably exists** on
the frozen 88 dims (an HGB tree ensemble), but that no graftable dense head realizes it. Option C
— "the loss, not the architecture, is the binding constraint" — was the last untried lever.

**The hypothesis is refuted.** Changing the loss to the two objectives that directly target the
tail — distillation from the proven-good tree score, and a partial-AUC rank loss — moves the
frontier by **9–17% of the teacher gap at loose thresholds and 0% at the operating point**.

Two results make the kill safe to declare:

1. **The teacher was re-measured on the students' own axis and reproduces.** At an eval-benign
   control rate of **0.0000**, HGB reaches d0.10 **0.9531** and d0.05 **0.2231** — clearing the
   0.90 kill floor and the AM-3 stretch **simultaneously**, which is exactly the combination the
   ledger says dense heads cannot reach. The best dense head at that point reaches d0.10 0.6729.
   So the failure is the student's, not a mis-stated teacher.
2. **A dense head reached full accuracy parity for the first time — and the frontier did not
   move.** The rank-loss head scores `acc8` **0.9978**, `NO_ATTACK` **0.9975**, **0 benign
   UNKNOWN fires** — the v5 ceiling, exactly, and the first candidate in this project to hit it
   while passing every AM-CPA *blocker*. Its d0.10 is **0.8652**, inside the previously
   documented 0-fire band [0.678, 0.8887] and below the 0.90 floor. Parity still costs the
   coverage, by the same amount as before.

## 2. Gates

| Gate | Result |
|---|---|
| **G-1** five frozen md5s before **and** after | PASS — v1 `9a2f8f4b…` · v5 `ed267812…` · v5 tflite `faf9e423…` · v6 `9379447d…` · v6 tflite `764bee4e…` |
| **G-2** suite not regressed | **609 passed / 0 failed** (T0 and T7) |
| **G-3** the refactor is behaviour-neutral | Default-path rebuild is **bit-identical** to the deployed `_v6_auxhead_det.npz` — `array_equal` on `mu`, `sd`, `tau_pool`, `w0..w3`, `max|Δ| = 0.0`, and `tau(0.980) = 1.9369` reproduced to the digit |
| **G-4** the cheap screen is a faithful proxy | At the deployed tau the aux-only screen gives d0.10 **0.9546** vs published **0.9570**, d0.05 **0.3457** vs **0.3330**, AM-5 **0.0055** vs **0.0059** |
| **G-5** the screen predicts the graft | Screen predicted d0.05 0.3716 / d0.10 0.9683 / AM-5 0.0079 for T3a; the grafted model measured **0.3770 / 0.9600 / 0.0088** |
| **G-6** no eval generator, metric, bar or test touched | PASS — new levers are additive and default OFF; `--square`/`--tail-w`/`--tau-benign-fp` paths unchanged |
| **G-7** nothing promoted | PASS — all candidates under `models/trained/_s31/` (gitignored); `ZT_MODEL_VERSION` untouched; no `setx` |

## 3. The methodological finding — the comparison axis was wrong

This is the single most reusable result here, and it is the same class of error as
`MARKOV_CONFIDENT_MISS_RESULT.md`: **a number measured against the wrong reference.**

`V6_ACCURACY_PARITY_RESULT.md` §6 and the ledger §2.5 compare heads at matched **held-out
training-side benign FP** (the `--tau-benign-fp` budget). The bars are not written on that axis.
`AM-5` and the readiness benign fires are measured on the **eval benign control** — the
`gen_amcpa(depth=0.0)` population, i.e. the plain `gen_normal` substrate *without* the benign
families. The two populations rank heads differently, and the mapping between them is
head-specific:

| head | tau | held-out benign FP | eval benign FP | ratio |
|---|---|---|---|---|
| deployed v6 (32-unit) | 1.9369 | 0.0360 | 0.0055 | 6.5× |
| T3a distilled (64,32) | 2.2724 | 0.0200 | 0.0079 | 2.5× |

Consequence, measured: at matched held-out FP 0.020 the distilled head appears to beat the
deployed head on d0.10 by **0.3374 → 0.9683**, a spectacular 0.63 gain. **It is an artifact.**
The two taus sit at different eval-benign rates. Re-measured on the eval-benign axis the two
heads are the same curve.

**The deployed gate's actual benign FP budget is 0.03600 [0.03190, 0.04047], not 0.02** — its
`TAU_Q=0.980` is a quantile of the legacy pool that is 57% clean-carrier near-positives (ledger
P2). Any future head comparison must be read on the eval-benign axis.

## 4. The frontier — detection vs the EVAL benign control rate

B=2048/depth, benign control B=8192, deployed 10:3 window rate alongside. Tau swept against the
eval benign scores so **every head is read at identical operating points by construction**. This
is an ROC read-out, not a calibration: no candidate is thresholded for promotion from eval data,
and the deployable tau still comes from the held-out benign pool.

**d0.05 — the steep region `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` §6 says to aim at:**

| eval benign | deployed v6 | f1 (`--square`) | T1 (no square) | T3a distill | **T3d rank** | **HGB teacher** |
|---|---|---|---|---|---|---|
| 0.0199 | 0.4595 | 0.4810 | 0.4731 | 0.4819 | **0.5034** | **0.7603** |
| 0.0099 | 0.3892 | 0.3989 | 0.3984 | 0.3975 | **0.4331** | **0.6538** |
| 0.0054 | 0.3447 | 0.3159 | 0.3350 | 0.3311 | **0.3706** | **0.5532** |
| 0.0029 | 0.2896 | 0.2563 | 0.2666 | 0.2847 | 0.2979 | **0.5029** |
| 0.0010 | 0.2168 | 0.1626 | 0.1660 | 0.1831 | 0.2109 | **0.3721** |
| 0.0000 | 0.0273 | 0.0444 | 0.0586 | 0.0444 | 0.0122 | **0.2231** |

**d0.10 — the user kill floor (≥ 0.90):**

| eval benign | deployed v6 | T3a distill | T3d rank | **HGB teacher** |
|---|---|---|---|---|
| 0.0099 | 0.9644 | 0.9697 | 0.9766 | **0.9990** |
| 0.0054 | 0.9541 | 0.9600 | 0.9688 | **0.9980** |
| 0.0010 | 0.9141 | 0.8848 | 0.9194 | **0.9868** |
| 0.0000 | 0.6265 | 0.6729 | 0.5586 | **0.9531** |

**Fraction of the teacher gap closed by the best dense head**, which is the number that decides
the kill: **16.6%** at eval benign 0.0099 · **12.4%** at 0.0054 · **8.7%** at 0.0000. *The gap
widens as you approach the operating point* — the opposite of what a loss-limited hypothesis
predicts.

## 5. What each designed step actually did

| step | lever | outcome |
|---|---|---|
| **(a) T1** | `--square` off, else the F1 config | **Null.** Within ±0.02 of `f1_square` at every operating point. The ledger's suspicion that `--square` was *hurting* is **not supported** — it is neither helping nor hurting. Confound removed. |
| **(b) T2** | `--es-tail`, early-stop on low-band recall at held-out-benign q0.998 instead of global val AUC | **Harmful in combination with distillation.** The monitor peaked at epoch 0 (0.0403) and never improved, restoring an untrained head; the resulting candidate is far below every other head (d0.10 0.2397 at matched benign). The metric is too noisy to steer on. |
| **(c) T3a** | `--distill`, weighted MSE onto `hgb.decision_function`, weights kernelled at the operating threshold | **Transferred nothing of the tail ordering.** Lands on the deployed head's frontier. Notably it did *not* inherit the teacher's PJDL collapse (aux PJDL 0.9551 vs teacher 0.2266) — further evidence it learned a different function, not a compressed one. |
| **(d) T3d** | `--rank-loss`, softplus pairwise ranking of positives against only the top 5% of the batch's negatives | **The only real gain, and it is small.** +0.026 to +0.044 d0.05 over the deployed head at eval benign 0.005–0.020 (≈2σ at B=2048), **0 at the tight end**. Achieved full accuracy parity — see §6. |

## 6. The parity result, stated carefully

`T3d_rankloss` on the real build path:

| | acc8 | NO_ATTACK | benign row (readiness, n=400) | fires |
|---|---|---|---|---|
| deployed v6 | 0.9969 | 0.9900 | `[396,0,0,1,0,0,0,0,3]` | 3 |
| T3a distill | 0.9962 | 0.9850 | `[394,0,0,1,0,0,0,0,5]` | 5 |
| **T3d rank** | **0.9978** | **0.9975** | `[399,0,0,1,0,0,0,0,0]` | **0** |

AM gate for T3d: AM-1 1.0000 ✅ · **AM-2 0.8652** ✅ (bar 0.50) · **AM-3 0.1094 ❌** (bar 0.20) ·
AM-4a 1.0000 ✅ · AM-4b 0.9951 ✅ · AM-5 0.0029 ✅ · AM-6@{0.50,0.80,1.20} all ✅ — *blockers
pass, stretch fails.*

**Against the promotion criteria it FAILS**: d0.10 0.8652 < the 0.90 user kill floor, and AM-3
0.1094 < 0.20. Its 0-fire d0.10 of 0.8652 sits inside the ledger's previously documented 0-fire
band [0.678, 0.8887] and is statistically indistinguishable from its best member (0.8887,
~1.1σ apart at B=1024). **Parity costs the same coverage it always did.** This is a confirmation
of the frontier, not a move of it.

Honesty note on the 3 vs 5 vs 0 fires: at n=400 with a true rate p ≈ 0.005–0.01, these counts are
~1.5σ apart (ledger P3). **Do not read 5 as "worse than 3" or 0 as "solved"** — the properly
powered statement is the B=8192 eval-benign column in §4.

## 7. What this settles, and what it does not

**Settles.** Option C is spent and closed. The loss is *not* the binding constraint: two
objectives aimed squarely at the tail recover under a fifth of the teacher's advantage, and less
of it the closer you get to the operating point. Per the pre-registered kill this is a
**head-class limit with the tree ROC as the documented gap** — and it must **never** be restated
as a feature-space collision (ledger §2.3). The §2.4 counterexample is independently reproduced
on a different pool, so the "provably reachable on the frozen 88 dims" claim stands and is now
stronger.

**Does not settle.** (a) *Why* a Dense stack cannot represent the tree's conditioning on
`comb_ac` — this measures that it does not, not why. (b) Whether a non-graftable score function
could be deployed some other way — the teacher's own PJDL collapse (aux fire 0.2266 at eval
benign 0.0054, 0.0215 at 0.0000) means **the tree is not promotable as-is either**, and that is
new: the ledger listed it as a "watch", it is now measured. (c) Real silicon — everything here is
synthetic. (d) The 0.9978 ceiling itself, which is the frozen v5 CNN, not the aux gate.

**What §3.1 has left.** Only the `_v5i16b_g3fz_ep2` lead (a *base-model* fine-tune, not an aux
head) and "attack the real ceiling", which is a v7-scale program. The aux-head lead is closed.

## 8. Evidence

| Artifact | Contents |
|---|---|
| `models/robustness/reports/aux_tail_screen.json` | T4 screen, 5 heads × (deployed-tau anchor + 4 FP budgets) × 16 cohorts |
| `models/robustness/reports/aux_tail_frontier.json` | §4 frontier, 4 heads |
| `models/robustness/reports/aux_tail_frontier_rank.json` | §4 frontier incl. the rank-loss head |
| `models/robustness/reports/aux_teacher_frontier.json` | the HGB teacher on the same axis |
| `models/robustness/reports/amcpa_gate_s31_t3{a,d}_*.json` | AM-1..AM-6 on the grafted candidates |
| `models/robustness/reports/deployment_readiness_s31_t3{a,d}.json` | parity / benign fires |
| `models/trained/_s31/` (gitignored) | 4 aux checkpoints, 4 grafted candidates, all logs |

Code: `models/robustness/aux_tail_screen.py` (new — screen + frontier),
`models/robustness/v6_build/probes/teacher_frontier.py` (new),
`models/robustness/v6_build/build_v6_raw88.py` (`--es-tail`, `--distill`, `--distill-width`,
`--rank-loss`, `--rank-topq`; `pool`→`_pool`, cached `build_cal_pool()`; default path proven
bit-identical).

**New trap, cost one restore:** `deployment_readiness` writes `readiness_{confusion,robustness,
threshold}.png` **by default**, and those three files are **tracked** and depict the deployed
model. Running it on a candidate silently overwrites them. Restore with `git checkout --` after
any candidate readiness run, or pass `--plot-prefix`.

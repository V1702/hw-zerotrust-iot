# FUTURE WORK — the single backlog

Opened 2026-07-26 at the close of Workstream C. Nothing here is approved or scheduled;
this is the parked list, in the order I would tackle it. The project is currently in the
**filing** posture (patent + paper), not the fielding posture.

**Read before starting anything in §3:** §4 is a list of approaches that have already been
run to exhaustion and produced NEGATIVE results. Re-running them is the most likely way to
waste a session on this project.

---

## 1. Workstream D — productionization (deferred by the user, 2026-07-26)

Full scope in `WORKSTREAM_C_HANDOFF.md` §4. Required only for *fielding*, not for filing.
None of it is patentable and none of it blocks the paper.

1. **No launcher.** `uvicorn.run` appears only inside a docstring at `gateway/startup.py:199`;
   the app has only ever been driven in-process by TestClient.
2. **No secrets path.** Nothing calls `load_dotenv`; `.env` is docker-compose-only and
   self-labels "NOT for production". JWT key, HSM PINs, DB password have no injection
   mechanism. (This is why both cutovers used `setx`.)
3. **SoftHSM, not hardware** (`core/hsm/hsm_interface.py`) — the root of trust of a
   *hardware* zero-trust system is currently software-emulated. This is the item most
   likely to be challenged by a reviewer.
4. **Dev PKI** — self-signed ZTIOT root; `benchmark.py:165` calls `tls_insecure_set(True)`.
5. **No ops** — no CI (follows from the local-only pre-patent invariant), no monitoring,
   alert routing, or backup/restore.
6. **Thin silicon evidence** — one Nexys A7-50T, one bitstream. Fleet use needs per-board
   calibration plus the `{board_serial: calibration_path}` registry deferred in
   `FRONTEND_DEPLOYMENT_PLAN.md` §11.

---

## 2. Carried over from Workstream C's close (2026-07-26)

| # | item | why it matters | scope |
|---|---|---|---|
| 2.1 | **AM-CPA low-depth blind spot** — v6 evades at modulation depth ≤ 0.18 (`V6_AUX_GATE_LEDGER.md`). **Neither red-team battery tests it**; `amplitude_modulated_glitch` runs well above that depth. | A real capability limit a reviewer can probe, and currently unmeasured rather than merely unfixed. | Research (see §3.2) |
| 2.2 | **Serving latency** — the wired path runs **~87 ms/trace** on the Keras h5. The 10 ms p99 SLO belongs to the TFLite path (G7 = 2.54 ms). | The difference between "the detector works" and "the detector works at line rate". | Engineering |
| 2.3 | **`gateway/startup.py:182`** — `MonitoringPipeline()` is called with no arguments inside a try/except, so it always raises `TypeError`, is swallowed, and reports `pipeline: false`. The live pipeline never constructs there. | Small, real, and squarely in D's launcher scope. | Workstream D |
| 2.4 | **Fleet calibration registry** — `{board_serial: calibration_path}`. | `ZT_RAW_FRONTEND` is a **per-board** setting; more than one board needs a resolver. | Workstream D §6 |
| 2.5 | **Strict PJDL closure** — G10 is closed by a user-accepted amendment at campaign 0.857 with the failing cell pinned to (β=0.4, amp=0.15). The `feature_version=3` phase-coherence channel is the paper-strength route (`V5_FORWARD_PLAN.md` §4.3). | fv3 never landed; the 88-dim contract is what v4/v5/v6 all share. Changing it invalidates `REF_MEAN`/`REF_STD` and every frozen fingerprint. | Research, expensive |

**On 2.2, one hard invariant:** the v6 TFLite artefact must stay **float32**. The aux gate is
`sigmoid(50·(a−τ))`; fp16 rounding is amplified ~50× and silently flips AM-CPA
UNKNOWN → known class (3795/3800 traces). Never fp16 v6.

---

## 3. New goals (user-requested, 2026-07-26) — accuracy + novel-attack detection

Both are research tracks. Neither has a plan yet; when one is opened it gets its own
`*_PLAN.md` and its own gate set, same as V4/V5/V6.

### 3.1 Raise 8-class accuracy

Current: deployed v6 `acc8 = 0.9969` (3 benign→UNKNOWN aux fires) vs v5's `0.9978` — v6 pays a
**0.0009 parity gap** for its AM-CPA coverage (`V6_AUX_GATE_LEDGER.md` row 1). `G6` (8-class
accuracy under σ=0.4 noise) sits at **0.8229**, well above its 0.6 bar but the weakest accuracy
number in the gate set.

The honest framing: **accuracy is not currently the binding constraint** — detection coverage
is. Every accuracy gain attempted so far has been paid for out of some robustness axis. Any
new attempt should state up-front which axis it is willing to spend, and measure it.

Open leads, in order of cost:
- **`_v5i16b_g3fz_ep2`** — wins on acc8, p-e, PJDL and G9; fails G3 by **0.0067**. One head-only
  fine-tune is the cheapest live lead on the board.
- **A stronger aux score function** — this is the strongest lead in the whole document and it
  is *not* a dead end. `V6_ACCURACY_PARITY_RESULT.md` §3: an adversarial review **falsified**
  the feature-collision reading with a constructive counterexample — on the *same frozen 88-dim
  features*, a stronger score function clears all three bars at once. The frontier in §2 of that
  file is a **hypothesis-class limit of the 32-unit single-hidden-layer aux MLP**, not a property
  of the feature set. The deployed gate runs roughly **0.09–0.11 absolute depth-0.10 recall
  inside the achievable ROC of its own features.** That file's own conclusion: one further,
  well-targeted retrain is warranted before accepting any frontier. It was never done.

### 3.2 Raise novel / zero-day detection

This is the more valuable of the two for the paper — it is the project's actual claim.

Current measured position (all recomputed from artifacts in `RED_TEAM_EVALUATION_V6.md` §6):

| | value |
|---|---|
| open-set recall, mean over all TEN novel vectors | **97.90%** |
| worst single vector — `stochastic_markov_glitch` | **85.67%** (14.33% missed, **7.33% missed *confidently***) |
| UNKNOWN-head routing on novel voltage glitches | 46.67% |
| campaign-level detection | 100% (10/10) |
| AM-CPA at depth ≤ 0.18 | **blind, and untested** |

Three concrete targets:
1. **Measure the AM-CPA floor properly first.** A low-depth cohort is the single highest-value
   next experiment — it converts a documented anecdote into a measured frontier. Cheap.
2. **`stochastic_markov_glitch`'s confident misses.** 7.33% of traces land ≥0.5 on
   `NO_ATTACK`. Confident wrongness is the failure mode no confidence-threshold policy can
   filter, and it is worse than the thermal-ramp leak the audit did report.
3. **UNKNOWN-head routing rate.** Novel attacks mostly get absorbed into semantically adjacent
   *known* classes (chirps → `EM`, glitches → `FAULT`) rather than routed to UNKNOWN. Detection
   still fires, so this is not a miss — but a higher routing rate is what makes the open-set
   claim strong rather than incidental.

---

## 4. DO NOT RE-RUN — closed negative results

Each of these was taken to exhaustion with evidence. Re-opening one needs a *new mechanism*,
not another sweep.

- **V6 accuracy parity *within the plan's authorized levers*** (`V6_ACCURACY_PARITY_RESULT.md`,
  `V6_AUX_GATE_LEDGER.md`) — 0 aux fires ⇒ depth-0.10 recall ∈ [0.678, 0.858] < 0.90, sharply
  (0.9170 at 1 fire → 0.8887 at 0 fires). TAU_Q sweeps, hard-negative mining (hn2/hn4), HID128,
  and the F1 retrain were all tried and all failed. **Do not repeat those four.** What is NOT
  closed is the head class itself — see the second lead in §3.1.
- **V5 p-e strict closure** (`v5_pe_frontier_negative_result.md`) — blocked by a real
  frozen-CNN feature collision; three independent lines of evidence; iterations 17/18/19.
- **V5 Pareto frontier, 31 checkpoints** — p-e gains **always** cost PJDL sensitivity (same
  boundary, opposite sides). No 4-axis dominator exists among them. `ep6` is the deployed
  checkpoint by default, not by selection.
- **PJDL via optimizer-space (§4.1) and head-space (§4.2)** — campaign is stuck at 0.857 in
  both. The faint (0.4, 0.15) cell sits *inside* the benign aux-logit distribution.
- **Any unfrozen-CNN movement** (iter-11/13/15) — re-opens the VRIPPLE benign-supply-noise
  false alarms every single time.

## 5. Standing invariants for any of the above

Carried from Workstream B/C §1 and not up for renegotiation:

1. **LOCAL ONLY.** Never `git push`. Pre-patent.
2. **Never self-promote.** Nothing serves traffic without an explicit user sign-off gate.
3. **md5-guard before and after every step** — v1 `9A2F8F4B…`, v5 `ED267812…`/`FAF9E423…`,
   v6 `9379447D…`/`764BEE4E…`. "exit 0" is not evidence.
4. **Never delete `zerotrust_ai_v1.h5`** — v1 is the rollback and `verify_phase12_FINAL.py:68`
   hardcodes it.
5. **Every change behind a reversible flag**; rollback stays one line.
6. `StopGradient` stays a registered custom layer, never a `Lambda`.
7. **No benchmark gaming.** No eval-generator edits, no metric redefinition, no loosened bars.
   Amendments are allowed only with the user's explicit acceptance, and are labelled as such.
8. **Never fp16 the v6 aux gate.**
9. **Never hardcode the feature width** — call `active_feature_version()`.
10. **Never run `train_model_v5.py --stage calib|adv`** casually — it clobbers 6 deployed
    artifacts. Guard with a backup + `trap restore EXIT`, and never pair a trailing `&` with
    the Bash tool's `run_in_background` (it kills the trap silently).
11. **Label SYNTHETIC vs REAL** in every report. Same-generator numbers are optimistic and
    must say so.

# RESUME PROMPT — paste the block below into a fresh session

Written 2026-07-26 at the close of Workstream C. Keep this file updated when the state
changes; it is the one thing that has to be right for a cold start to go well.

---

Resume the Hardware Zero-Trust IoT / Side-Channel AI Defense project. Repo root is the
working directory, branch `main`, last commit `a7ba456`. Read these three first, in order,
before doing anything: `current_state.md`, `FUTURE_WORK.md`, then `V6_AUX_GATE_LEDGER.md`
and `V6_ACCURACY_PARITY_RESULT.md`. Do not re-plan what is already planned there.

WHERE THE PROJECT IS. Software phases 0-12 and VLSI V0-V10 are verified and tagged; silicon
goes through to SKY130 GDSII at 100 MHz plus a Tiny Tapeout package. `zerotrust_ai_v6` is
live (`ZT_MODEL_VERSION=v6`), 10/10 gates. Workstream C closed 2026-07-26: the RAW affine
front-end is wired into the live path via `core/ai_defense/raw_ingest.py` (gates FD-1..FD-11
all pass, evidence `vlsi/reports/frontend_deployment_execution.json`), `ZT_WINDOW_ALERT` was
added and promoted to `10:3`, and `RED_TEAM_EVALUATION_V6.md` gained an amendment section 6.
Full suite is 365 passed / 0 failed. Workstream D (launcher, secrets, real HSM, PKI, ops,
fleet registry) is DEFERRED by me - do not start it and do not re-raise it; the project is
parked in the FILING posture (patent + paper).

FLAG STATE. `ZT_MODEL_VERSION=v6` (rollback `=v1`). `ZT_WINDOW_ALERT=10:3`, armed, set via
`setx` in user scope - never `.env`. `ZT_RAW_FRONTEND` is UNSET and MUST STAY UNSET on this
synthetic dev box: measured 2026-07-26, turning it on takes 50 synthetic benign traces from
mean 1.5989 to -337.9858 and benign FP from 0.0200 to 1.0000. It is a PER-BOARD setting,
correct only on a host wired to real silicon with that board's own calibration file.

WHAT I WANT NEXT. Two research goals, both in `FUTURE_WORK.md` section 3:

  (1) RAISE 8-CLASS ACCURACY. Deployed v6 `acc8 = 0.9969` with 3 benign->UNKNOWN aux fires,
      versus v5's `0.9978`. `G6` (accuracy under sigma=0.4 noise) is 0.8229. Accuracy is
      currently NOT the binding constraint - detection coverage is - so any attempt must
      state up front which robustness axis it is willing to spend and then measure it.

  (2) RAISE NOVEL / ZERO-DAY DETECTION. This is the project's actual claim and the more
      valuable of the two. True open-set mean over all ten novel vectors is 97.90% (not the
      98.94% the red-team report published, which was Battery A alone). Worst vector is
      `stochastic_markov_glitch` at 0.8567, with 7.33% of traces missed CONFIDENTLY (>=0.5
      mass on NO_ATTACK) - the failure mode no confidence threshold can filter. UNKNOWN-head
      routing on novel voltage glitches is only 46.67%. And v6 is blind to AM-CPA below
      modulation depth 0.18, which NEITHER red-team battery tests.

THE STRONGEST LEAD, and it serves both goals at once. `V6_ACCURACY_PARITY_RESULT.md`
section 3 FALSIFIED the feature-collision reading with a constructive counterexample: on the
same frozen 88-dim features, a stronger score function clears all three bars simultaneously.
So the parity frontier is a HYPOTHESIS-CLASS LIMIT of the 32-unit single-hidden-layer aux
MLP, not a property of the feature set, and the deployed gate runs roughly 0.09-0.11
absolute depth-0.10 recall INSIDE its own features' achievable ROC. That file's own
conclusion was that one further well-targeted retrain is warranted. It was never done. The
aux gate is also what routes novel attacks to UNKNOWN, so widening its head class is the one
change that could move accuracy and novel detection together.

CHEAPEST HIGH-VALUE EXPERIMENT, do this before any retraining: measure the AM-CPA low-depth
frontier. Pure evaluation, no new weights, no risk to frozen artefacts, and it converts a
documented anecdote into a curve that belongs in the paper.

DO NOT RE-RUN - `FUTURE_WORK.md` section 4 has the detail. V6 accuracy parity within the
plan's authorized levers (TAU_Q sweeps, hard-negative mining hn2/hn4, HID128, the F1 retrain
- all four failed); the V5 p-e strict closure; the 31-checkpoint Pareto sweep; PJDL via
optimizer-space and head-space; and any unfrozen-CNN movement, which re-opens the VRIPPLE
benign-supply-noise false alarms every single time. Re-opening one of these needs a NEW
MECHANISM, not another sweep.

INVARIANTS - these are not up for renegotiation.
  1. LOCAL ONLY. Never `git push`. Pre-patent.
  2. Never self-promote. Nothing serves traffic without an explicit sign-off from me.
  3. md5-guard the frozen artefacts before AND after every step, plus `git status`.
     "exit 0" is not evidence. v1 `9a2f8f4b8f077e65ad695253a8fc908a` ·
     v5 `ed267812f9e67ba38bb8923175a4759e` · v5 tflite `faf9e42389e55fb69abab881d2ef242a` ·
     v6 `9379447d2f3aad9d366f64db994389df` · v6 tflite `764bee4e271d76384965df242c65b5b2`.
  4. Never delete `zerotrust_ai_v1.h5` - it is the rollback and `verify_phase12_FINAL.py:68`
     hardcodes it.
  5. Every change behind a reversible flag; rollback stays one line.
  6. `StopGradient` stays a registered custom layer, never a `Lambda`.
  7. Never convert v6 to fp16 TFLite. The aux gate is `sigmoid(50*(a-tau))`; fp16 rounding is
     amplified ~50x and silently flips AM-CPA UNKNOWN -> known class. v6 is float32.
  8. Never hardcode the feature width - call `active_feature_version()`. The contract is
     fv2 / 88-dim; fv3 never landed.
  9. No benchmark gaming: no eval-generator edits, no metric redefinition, no loosened bars.
     Amendments need my explicit acceptance and must be labelled as amendments.
 10. Never run `train_model_v5.py --stage calib|adv` casually - it clobbers 6 deployed
     artifacts. Guard with a backup plus `trap restore EXIT`, and never pair a trailing `&`
     with the Bash tool's `run_in_background`, which kills the trap silently.
 11. Label SYNTHETIC vs REAL in every report. Same-generator numbers are optimistic and must
     say so. This project targets a patent and a paper - never regress a result, and never
     present a synthetic number as a silicon one.

HOW TO WORK. Windows 11, PowerShell 5.1 (no `&&`/`||`, no here-string tricks - write a real
`.py` file and run it by path). Long test suites go in the background. Keep `current_state.md`
terse; verbose notes belong in `vlsi/ENG_NOTES.md` and `vlsi/BUGS_FIXED.md`. Report failures
with the actual output rather than summarising them away.

Start by reading the four files above and telling me what you think the first experiment
should be, with its cost and what it would prove. Do not change any code until we agree.

# RESUME PROMPT — paste the block below into a fresh session

Updated **2026-08-01** at the close of FUTURE_WORK §3.2 item 1 / §2.1 (the AM-CPA low-depth
frontier). §2.2 closed 2026-07-31 and Workstream D 2026-07-29; both sections below are still
accurate. Keep this file updated when the state changes — it is the one thing that has to be
right for a cold start to go well.

---

Resume the Hardware Zero-Trust IoT / Side-Channel AI Defense project. Repo root is the
working directory, branch `main`, working tree clean, no git remote exists. Read these
first, in order, before doing anything: `current_state.md`, `FUTURE_WORK.md`,
`SERVING_LATENCY_HANDOFF.md`, `WORKSTREAM_D_HANDOFF.md`, then `V6_AUX_GATE_LEDGER.md` and
`V6_ACCURACY_PARITY_RESULT.md`. Do not re-plan what is already planned there.

**§2.2 IS DONE (2026-07-31, awaiting sign-off; nothing promoted).** The real-silicon demo
path went 90.8 → **1.80 ms/trace** by selecting the TFLite backend it already had, proven
equivalent to the h5 at argmax **1.000000** over 4667 traces including 91 real-silicon
windows and the whole AM-CPA depth ladder. Three things to know cold: (a) the ~87 ms was
never a serving-stack property — the gateway already resolved to `zerotrust_ai_v6.tflite`;
it was one demo call site that hardcoded the h5. (b) "call the model directly instead of
`Model.predict()`" is a **2× regression** (197 ms eager vs 90 ms); `tf.function` gets 9.09 ms
but still misses the 10 ms p99, so no Keras fast path was wired. (c) `InferenceEngine`
silently falls back TFLite→Keras, so assert on `engine._backend`, never on the path you
asked for.

**§2.1 / §3.2 item 1 ARE DONE (2026-08-01, read-only, nothing promoted)** —
`AMCPA_LOW_DEPTH_FRONTIER_RESULT.md`. Know three things cold. (a) **The project's own
documented limit was wrong**: "v6 is blind to AM-CPA below modulation depth 0.18" is *v5's*
floor, and it had propagated into four files. v6 measured: 1.0000 down to depth 0.16, 0.9629
at 0.10, **d50 0.058 per trace**. (b) **Under the deployed `ZT_WINDOW_ALERT=10:3` consensus
the frontier is d50 0.042 and benign FP FALLS 0.0116 → 0.00008.** Every AM-CPA number
published before that date is single-trace and therefore pessimistic about the deployed
system — but never quote a window detection rate without its window FP. (c) UNKNOWN routing
on AM-CPA is ~100% at every depth, against 46.67% on novel voltage glitches, so the open-set
route is not the weak component and §3.2 item 3 should be scoped to the vectors that actually
get absorbed. All SYNTHETIC.

**The next item is §4, tasks T1–T6** (triage + dashboard; plan `TRIAGE_DASHBOARD_PLAN.md`,
Step 0 already done). One input is owed by the user before a queue rate is a rate: **windows
per board per day.**

POSTURE. The patent and the paper are CLOSED at Workstream C (my decision, 2026-07-27).
Everything from Workstream D onward is fielding work aimed at COMPANIES: demonstrability
and engineering credibility, not filing. "It visibly runs" is a first-class goal. Nothing
needs to be patentable — it needs to run, be honest about its limits, and be shown. The
invariants below still apply in full; a system that quietly broke its own guarantees is a
worse portfolio piece, not a better one.

WHERE THE PROJECT IS. Software phases 0-12 and VLSI V0-V10 verified and tagged; silicon
goes through to SKY130 GDSII at 100 MHz plus a Tiny Tapeout package. `zerotrust_ai_v6` is
live (`ZT_MODEL_VERSION=v6`), 10/10 gates. Workstream C closed 2026-07-26 (RAW affine
front-end wired into the live path, `ZT_WINDOW_ALERT` promoted to `10:3`). **Workstream D
closed 2026-07-29** — D1..D6 all committed (`04d8589`..`78e5c68`): a real launcher
(`python -m gateway --check|--serve`), secrets injection, a pluggable HSM backend, PKI
verification re-enabled everywhere, local ops (`verify_workstream_d.py`, `/metrics`,
`ZT_ALERT_CHANNELS`, `backup_restore.ps1`, inert CI), and a fleet calibration registry.
Full suite is now **525 passed / 0 failed** (was 365). Nothing from D has been promoted.

THE TWO THINGS D FOUND THAT ARE WORTH KNOWING COLD:
  (a) `start_monitoring()` had called `MonitoringPipeline()` with zero arguments against a
      two-required-argument signature, inside a bare `except`. It raised `TypeError` on
      every call since it was written, so the live monitoring pipeline had NEVER ONCE run —
      it just reported `pipeline: false` forever. Fixed in D1.
  (b) On Windows, spawning TensorFlow-loading child processes makes the OS trim the PARENT
      pytest process's working set, evicting its own TFLite pages and inflating later
      wall-clock p99 measurements. This presents as an intermittent SLO failure that moves
      between tests. If you see `p99_latency_ms` or `response_time_ms` fail marginally in a
      full run but pass in isolation, this is why. Do NOT relax the bar — reduce the number
      of TF child processes the suite spawns.

DEPLOYMENT POLICY (user, 2026-07-31). **Nothing is promoted per-item. Every cutover —
flags, defaults, backends — batches into ONE deployment at the end of the whole programme.**
So the close-out of each backlog item stops at "done, not promoted, rollback is one line",
and that is the CORRECT terminal state, not an unfinished step. Do not ask to promote at the
end of an item; do not treat an unpromoted flag as a loose end. Keep every change reversible
and its rollback one line, because they will all be turned on together and must be
individually revertible if the batch misbehaves.

FLAG STATE. §2.2 added NO new flag — the TFLite backend is a per-call argument
(`hil_attack_detection_real_silicon(..., backend="tflite")`), default `"keras"` = unchanged.
Promoted: `ZT_MODEL_VERSION=v6` (rollback `=v1`), `ZT_WINDOW_ALERT=10:3`. Both
set via `setx` in user scope — never `.env`. UNSET and must stay unset on this synthetic dev
box: `ZT_RAW_FRONTEND` (measured 2026-07-26 — turning it on takes 50 synthetic benign traces
from mean 1.5989 to -337.9858 and benign FP from 0.0200 to 1.0000; it is a PER-BOARD setting,
correct only on a host wired to real silicon with that board's own calibration file). Added
by D, ALL unset, NONE promoted, rollback for each is "unset it": `ZT_HSM_BACKEND`,
`ZT_HSM_PKCS11_LIB`, `ZT_PKI_STRICT`, `ZT_ALERT_CHANNELS`, `ZT_BOARD_SERIAL`. With every D
flag unset, `core.model_registry.describe()` is byte-identical to the pre-D baseline — that
is the regression check to run first if anything looks off.

WHAT IS HONESTLY STILL BROKEN, say so to anyone who asks: the root of trust is
software-emulated (the `pkcs11` path has never run against a physical token, not even
SoftHSM2); the PKI root is self-signed with its key in the repo, no CRL, no OCSP; and all
real-silicon evidence in this project comes from ONE Nexys A7-50T, registered under a
logical name because no hardware serial is recorded anywhere in the repo.

WHAT I WANT NEXT — `FUTURE_WORK.md` is the single backlog. Section 1 (Workstream D) is
struck as done. I RE-ORDERED the rest on 2026-07-29 at D's sign-off, and the order is now:

    2.2 (serving latency, DONE 2026-07-31)  ->  section 4 (triage + dashboard) <- NEXT
                           ->  rest of section 2  ->  section 3 (research, LAST)

The section numbers were deliberately NOT renumbered — only the execution order changed, so
every existing reference to "section 3" or "section 4" still points where it did. The
original order put section 4 last because its quarantine queue would harvest labelled real
traces to feed the section-3 research; closing the patent and paper removed that argument.
Ask me before opening any section.

  SECTION 2, carried — 2.2 is CLOSED (2026-07-31, `SERVING_LATENCY_HANDOFF.md`); the demo
  path now serves at 1.80 ms/trace and the default is still unchanged. Remaining: 2.1 the
  ~~AM-CPA low-depth blind spot~~ CLOSED 2026-08-01 by measurement
  (`AMCPA_LOW_DEPTH_FRONTIER_RESULT.md`): the "<= 0.18" figure was v5's floor, wrongly
  restated as v6's in four files. v6 is 100% to depth 0.16, d50 0.058 per trace and 0.042
  under the deployed 10:3 consensus. Measured, not fixed — moving the frontier is §3.1;
  2.5 strict PJDL closure via a `feature_version=3` phase-coherence channel, which is
  expensive and invalidates the 88-dim contract every model shares. 2.6/2.7/2.8 are the HSM,
  CA and fleet items above — those need procurement or hardware, not code.

  SECTION 3, research: raise 8-class accuracy (deployed v6 `acc8 = 0.9969` with 3
  benign->UNKNOWN aux fires vs v5's `0.9978`; `G6` under sigma=0.4 noise is 0.8229; accuracy
  is NOT the binding constraint, coverage is, so any attempt must state up front which
  robustness axis it will spend and then measure it), and raise novel/zero-day detection
  (true open-set mean over all ten novel vectors is 97.90%; worst vector
  `stochastic_markov_glitch` at 0.8567 with 7.33% of traces missed CONFIDENTLY, i.e. >=0.5
  mass on NO_ATTACK — the failure mode no confidence threshold can filter; UNKNOWN-head
  routing on novel voltage glitches is only 46.67%).

  SECTION 4, production: uncertainty triage (allow / quarantine / block) plus an oversight
  dashboard. Its hard prerequisites D1, D2 and D5 are now MET as of Workstream D, so this is
  unblocked for the first time. Read section 4.2 before writing anything up — a confidence
  band cannot filter confident wrongness, so it does not close the 0.8567 number.

THE STRONGEST RESEARCH LEAD, and it serves both section-3 goals at once.
`V6_ACCURACY_PARITY_RESULT.md` section 3 FALSIFIED the feature-collision reading with a
constructive counterexample: on the same frozen 88-dim features, a stronger score function
clears all three bars simultaneously. So the parity frontier is a HYPOTHESIS-CLASS LIMIT of
the 32-unit single-hidden-layer aux MLP, not a property of the feature set, and the deployed
gate runs roughly 0.09-0.11 absolute depth-0.10 recall INSIDE its own features' achievable
ROC. That file's own conclusion was that one further well-targeted retrain is warranted. It
was never done. The aux gate is also what routes novel attacks to UNKNOWN, so widening its
head class is the one change that could move accuracy and novel detection together.

CHEAPEST HIGH-VALUE EXPERIMENT, do this before any retraining: measure the AM-CPA low-depth
frontier. Pure evaluation, no new weights, no risk to frozen artefacts, and it converts a
documented anecdote into a curve.

DO NOT RE-RUN — `FUTURE_WORK.md` section 5 has the detail. V6 accuracy parity within the
plan's authorized levers (TAU_Q sweeps, hard-negative mining hn2/hn4, HID128, the F1 retrain
— all four failed); the V5 p-e strict closure; the 31-checkpoint Pareto sweep; PJDL via
optimizer-space and head-space; and any unfrozen-CNN movement, which re-opens the VRIPPLE
benign-supply-noise false alarms every single time. Re-opening one of these needs a NEW
MECHANISM, not another sweep.

INVARIANTS — these are not up for renegotiation.
  1. LOCAL ONLY. Never `git push`. There is no remote and there should not be one.
  2. Never self-promote. Nothing serves traffic without an explicit sign-off from me, and
     every new flag ships defaulting OFF.
  3. md5-guard the frozen artefacts before AND after every step, plus `git status`.
     "exit 0" is not evidence. v1 `9a2f8f4b8f077e65ad695253a8fc908a` ·
     v5 `ed267812f9e67ba38bb8923175a4759e` · v5 tflite `faf9e42389e55fb69abab881d2ef242a` ·
     v6 `9379447d2f3aad9d366f64db994389df` · v6 tflite `764bee4e271d76384965df242c65b5b2`.
  4. Never delete `zerotrust_ai_v1.h5` — it is the rollback and `verify_phase12_FINAL.py:68`
     hardcodes it.
  5. Every change behind a reversible flag; rollback stays one line. A flag that is unset
     must leave `describe()` byte-identical.
  6. `StopGradient` stays a registered custom layer, never a `Lambda`.
  7. Never convert v6 to fp16 TFLite. The aux gate is `sigmoid(50*(a-tau))`; fp16 rounding is
     amplified ~50x and silently flips AM-CPA UNKNOWN -> known class. v6 is float32.
  8. Never hardcode the feature width — call `active_feature_version()`. The contract is
     fv2 / 88-dim; fv3 never landed.
  9. No benchmark gaming: no eval-generator edits, no metric redefinition, no loosened bars,
     no deleted, skipped or xfailed tests. Amendments need my explicit acceptance and must be
     labelled as amendments. The suite is 525 passed / 0 failed — never regress it.
 10. Never run `train_model_v5.py --stage calib|adv` casually — it clobbers 6 deployed
     artifacts. Guard with a backup plus `trap restore EXIT`, and never pair a trailing `&`
     with the Bash tool's `run_in_background`, which kills the trap silently.
 11. Label SYNTHETIC vs REAL in every report. Same-generator numbers are optimistic and must
     say so. Never present a synthetic number as a silicon one, and never claim a hardware
     root of trust that does not exist.

HOW TO WORK. Windows 11, PowerShell 5.1 (no `&&`/`||`, no here-string tricks — write a real
`.py` or `.ps1` file and run it by path; piping through PowerShell injects a UTF-8 BOM that
breaks `json.load` between processes). Long test suites go in the background. Plans live in
the repo as a committed `*_PLAN.md` with gates, traps and a stuck-protocol — not in chat.
Keep `current_state.md` terse; verbose notes belong in `vlsi/ENG_NOTES.md` and
`vlsi/BUGS_FIXED.md`. Report failures with the actual output rather than summarising them
away.

IS WORKSTREAM D CLOSED? Yes — fully, and the close is verifiable rather than asserted. All
six tasks D1..D6 are implemented, gated and committed (`04d8589`..`78e5c68`, close-out doc
`WORKSTREAM_D_HANDOFF.md`), the backlog is updated, and I signed off on 2026-07-29. The one
thing D deliberately did NOT do is promote anything: every flag it added is still unset and
nothing is serving, which was the plan's stop condition, not an unfinished step. Three things
remain open and are recorded as such in §2.6-2.8 — real HSM hardware, a production CA, and
multi-board evidence — all of which need procurement or hardware rather than code. Do not
reopen D. If you want to confirm the state yourself before starting anything:

    python verify_workstream_d.py     # ~2 min, 4 checks, all PASS
    python -m pytest -q               # 525 passed / 0 failed
    python -m gateway --check         # ready: true, exit 0

ONE ITEM PER SESSION. This is a hard working rule, not a preference. Open exactly ONE backlog
item, take it all the way to its own close-out, and stop. Do not start the next item in the
same session even if the current one finishes early and there is context left — tell me it is
done and let me open the next one. Do not read ahead into later sections to "prepare", and do
not make a change now because a later item will want it. Every workstream this project has
run (B, C, D) went that way and each one closed cleanly; the sessions that drifted across
scope are the ones that produced the negative results in section 5.

What a single item looks like, end to end:
  1. Read the files above. Propose the item, its cost, and what it would prove. WAIT for me.
  2. On my go, write a committed `*_PLAN.md` in the repo root — numbered sub-tasks in order,
     an explicit gate per sub-task, the known traps, and a stuck-protocol. Plans live in the
     repo, not in chat. Get my approval on the plan before executing it.
  3. Execute the sub-tasks in order. Commit each one locally as it passes its gate. Do not
     re-plan mid-flight; if the plan is wrong, stop and say so.
  4. Close out: a `*_HANDOFF.md`, terse updates to `current_state.md`, `FUTURE_WORK.md`,
     `vlsi/ENG_NOTES.md` and `vlsi/BUGS_FIXED.md`, refresh THIS file, then STOP at the
     sign-off gate. Promote nothing without asking me.

If an item turns out to be much bigger than it looked, split it and do the first half —
that is a good outcome, not a failure. Half an item finished and honestly reported beats two
items left half-wired.

Start by reading the files above and telling me which backlog section you would open first
and why, with its cost and what it would prove. Given the order above that should be 2.2, but
say so if you disagree. Do not change any code until we agree.

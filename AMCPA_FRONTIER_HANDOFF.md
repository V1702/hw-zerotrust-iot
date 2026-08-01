# AM-CPA low-depth frontier — CLOSE-OUT HANDOFF

**Item:** `FUTURE_WORK.md` §3.2 item 1, and with it §2.1.
**Status: DONE 2026-08-01. Measured, not fixed. NOTHING PROMOTED** — which is the intended
terminal state under the batched-deployment policy, not a loose end. There is nothing to
promote here in any case: this item added no flag, no default, no weights.

| | |
|---|---|
| plan | `AMCPA_LOW_DEPTH_FRONTIER_PLAN.md` (commit `501b33c`) |
| result | `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` (commit `275c4e2`) |
| script | `models/robustness/amcpa_low_depth_frontier.py` — READ-ONLY, reruns in 190 s |
| evidence | `models/robustness/reports/amcpa_low_depth_frontier.json` |
| detail | `vlsi/ENG_NOTES.md` → "AM-CPA LOW-DEPTH FRONTIER" |

## Gates, all met

| G | Gate | Evidence |
|---|---|---|
| F-1 | five frozen artefacts md5-identical before **and** after | v1 `9a2f8f4b…` · v5 `ed267812…` · v5 tflite `faf9e423…` · v6 `9379447d…` · v6 tflite `764bee4e…` — verified twice, unchanged |
| F-2 | no eval generator, `verify_*.py`, gate or bar modified | `git status` showed only the new script + report; the doc edits are corrections of prose, not of metrics |
| F-3 | reproduce a published number before believing a new one | v6 d0.10 measured **0.9629** vs published 0.9531/0.965; d0.18 **1.0000**. PASS, asserted in code |
| F-4 | Clopper–Pearson interval on every rate | in the JSON for every depth, both models |
| F-5 | SYNTHETIC labelled everywhere | `data_provenance` + an `honesty` block in the JSON, and in every doc sentence |
| F-6 | no training entry point invoked | script only reads `.h5`; `train_model_v5.py` never called |
| F-7 | nothing promoted, no `setx`, no env var | no flag was added by this item |
| — | regression | `pytest` **525 passed / 0 failed** |

## What changed in the repo

Two new files (script + report), two new docs (plan + result), and **prose corrections in
five files**: `FUTURE_WORK.md` §2.1/§3.2 + the order note, `RED_TEAM_EVALUATION_V6.md` §6.5,
`RESUME_PROMPT.md`, `current_state.md`, `vlsi/ENG_NOTES.md`. No runtime code was touched, so
there is nothing to roll back; deleting the two new files would restore the previous state
exactly, minus the corrections, which you would not want back.

`FRONTEND_DEPLOYMENT_PLAN.md:122` also says "blind at depth ≤ 0.18" and was **left alone
deliberately** — it is talking about **v5**, where the claim is correct and this measurement
confirms it (v5 is flat at its benign floor across the whole grid).

## The one thing to carry forward

**Every AM-CPA figure this project published before 2026-08-01 is single-trace, and the
deployed system votes 3-of-10.** Under that consensus detection is 1.0000 down to depth 0.08
and d50 falls 0.058 → 0.042, while benign FP falls 0.0116 → 0.00008. The rule that comes with
it: a window-level detection number is inadmissible without its window-level FP beside it.

## What is still open, stated plainly

- **Moving** the frontier — `FUTURE_WORK.md` §3.1, the stronger-aux-head retrain. Read §6 of
  the result file first: it argues for aiming at **d0.05–0.08 and at the window rate**, since
  d0.10 is nearly saturated at 0.9629. That is a recommendation about where to aim; **no bar
  was changed and none may be without an explicit, labelled amendment.**
- **`stochastic_markov_glitch` at 0.8567** with 7.33% confidently missed — §3.2 item 2,
  untouched by this work.
- **UNKNOWN routing at 46.67% on novel voltage glitches** — §3.2 item 3. This item narrowed
  it: routing is ~100% on AM-CPA, so the problem is specific to absorbed vectors, not general.
- **Real silicon.** All of this is synthetic; the six real captures contain no AM-CPA.
- **Real key-recovery cost.** The Q4 proxy is an upper bound and errs defender-friendly; it
  must never be cited as evidence that low-depth AM-CPA is impractical.

## Next

**`FUTURE_WORK.md` §4, tasks T1–T6** — triage + oversight dashboard, plan
`TRIAGE_DASHBOARD_PLAN.md`, Step 0 already done. It is unblocked apart from one input owed by
the user: **windows per board per day**, without which the queue rate is a fraction, not a
rate.

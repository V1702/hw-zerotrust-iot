# TRIAGE + OVERSIGHT DASHBOARD — plan for FUTURE_WORK §4

> Opens `FUTURE_WORK.md` §4 (allow / quarantine / block triage + oversight dashboard).
> Posture: **industry** (patent + paper closed at Workstream C). This is fielding work —
> it needs to run, be honest about its limits, and be demonstrable. Not research, not a
> paper deliverable.
>
> **Status: COMPLETE 2026-08-01 — Step 0 and T0–T6 all done. NOTHING PROMOTED.**
> Outcome, gates, drift from this plan and the open input →
> **`TRIAGE_DASHBOARD_HANDOFF.md`**. Per the batched-deployment policy every item
> here closes at "done, not promoted", which is the intended terminal state.
>
> Queue **volume** remains unpinned on purpose: windows-per-board-per-day is not
> known, and the user is pinning it by Cadence simulation and a Nexys A7-50T run.
> `models/robustness/triage_queue_volume.py` turns any cadence into items/day.

---

## 0. Standing invariants — violate none

Carried from `FUTURE_WORK.md` §6, unchanged and not up for renegotiation.

| # | Invariant |
|---|---|
| I1 | **LOCAL ONLY.** Never `git push`. |
| I2 | **Never self-promote.** Promotions are batched at the end of the programme; each item ends at "done, not promoted". |
| I3 | **md5-guard before and after every step** — v1 `9A2F8F4B…`, v5 `ED267812…`/`FAF9E423…`, v6 `9379447D…`/`764BEE4E…`. "exit 0" is not evidence. |
| I4 | **Every change behind a reversible flag**, one-line rollback. |
| I5 | **No benchmark gaming.** No eval-generator edits, no metric redefinition, no loosened bars. |
| I6 | **Label SYNTHETIC vs REAL** in every report. |
| I7 | **No training.** §4 adds no weights and touches no model artifact. If a task seems to need a retrain, it is out of scope — it belongs to §3. |

---

## 1. Step 0 — the queue-rate measurement (DONE 2026-07-31)

§4.3 mandates: *"Measure the queue rate BEFORE building any UI."* Done first, and it
changed the design.

Script `models/robustness/triage_queue_rate.py` (read-only; trains nothing, writes no
model artifact) → evidence `vlsi/reports/triage_queue_rate_probe.json`. Routes every
cohort through the canonical eval path (`evaluate_ood.Predictor` → the real
`InferenceEngine`, v6 h5). All cohorts **SYNTHETIC**. Five frozen md5s verified
identical before and after.

**Validation that the measurement path is sound:** `benign_vripple` at severity 1.0
gives an attack-prediction rate of **0.0994**, reproducing G10's documented VRIPPLE
`fp1.0` of **0.1075** on an independent draw. `known_attacks` scores 0.9963.

### 1.1 Benign queue rate — the number §4.3 asked for

Fraction of benign traffic diverted into the queue, by candidate band. `c` = top-1
confidence, `m` = margin (p1 − p2). B = 8192 / 4096 / 1500 per cohort with
Clopper–Pearson intervals in the JSON (ledger trap P3: a tail rate needs B ≥ 4096).

| band | plain benign | family mixture | VRIPPLE s0.5 | VRIPPLE s1.0 | mixture @ window 10:3 |
|---|---|---|---|---|---|
| c < 0.90 | 0.0096 | 0.1740 | 0.1055 | **0.4133** | 0.2533 |
| c < 0.95 | 0.0159 | 0.2273 | 0.1648 | **0.5369** | 0.4333 |
| c < 0.99 | 0.0492 | 0.3640 | 0.3896 | **0.7839** | 0.8067 |
| m < 0.10 | 0.0000 | 0.0260 | 0.0029 | 0.0415 | 0.0067 |
| **m < 0.20** | **0.0000** | **0.0433** | **0.0073** | **0.0776** | **0.0067** |
| m < 0.50 | 0.0018 | 0.0980 | 0.0305 | 0.1873 | 0.0733 |

**A confidence band fails §4.3's own admissibility test.** §4.3 says: *"If the chosen
band quarantines a few percent of benign traffic the queue is unmanageable and the band
is wrong."* At `c < 0.90` it quarantines **41% of benign traffic under supply ripple** —
an order of magnitude past unmanageable. The queue would be dominated by exactly the
benign supply-noise population that V5 was built to stop false-alarming on. Worse, the
model is *right* about all of them (attack-prediction rate 0.0994); it is merely
un-confident, and a confidence band cannot tell those apart.

**Margin is the admissible axis, and it is the one to key on.** `m < 0.20` costs
**0.00%** of plain benign and **7.8%** of worst-case VRIPPLE at trace level, collapsing
to **0.67%** at the deployed 10:3 window consensus.

### 1.2 What the band actually catches

Quarantine rate / fraction of the *currently-allowed* population caught:

| band | markov_glitch | thermal_ramp | AM-CPA d0.10 | AM-CPA d0.05 |
|---|---|---|---|---|
| c < 0.90 | 0.339 / **0.983** | 0.076 / 1.000 | 0.002 / 0.064 | 0.018 / 0.028 |
| m < 0.20 | 0.249 / **0.722** | 0.057 / 0.744 | 0.000 / **0.000** | 0.001 / 0.002 |
| m < 0.50 | 0.328 / 0.952 | 0.074 / 0.974 | 0.000 / **0.000** | 0.005 / 0.008 |

There is a real prize here: **20.3% of `stochastic_markov_glitch` traces predict an
attack class *below* threshold** and are silently reclassified as benign by
`inference_engine.py:177` today. That is the discarded population §4.1 describes, it is
large, and a margin band recovers most of it.

**And a real limit: the band does nothing for AM-CPA.** Detection there is *entirely*
via the UNKNOWN head (`unknown_rate == attack_pred_rate` exactly, 0.9692 at d0.10) at
~0.999 confidence. Margin-based quarantine catches **0.000** of what AM-CPA currently
leaks. §2.1's low-depth blind spot is untouched by anything in this document.

### 1.3 §4.2's caveat — right conclusion, wrong supporting number

§4.2 says a confidence band cannot filter confident wrongness, and cites
`stochastic_markov_glitch`'s 7.33% missed-at-≥0.5. **That citation does not support the
claim.** Measured:

| cohort | confident-miss rate | caught by c<0.90 | still escaping |
|---|---|---|---|
| markov_glitch | 0.0454 | **0.871** | **0.0059** |
| thermal_ramp | 0.0103 | 1.000 | 0.0000 |
| AM-CPA d0.10 | 0.0308 | 0.064 | 0.0288 |
| **AM-CPA d0.05** | **0.6196** | 0.028 | **0.6020** |

"Confidently missed" was defined at ≥ 0.5, and most of that mass sits between 0.5 and
0.9 — squarely *inside* a c<0.90 band. A confidence band cuts markov's confident-miss
leak from 4.54% to **0.59%**. The claim is still true, but the population that proves it
is **AM-CPA at low depth**, where 62% of traces sit ≥0.5 on `NO_ATTACK` and a c<0.99
band still leaves 55% escaping.

**Action:** `FUTURE_WORK.md` §4.2 must be rewritten to cite AM-CPA d0.05, not markov.
Do not restate the markov number as evidence for the caveat. The caveat survives; its
example does not.

### 1.4 A factual correction to §4.3

§4.3 asserts the queue rate is *"answerable for free from the confidence distributions
already in the `RED_TEAM_EVALUATION_V6.md` artifacts — no new runs."* **It is not.**
`robustness_v6_ood.json` and `robustness_v6_novel_battery.json` persist **aggregates
only** (`mean_confidence`, `prediction_fractions`, per-cohort rates); the `ood_*.npz`
files hold 64-row *feature* samples, not probabilities. No per-trace confidence or
margin array exists anywhere in the repo. A queue rate depends on the distribution near
a threshold, which a mean cannot give. It cost one read-only eval run (~5 min) — cheap,
but not free, and any future estimate needs the same run.

---

## 2. The design that follows from the numbers

1. **Key on margin, not confidence, and not on the `UNKNOWN` label.** §4.3 already said
   "confidence *and* margin"; the measurement says margin must be primary and confidence
   must not gate on its own. Starting operating point: **`m < 0.20`, evaluated at the
   window level under the deployed 10:3 consensus.**
2. **Quarantine at the window level.** Per-trace is 6.5× the queue volume for the same
   band (0.0433 → 0.0067 on the family mixture) and matches `ZT_WINDOW_ALERT=10:3`,
   which is already in force.
3. **Quarantine ≠ block.** Observe + log + flag while still serving. Fail-closed stays a
   per-policy, per-device-class opt-in through the existing `PolicyEngine` /
   `MicroSegmentation`.
4. **Asynchronous, always.** TFLite inference is 1.80 ms (§2.2). No human is in that
   loop; the device gets an immediate automatic decision and adjudication corrects the
   record afterwards.
5. **State the AM-CPA exclusion in the UI itself,** not just in docs. The dashboard must
   not imply the queue is a safety net for low-depth AM-CPA — it catches 0.000 of it.

**Open input the user must supply before a queue rate becomes a rate:** windows per
board per day. Today's real-silicon evidence is 91 windows from 6 captures — a sample,
not a rate. Queue volume = `windows_per_day × 0.0067` at the recommended band; at 1
window/minute that is ~10/day/board, at 1 window/second ~580/day/board. The band is
admissible at the former and not at the latter.

---

## 3. Tasks

Each task ends "done, not promoted". Flags default OFF; unset = today's behaviour exactly.

| # | task | gate |
|---|---|---|
| **T0** | **FIX `system_health` BEFORE building on it — found 2026-08-01 by the pre-§4 doc/data audit.** `gateway/api/routes/dashboard.py:24` hardcodes `_MODEL_META = models/trained/model_metadata.json`, which is **v1's** file, and `_model_accuracy()` returns its `test_accuracy` **0.9981** regardless of `ZT_MODEL_VERSION`. The one model number the dashboard publishes today is therefore the wrong model's, and it bypasses `core/model_registry.describe()` entirely — the module that exists precisely so a half-applied cutover cannot look healthy. Resolve the metadata file from `active_version()` (now that `model_metadata_v6.json` exists), and surface `model_version` / `feature_dim` / `open_set` / the armed guardrails from `describe()` so an operator can see what is actually serving. **Do this first: T5 renders whatever this returns.** | Endpoint reports `model_version: v6` and v6's metrics with `ZT_MODEL_VERSION=v6`; reports v1's with `=v1`; existing tests pass; new test asserts the endpoint tracks the flag rather than a hardcoded path. |
| **T1** | **Triage decision function.** Add a third tier to `InferenceEngine._build_prediction`: `decision ∈ {allow, quarantine, block}` behind `ZT_TRIAGE_BAND="<conf_lo>:<margin_lo>"`. Unset ⇒ `decision` is derived from today's `is_attack` and **no** behaviour changes. `is_attack` keeps its exact current meaning — nothing downstream may change semantics. | `describe()` byte-identical with the flag unset; existing 525 tests pass unchanged; new unit tests for the band arithmetic incl. boundary equality. |
| **T2** | **Window-level aggregation.** Quarantine consensus reusing the `ZT_WINDOW_ALERT` machinery (`core/ai_defense/window_alert.py`), not a parallel implementation. | Window quarantine rate on the probe cohorts reproduces §1.1 within CI. |
| **T3** | **Persistence.** Quarantine queue table in `gateway/db/` (schema.sql + migration): trace features, probs, band, window id, board serial, timestamp, verdict (nullable), adjudicator, verdict timestamp. Storing the **features** is what makes §4.4 possible — without them the queue is not a data source. | Migration applies clean and is reversible; round-trip test. |
| **T4** | **Endpoints.** Queue list / detail / adjudicate on `gateway/api/routes/dashboard.py`, authenticated like the rest. **Absorb** `gateway/api/routes/metrics.py` (§4.6) — do not duplicate it. | Auth enforced (401 unauth'd); `python -m gateway --check` still ready. |
| **T5** | **Dashboard view.** Classifications + allow/quarantine/block counts + the adjudication queue, over the existing `RealtimeFeed` websocket. Must surface the §1.2 AM-CPA exclusion. | Renders against a seeded DB; no new external dependency (CSP/offline-safe). |
| **T6** | **Regression + close-out.** Full suite, gate battery, md5 guard, handoff doc, `FUTURE_WORK.md` updated. | pytest ≥ 525 passed / 0 failed; `verify_v5_gates` 10/10; `verify_g10_pjdl_closure` 12/12; `verify_workstream_d` 4/4; five md5s unchanged. |

**Documentation fixes owed regardless of whether T1–T6 run** (both are recorded errors in
the backlog itself, and both are cheap):
- `FUTURE_WORK.md` §4.2 — recite AM-CPA d0.05, not markov (§1.3). **DONE 2026-07-31.**
- `FUTURE_WORK.md` §4.3 — the queue rate is not free from existing artifacts (§1.4). **DONE.**

**Input still owed by the user before a queue rate is a rate:** windows per board per day.
Today's real-silicon evidence is 91 windows from 6 captures — a sample, not a rate. Queue
volume = `windows_per_day × 0.0067` at the recommended `m<0.20` band under 10:3 consensus.

---

## 4. Traps

| Trap | Rule |
|---|---|
| **Confidence looks like the natural band.** | It is inadmissible: 41% of VRIPPLE-s1.0 benign traffic at c<0.90, on traces the model classifies **correctly**. Margin first, always. |
| **Assuming the queue is a safety net for AM-CPA.** | It catches **0.000**. AM-CPA rides the UNKNOWN head at ~0.999 confidence. Say so in the UI. |
| **Reading "confidently missed ≥0.5" as unreachable.** | 87% of markov's is reachable at c<0.90 (§1.3). The unreachable set is the ≥0.9 set. |
| **Measuring a tail rate on 400 traces.** | Ledger P3: B ≥ 4096 + Clopper–Pearson. |
| **Generating benign families raw at full strength.** | `D.BENIGN_FAMILIES_V5` members called directly are a *stress* cohort, not deployment traffic — it read 28% quarantine before correction. Use `build_feature_pool(..., augment=False)` for the deployment mixture, and eval-only `gen_vripple` for held-out benign. |
| **Using `augment=True` pools as deployment-representative.** | Training augmentation drops `known_attacks` recall 0.9963 → 0.9316. It is a training distribution, not a serving one. |
| **Changing `is_attack` semantics.** | `PolicyEngine`, `MicroSegmentation`, the alerter and the phase-12 verifier all key off it. Add a field; never redefine one. |
| **`predict()` on raw 88-dim features.** | The model is sequence-input `(None,100,88)`. Route through `Predictor`/`InferenceEngine`. |
| **fp16 on v6.** | Never. The aux gate is `sigmoid(50·(a−τ))`; fp16 flips UNKNOWN routing. |

---

## 5. Stuck protocol

1. **If the queue rate is unacceptable at every band** — stop. Do not widen the band to
   make the feature look viable; that is I5. Report the frontier and hand the operating
   point to the user, exactly as V5/V6 did.
2. **If a task needs model retraining** — out of scope (I7). It belongs to §3; record it
   and move on.
3. **If a gate in T6 fails** — do not proceed to the next task. Restore, re-measure, and
   report the failure with its output.
4. **Budget: T1–T6 in one pass.** If T1–T2 land but T3–T5 do not, that is a valid stop —
   the decision function and its measurement are the load-bearing half; the UI is not.
5. **Never promote.** Even if everything is green. Promotion is batched and is the user's.

---

## 6. Rollback

| change | rollback |
|---|---|
| `ZT_TRIAGE_BAND` | unset it (one line) |
| queue tables | migration is reversible; unused when the flag is unset |
| dashboard endpoints | authenticated, additive; no existing route changes |

Nothing in §4 alters a model artifact, a feature contract, or an existing decision path
when the flag is unset.

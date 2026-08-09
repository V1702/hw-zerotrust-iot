# NEXT SESSION — FALSE POSITIVES + ACCURACY (synthetic AND real)

> **EXECUTED AND CLOSED 2026-08-09 → `FP_ACCURACY_RESULT.md`** (plan `e96f0e9`, routes A+B
> `f675890`, route C `0244cf8`, close `6f532cd`). This file is now the **briefing of record for
> a closed item**, not an open instruction — do not re-execute it. Suite 809/0, five md5s
> unchanged, **nothing promoted**. Headline: the FP **rate** was not reduced and is not
> claimable at n=775; false **pages** went 3 → 0 via the new default-OFF `ZT_ALERT_POLICY`; the
> ep2 re-graft beat the acc8 ceiling (0.9981) and was **killed** on AM-6@1.20; and the v6 aux
> head proved **base-independent**, so AM-CPA low-depth coverage is unreachable from any base
> change. ~~**Next in the user's order: the batched deployment.**~~ **STALE — the user re-set the
> order on 2026-08-09 (evening) to six parts: P1 easy sweep → P2 FP + accuracy → P3 dashboard +
> alerts → P4 batched deployment → P5 live traffic again → P6 ESP32. The deployment is now
> FOURTH, behind a second FP session and the alert chain. The live tracker is the table at the
> top of `FUTURE_WORK.md`.**

Written 2026-08-09, at the end of the G1–G5 live-gap closure session (`e3e7049`).
Paste the block in §0 into a fresh session. Everything below it is the briefing that
session must read before it writes a line of code.

---

## 0a. WHERE THIS SITS — user-set ordering, 2026-08-09, BINDING

**1. §7 FP + accuracy (this document) → 2. the batched deployment (`PROMOTION_DECISION.md`
§10) → 3. the live-traffic run AGAIN, on the promoted configuration → 4. ESP32.**
Do not re-plan or reorder it. Steps 2–4 are out of scope for the §7 session.

**THE END GOAL IS AUTONOMOUS OPERATION, and that is why FP comes first.** An unattended
deployment has no human to absorb a false alarm, so the FP rate is the *gating* property of
the whole system, not a metric to polish. Judge every candidate in this session by what an
**unattended** deployment could tolerate — and when a result is only acceptable because a
human is watching the queue, say so in those words. (Live evidence to hold onto: a false
positive currently raises a **CRITICAL** alert that reached **no human** — 5 detections → 5
alert objects → 3 past dedup → **0** delivered, because the websocket sink was `None`. Under
autonomy that arithmetic has to be stated, not inherited.)

## 0. THE PASTE BLOCK

> Work backlog item **§7: reduce the false-positive rate and raise overall accuracy, on BOTH
> synthetic and real traffic.** The end goal this serves is making the whole system run
> **autonomous**, so treat the FP rate as the gating property of an *unattended* deployment,
> not as a metric to polish. This is step 1 of a user-set order — deployment, a second
> live-traffic run and ESP32 come after, and are OUT of this session's scope.
> Read `FP_ACCURACY_NEXT_SESSION_PROMPT.md` first — it is
> the briefing, it names what is already closed, and it lists the traps that will otherwise
> cost you the session. Then read `current_state.md`, `FUTURE_WORK.md`,
> `LIVE_GAPS_CLOSURE_RESULT.md` §4 (the margin/FP pairing) and `V6_AUX_GATE_LEDGER.md`
> (the accuracy ceiling and why the obvious retrain is a closed NO-GO).
>
> Commit a `FP_ACCURACY_PLAN.md` with gates and a stuck-protocol BEFORE executing, then
> execute it in the same session. Order the work cheapest-first: **routing and decision-rung
> changes before anything that touches weights.** Nothing is promoted (no `setx`), no bar,
> band or threshold is re-tuned to manufacture a result (I5), the five `ep2_guard.py` md5s
> must be unchanged at the end, every number is labelled SYNTHETIC or REAL, and the full
> suite is run ALONE with a **773 passed / 0 failed** baseline. Report the frontier you
> measure, not the improvement you hoped for — if FP only falls by giving up AM-CPA or PJDL
> sensitivity, that is the finding, and you say so.
>
> Do NOT start a v7 / base retrain — §3 is CLOSED NO-GO. Do NOT touch ESP32. Stop at the
> sign-off gate and hand me the result.

---

## 1. HONEST ANSWER: was the FP issue closed? **NO.**

It was **measured and characterised. It was never reduced.** No session in this project has
ever attempted to lower the false-positive rate on real silicon. Calling it closed would be
wrong. It was not a *recorded* backlog gap, so the last session's scope was correct as
instructed — but it needs **no additional hardware**, which makes it the next pure-work item
rather than a blocked one.

What is actually known, all committed:

| Regime | FP | Provenance | Source |
|---|---|---|---|
| **LIVE, real board, per-window rung** | **5 / 775 = 0.645 %**, CP95 **[0.210 %, 1.499 %]** | REAL | `LIVE_TRAFFIC_RESULT.md` |
| Live, **10:3 consensus** rung | **0 / 25 captures** | REAL | same |
| Offline v6, domain-matched | 0.94 % (213 windows) / 1.09 % | REAL | §4.8 |
| RAW front-end, real captures | 0.011 | REAL | `v5rs_raw_frontend_done` |
| Synthetic `benign_vripple_s1.0`, triage band | **178 / 2048 = 8.7 %** in band | SYNTHETIC | G1 mode B |
| AM-CPA low-depth battery, benign floor | 1.16 % / trace, 0.008 % / window | SYNTHETIC | `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md` |

**Composition of the five live FPs — this is the lead:** **4 FAULT + 1 DPA**. FAULT is the
dominant real-silicon false class. Three of the five sit at window 0 or 1 (the warm-up /
step region flagged in item 4b), the other two do not.

**What the last session added, and what it forecloses.** All 5 FP windows are the
*lowest-margin* window of their own capture (rank 0/31 each, p = 3.5e-8), and the 5 FP
captures hold the 5 lowest `margin_min` ranks of 25 (p = 1.9e-5). **But the triage band
cannot act on this**: only 1 of 5 is below the 0.20 bound, and as deployed the band reaches
**0** of them because `decide()` short-circuits on `is_attack` *before* the band. So
**"arm the band" is NOT the FP fix** — that route is already measured and closed. Do not
spend the session re-deriving it.

---

## 2. THE CHEAPEST LEAD, AND IT DOES NOT TOUCH WEIGHTS

The live run showed **two alarm paths, only one governed by `ZT_WINDOW_ALERT`**:

- the **10:3 consensus** rung: **0 alerts** over 25 captures — 0 FP;
- the **per-window** alerter: fired on **all five** FPs (4 CRITICAL FAULT, 1 HIGH DPA),
  3 surviving the 60 s `(device_id, attack_type)` dedup.

So on this deployment the 0.645 % is a property of the **per-window rung**, and a rung that
already exists shows 0 FP on the same traffic. Start there: characterise what routing the
per-window alerter through consensus (or a lighter k-of-n) costs in **detection latency and
in recall on the real DPA/attacked captures** — because it will cost something, and a
latency cost is a real cost. Measure it; do not assume it is free, and do not present a
routing change as a model improvement.

Second cheap lead: **3 of 5 FPs are at window 0/1**, the region item (4b) already flagged as
a settling/step artefact with a documented mechanism range (τ 10.2 µs – 44.5 ms). Whether a
principled warm-up exclusion is legitimate or is quietly deleting inconvenient data is a
judgement call — if it is taken, it must be stated as a **deployment policy with its cost
in blind time**, and the FP number must be reported both with and without it.

---

## 3. ACCURACY: THE CEILING IS STRUCTURAL, AND THE OBVIOUS ROUTE IS A CLOSED NO-GO

- v5 8-class accuracy **0.9978** is a **hard ceiling set by the frozen v5 CNN base**. The v6
  aux gate is an OR-gate over it: it can only ever *remove* accuracy, never add. Deployed
  v6 sits at **0.9969**.
- `V6_ACCURACY_PARITY_RESULT.md`: full parity (0.9978 / NO_ATTACK 0.9975, 0 benign fires)
  **is reachable** — row 7, `models/trained/_v6_hn4_t990.h5` — and it **costs AM-CPA
  depth-0.10, dropping to 0.8584 against the user's stated kill floor of 0.90.** Seven rows
  of that table are the frontier; it is not a tuning failure.
- The conclusion recorded there is a **head-class limit**, not a feature collision — the
  latter was tested and falsified (`aux_headclass_limit_closed`).
- **Beating 0.9978 requires a better base = a v7-scale programme, which was SCOPED, COSTED
  and CLOSED NO-GO** (`ee4553e`, `v7_program_closed_nogo`). Compute is ~1.8 h/iteration and
  is *not* the obstacle. **Do not reopen it without new evidence and an explicit user go** —
  and specifically never re-aim a base retrain at AM-CPA d0.05–0.08, which is aux
  head-class, not base.
- `V5_PARETO`: p-e gains **always** cost PJDL sensitivity — same boundary, no 4-axis
  dominator across 31 checkpoints.

**So the accuracy ask is legitimate but frontier-bound.** The session's job is to say
*where on the frontier this deployment should sit*, with all four axes measured, and to
surface the one decision that is genuinely the user's: **row 7 parity vs the 0.90 AM-CPA
floor.** That is a choice, not a bug. Bring it as a choice.

**The one known route ABOVE the ceiling, and it is AUTHORIZED as candidate work.** Item (5),
the **ep2 → v6 re-graft**: `_v5i16b_g3fz_ep2` improves acc8 **0.9978 → 0.9991** and passes
10/10 gates unmodified; it was never adopted, and the graft machinery already exists
(`graft_aux`). **Build it and validate it** — full gauntlet, plus offline replay of the 25
real captures for the FP side — as an **unpromoted candidate**. The user asked for higher
accuracy; costing it on paper alone under-delivers. What stays out of this session is
**promotion**: the candidate is handed over with its four-axis numbers, and adopting it is
part of the batched decision, not this session's call. (Note the ceiling logic: ep2 raises
the *base*, so unlike the row-7 route it is not spending AM-CPA coverage to buy accuracy —
but that must be **measured on all four axes**, not assumed.)

---

## 4. STANDING INVARIANTS (violating any of these invalidates the session)

1. **NOTHING PROMOTED.** No `setx`, no `.env` edit. The three live flags stay exactly
   `ZT_MODEL_VERSION=v6`, `ZT_WINDOW_ALERT=10:3`, `ZT_TRIAGE_UI=1`. Everything else stays
   unset. "Done, not promoted" is the intended terminal state.
2. **I5 — no bar, band, threshold or gate is re-tuned to obtain a result.** Lowering FP by
   moving a threshold and reporting it as accuracy is the exact failure this rule exists for.
3. **No committed number is recomputed.** New measurements are ADDITIONAL evidence.
4. **Five md5s unchanged** — verify with `vlsi/sca/ep2_guard.py` before *and* after.
5. **SYNTHETIC vs REAL on every number.** The two FP populations are not comparable and must
   never be averaged.
6. **Suite run ALONE**, baseline **773 passed / 0 failed**. The two
   `test_single_latency_under_target` tests are wall-clock and fail under concurrent load —
   that is not a regression.

## 5. TRAPS THAT HAVE ALREADY COST SESSIONS

- **Screening a candidate clobbers 6 deployed artifacts.** Use a backup + `EXIT` trap, and
  **never pair `&` with `run_in_background`** — it kills the trap silently.
- **`train_model_v5.py --stage clean` clobbers the deployed v5.** Never time or probe
  through the driver script.
- **Never fp16 the v6 aux gate.**
- **`@lru_cache(maxsize=1)` singletons** (`get_inference_engine`, `get_feature_extractor`,
  `get_identity_manager`): configuration set after first resolution is a **silent no-op**.
  One interpreter per configuration.
- **Live probes: carry the bearer token AND refresh at ~2/3 of the 900 s TTL.** Assert
  `mints == 1`. A 4×200 proves nothing without its 4×401 unauthenticated control.
- **Persist per-window arrays, not reductions** — keeping only `margin_min` cost a whole
  re-score last time.
- **A zero-expected result needs a positive control.** `all([])` is `True`; a gate written
  as `all(v == 200 for v in d.get(k, {}).values())` reports PASS on a crashed run.
- **n = 25 captures, 775 windows, ONE board.** The FP CP95 is [0.21 %, 1.50 %] — wide enough
  that a "halved" FP on the same 775 windows may not be distinguishable from noise. Say so.
  New real captures need **human BTNU presses** (BTNU only — never CPU-RESET) and ~4 arms
  per good capture; if the session wants them, **ask the user**, do not assume.

## 6. OUT OF SCOPE

ESP32 (explicitly deferred by the user until everything else closes) · a v7 / base retrain ·
§2.6 real HSM · §2.8 second board · §2.9 ILA clustering (all hardware or money) · the
batched promotion (`PROMOTION_DECISION.md`) — its gate is met, but it is the user's call and
a separate session.

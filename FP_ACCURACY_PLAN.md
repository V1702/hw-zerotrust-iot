# §7 — FALSE POSITIVES + ACCURACY: THE PLAN

Written **2026-08-09**, before any execution, per the user's instruction. Briefing =
`FP_ACCURACY_NEXT_SESSION_PROMPT.md`. This file is the contract the session is judged against;
the result goes to `FP_ACCURACY_RESULT.md`.

**This is step 1 of the user-set order** (§7 → batched deployment → live traffic again → ESP32).
Steps 2–4 are OUT of scope. **The end goal is AUTONOMOUS operation**, so every candidate is
judged by what an *unattended* deployment could tolerate, and when a result is only acceptable
because a human is watching the queue, this plan says so in those words.

---

## 1. WHAT THIS SESSION IS ALLOWED TO CONCLUDE

The honest framing, fixed **before** any measurement so a disappointing number cannot be
re-narrated afterwards:

> **n = 25 captures / 775 windows / ONE board. The live FP is 5/775 = 0.645 %, CP95
> [0.210 %, 1.499 %]. A candidate that "halves" the per-window FP on those same 775 windows is
> NOT distinguishable from noise inside that interval, and this session will not claim it is.**

Therefore the only *claimable* REAL results available here are:

- a change that takes a count to **structural zero** by construction (e.g. a rung that cannot
  fire on a lone window), stated as **"0 alert-level FPs at a measured cost"**, never as
  "the FP rate fell"; and
- **costs**, which are measurable at n=25 because they are latencies and recalls, not rare-event
  rates.

Anything else is reported as a frontier, not an improvement.

## 2. WHAT IS ALREADY CLOSED — DO NOT RE-DERIVE

| Foreclosed | Evidence |
|---|---|
| **Arming the triage band is not the FP fix.** `decide()` short-circuits on `is_attack` before the band, so it reaches **0 of 5**; only 1 of 5 is even below the 0.20 bound; 0 of 770 benign windows are in-band | `LIVE_GAPS_CLOSURE_RESULT.md` §2.3, `TRIAGE_BAND_LIVE_RESULT.md` |
| **acc8 0.9978 is a structural ceiling of the frozen v5 CNN.** The v6 aux gate is an OR-term: it can only subtract (v6 = 0.9969) | `V6_AUX_GATE_LEDGER.md` §1 |
| **A v7 / base retrain is CLOSED NO-GO** and must not be started | `V7_PROGRAM_PLAN.md`, `v7_program_closed_nogo` |
| **The aux head class — not the loss, not the feature set — is the AM-CPA limit.** Option C was run to completion and killed | `AUX_TAIL_OBJECTIVE_RESULT.md`, ledger §7 |
| **Row-7 parity is reachable and costs AM-CPA d0.10 → 0.8584** vs the user's 0.90 floor | ledger §2.2 row 7, `V6_ACCURACY_PARITY_RESULT.md` |

## 3. THE MECHANISM THIS SESSION ACTS ON — read this before route A

`core/ai_defense/monitoring_pipeline.py:167`:

```python
if prediction["is_attack"] or win:      # <-- consensus is an OR, never a GATE
```

**`ZT_WINDOW_ALERT=10:3` does not suppress anything.** The per-window path alerts on *every*
single-window attack prediction and consensus only ever *adds* a second reason to alert. That is
why the live run recorded `window_alerts_10_3 = 0` **and** five per-window alerts (4 CRITICAL
FAULT + 1 HIGH DPA, 3 past the 60 s dedup) on the same traffic. The two rungs are not
alternatives as deployed — one is a superset of the other.

So the cheapest available change is a **dispatch policy**: require consensus *before* raising an
alert. It touches no weights, no features, no threshold, and no `decide()` verdict — the device
is served identically either way; only *who gets paged* changes.

---

## 4. ROUTE A — ALERT-DISPATCH ROUTING (cheapest; no weights, no re-tuning)

### A0. Faithfulness gate, first, and it is a hard stop

The replay harness must reproduce the live alert stream from the committed per-window arrays in
`models/robustness/reports/margin_window_pairing.json` **before** any counterfactual is believed:

- 775 windows / 25 captures, `NO_ATTACK` 770 / `FAULT` 4 / `DPA` 1;
- **5 per-window alerts created, 3 dispatched, 2 dedup-suppressed** (the 60 s
  `(device_id, attack_type)` key, `alerter.py:155-165`);
- **0** consensus (10:3) alerts.

Any mismatch stops route A and is reported as a finding.

### A1. The candidate policy, and it is not a new threshold

`ZT_ALERT_POLICY` — a new flag, **default OFF = today's behaviour byte-for-byte**:

| value | dispatch rule |
|---|---|
| unset / `any` | `is_attack or win` — **the deployed behaviour, unchanged** |
| `consensus` | dispatch **only** when the sliding window's consensus fires (`win`) |

**I5 compliance:** the consensus rung is used **exactly as already deployed, 10:3**. No rung is
selected, tuned, or invented to obtain a result. A k-of-n frontier may be *reported* as
measurement; choosing a rung is the user's batched call, not this session's.

### A2. What is measured — the FP side (cheap, and mostly already committed)

REAL replay over the 775 windows: alerts dispatched under `any` vs under `consensus`.
The expected `consensus` count is **0**, and that number is **already committed**
(`window_alerts_10_3 = 0`) — so it is a *reproduction*, not the deliverable. Reported as such.

### A3. What is measured — the COST side, and THIS is the deliverable

A gate that never fires is not free. Three costs, each measured, none assumed:

1. **Detection latency.** Windows-to-first-dispatch under each policy on attack cohorts.
   Reported in **windows** and converted to milliseconds at the **HARNESS cadence**
   (44.96 windows/s, `campaign_cadence.json`) — labelled **HARNESS CADENCE, never fielded**.
2. **Recall.** Per-window vs consensus-gated dispatch recall on:
   - **SYNTHETIC** attack cohorts (the 8 known classes + the novel battery);
   - **HYBRID** — SYNTHETIC DPA leakage superimposed on the REAL substrate
     (`real_trace_ood.superimpose_dpa`, the `v5rs_bridge` cohort). Labelled HYBRID, not REAL:
     **the project has no real attacked capture** (item (4), closed NEGATIVE, structural).
3. **The single-trace customer.** A deployment that sees one window per device gets **no page at
   all** under `consensus`. This is stated as an unattended-operation cost in plain words, not
   buried in a table.

### A4. Route A gates

| gate | pass condition |
|---|---|
| A-G1 | faithfulness reproduction exact (A0) |
| A-G2 | flag OFF ⇒ dispatch decisions **identical** to today on all 775 windows, asserted |
| A-G3 | the cost side is measured on ≥2 cohorts with a **positive control** (a cohort where consensus DOES fire), because `all([])` is `True` and a zero-alert result with no control is uninterpretable |
| A-G4 | latency reported in windows AND ms, cadence labelled HARNESS |

---

## 5. ROUTE B — THE WINDOW-0/1 WARM-UP QUESTION (arithmetic only)

3 of the 5 REAL FPs sit at window 0 or 1 — the start-of-campaign **step** confirmed by item
(4b)/R3 (τ bracketed 10.2 µs – 44.5 ms, **mechanism uninstrumented and unclaimed**). The other
two (w15, w30) do not, so **position does not explain the set**.

**This route PRESENTS a policy; it does not adopt one.** Excluding warm-up windows is a
deployment policy with a real cost — blind time at the start of every campaign — and adopting it
to make an inconvenient number smaller is exactly the failure I5 exists to prevent. So:

- report the REAL FP **both with and without** the exclusion, both with CP95;
- state the blind time in windows and in ms at the harness cadence;
- state plainly that it removes at most 3 of 5 and cannot reach the other 2;
- **do not adopt it.** It goes to the user as an option with its cost.

## 6. ROUTE C — THE ep2 → v6 RE-GRAFT (touches weights, therefore LAST)

Authorized as **UNPROMOTED candidate work** by the briefing §3. `_v5i16b_g3fz_ep2` is a
gate-clean v5-lineage base measuring **acc8 0.9991** (vs deployed 0.9978) and passing **10/10 +
PJDL 12/12** unmodified — the one known route *above* the structural ceiling, because it raises
the **base** rather than spending AM-CPA coverage to buy accuracy. **That must be MEASURED on all
four axes, not assumed.**

### C1. Build procedure, and the clobber window is the dangerous part

`build_v6_raw88.py` hardcodes the base as `models/trained/zerotrust_ai_v5.h5` with an md5 assert,
and the deployed v5 is **ep6 + calib T=0.25** — so ep2 must be calibrated the same way to be a
fair base. Sequence, with the clobber window kept to a single step:

1. `ep2_deployed_guard.py backup <dir>` — the **6** artefacts `--stage calib` overwrites.
2. **EXIT trap installed** restoring them. **Never pair `&` with `run_in_background`** — it kills
   the trap silently.
3. `train_model_v5.py --stage calib --ckpt .../_v5i16b_g3fz_ep2.keras --temperature 0.25`.
   **NEVER `--stage clean`** — it overwrites the deployed v5 outright.
4. **Immediately** snapshot the result to a candidate path, then
   `ep2_deployed_guard.py restore <dir>` and `check` ⇒ all six back, md5-verified.
5. Graft on the snapshot via a new `--base` / `--base-md5` argument on `build_v6_raw88.py`
   (**defaults preserve today's behaviour exactly**, asserted). The aux head is **retrained**
   against the new base — a graft is not a file swap.

### C2. The four axes, and the pre-registered KILL

| axis | bar | provenance |
|---|---|---|
| acc8 / NO_ATTACK | ≥ 0.9978 / ≥ 0.9975 | SYNTHETIC |
| **AM-CPA d0.10** | **≥ 0.90 (user kill floor)**; blockers AM-1/2/4a/4b/5 all pass | SYNTHETIC |
| PJDL | no regression vs deployed v6 (1.0000/1.0000) | SYNTHETIC |
| **REAL FP** | offline replay of the 25 committed captures; report vs 5/775 **with CP95 overlap stated** | REAL |

**KILL (pre-registered):** d0.10 < 0.90 **or** any AM-CPA blocker fails ⇒ stop, report the
candidate as **not promotable**, and that is an acceptable and complete outcome.

**Traps that bite here specifically:** never fp16 the aux gate · `deployment_readiness` overwrites
3 **tracked** PNGs (`--plot-prefix`) · one interpreter per configuration (the `@lru_cache(maxsize=1)`
singletons) · benign-tail claims need **B ≥ 4096 + Clopper–Pearson** · `TAU_Q` is not an FP budget.

### C3. Budget and partial delivery

Route C is the expensive one. If it overruns, **A and B are already complete and committed** —
C is then handed over as *built and partially validated*, with exactly which axes were measured
and which were not, stated per axis. Partial is acceptable; a silently unmeasured axis is not.

## 7. ROUTE D — THE FRONTIER, WHICH IS THE ACTUAL DELIVERABLE

A single table, every candidate × four axes, every cell labelled SYNTHETIC / HYBRID / REAL:
deployed v6 · row-7 parity (`_v6_hn4_t990.h5`, committed, cited not recomputed) · ep2-regraft (if
C completes) · and the routing policies from A, which move the *alert* axis only.

**The one decision that is genuinely the user's** — row-7 parity (acc8 0.9978 / NO_ATTACK 0.9975
/ 0 benign fires) **against** AM-CPA d0.10 falling to 0.8584 under a stated 0.90 floor — is
brought as a **choice**, not a bug and not a recommendation dressed as a finding.

**And if FP only falls by giving up AM-CPA or PJDL sensitivity, that is the finding and it is
said in those words.**

---

## 8. STANDING INVARIANTS (violating any one invalidates the session)

1. **NOTHING PROMOTED.** No `setx`, no `.env` edit. Live flags stay exactly `ZT_MODEL_VERSION=v6`,
   `ZT_WINDOW_ALERT=10:3`, `ZT_TRIAGE_UI=1`; everything else unset. New flags default OFF.
2. **I5 — no bar, band, threshold, rung or gate is re-tuned to obtain a result.**
3. **No committed number is recomputed.** New measurements are ADDITIONAL.
4. **Five md5s unchanged** — `vlsi/sca/ep2_guard.py` before **and** after.
5. **SYNTHETIC / HYBRID / REAL on every number.** The populations are never averaged.
6. **Suite run ALONE**, baseline **773 passed / 0 failed**. The two
   `test_single_latency_under_target` tests are wall-clock and fail under concurrent load — that
   is not a regression.
7. **No v7 / base retrain. No ESP32.** Stop at the sign-off gate.

## 9. STUCK PROTOCOL

Applied in order the moment a route stalls; the point is that a stall ends in a *reported
finding*, never in an improvised substitute experiment.

1. **Re-read the mechanism in code** (`file:line`), not in the prose about it. Three of this
   project's worst session-costs were a documented mechanism that the code did not implement.
2. **Demand a positive control.** A zero is uninterpretable without a cohort where the thing
   *does* fire. `all([])` is `True`.
3. **One interpreter per configuration.** If a flag "did nothing", suspect the `lru_cache`
   singleton before suspecting the finding.
4. **Two failed attempts on the same axis ⇒ STOP that axis and write the negative result.** Do
   not open a third variant. A negative result on a named axis is a deliverable here; a
   half-measured third variant is not.
5. **Never re-tune to rescue a route.** If the number only appears by moving a bound, the route
   is closed and the frontier is the finding.
6. **Budget overrun ⇒ deliver what is measured**, per §6.3, with the unmeasured axes named.
7. **Never ask for board time** — this session is offline by construction. New real captures
   need human BTNU presses (BTNU only, never CPU-RESET) at ~4 arms per good capture; if they
   would help, **ask the user**, do not assume.

## 10. GATES — the session is done when every row is filled

| # | gate | pass condition |
|---|---|---|
| 1 | md5s before | ALL FIVE UNCHANGED |
| 2 | A0 faithfulness | exact reproduction of the live alert stream |
| 3 | A flag OFF ⇒ no behaviour change | asserted on all 775 windows |
| 4 | A cost side | latency + recall measured, ≥1 positive control |
| 5 | B | FP reported with **and** without the exclusion, both CP95, not adopted |
| 6 | C | built + four axes, or explicitly partial with axes named; KILL honoured |
| 7 | frontier table | every candidate × 4 axes, every cell provenance-labelled |
| 8 | nothing promoted | no `setx`; new flags default OFF; deployed artefacts md5-identical |
| 9 | suite | **773 passed / 0 failed**, run ALONE (new tests ADDED, none deleted/skipped/xfailed/relaxed) |
| 10 | md5s after | ALL FIVE UNCHANGED |

## 11. SIGN-OFF GATE

Stop here and hand the user: the frontier table, the routing cost, the row-7 choice, the ep2
candidate's status, and what was **not** achieved. **Nothing is promoted. The next step in the
user's order (the batched deployment) is a separate session.**

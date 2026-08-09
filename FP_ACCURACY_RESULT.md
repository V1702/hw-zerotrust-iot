# §7 — FALSE POSITIVES + ACCURACY: RESULT

Executed **2026-08-09**, same day the plan was committed (`FP_ACCURACY_PLAN.md`, `e96f0e9`).
Commits: routes A+B `f675890`, route C `0244cf8`.

**NOTHING PROMOTED. No `setx`, no `.env` edit. Five md5s unchanged before and after. The six
`--stage calib`-clobbered artefacts: 0 of 6 drifted. No committed number recomputed. No bar,
band, threshold or rung re-tuned (I5). SUITE 809 passed / 0 failed, run ALONE** (773 baseline +
**36 ADDED**; none deleted, skipped, xfailed or relaxed).

| route | verdict |
|---|---|
| **A** — consensus as an alert **gate** | **DELIVERED.** All 3 real false pages removed; SYNTHETIC benign campaign pages 13/50 → 0/50; **zero measured campaign-recall cost** on eleven attack cohorts, at +2 to +4 windows of latency. The residual cost is **structural, not statistical** |
| **B** — window-0/1 warm-up exclusion | **PRESENTED, NOT ADOPTED.** FP 0.645 % → 0.276 %, but the CP95s overlap — **not a demonstrated reduction** |
| **C** — the ep2 → v6 re-graft | **BUILT, MEASURED, KILLED.** acc8 **0.9981 breaks the 0.9978 ceiling**; the pre-registered kill fired on AM-6@1.20. **Not promotable as built** |
| **C′** — the structural finding | **The aux head is BIT-IDENTICAL on both bases.** No change of base can move AM-CPA low-depth coverage, ever |

---

## 0. THE HEADLINE, WITH THE HONEST CAVEAT FIRST

**The per-window false-positive RATE was not reduced, and this session does not claim it was.**
At n = 25 captures / 775 windows on one board, the live rate 5/775 = 0.645 % carries CP95
[0.210 %, 1.499 %] — wide enough that no candidate here could have moved it detectably. That was
stated in the plan *before* any measurement, and it still stands.

**What was reduced, structurally rather than statistically, is the number of false PAGES.**
The live run's five false positives produced **3 CRITICAL/HIGH alerts**. Under the new dispatch
policy they produce **0**, and they cannot produce any, because a lone attack window can never
reach a 3-in-10 consensus. That is arithmetic, not a sample.

**And the word "page" is doing work it has not earned yet, so the briefing's arithmetic is
restated rather than inherited: under `any`, those 3 dispatched alerts reached NO HUMAN.**
`alerter.py:146-152` writes to the websocket only `if self._ws is not None`, and it was `None`
all run — so the honest live chain is **5 detections → 5 alert objects → 3 past dedup → 0
delivered**, and each surviving alert became a log line. `consensus` moves the count to **0 at
the dispatch stage**, which is a real change at the stage that will matter; but today's severity
is "3 log lines", not "3 pages". **Wiring a real alert channel is still the batched promotion's
item**, and until it is done the FP cost of an unattended deployment is understated by any
reading that treats dispatch as delivery.

For the **autonomy** goal this is the relevant axis. An unattended deployment is not gated on
whether 5 windows in 775 are misclassified — those windows are hard-blocked either way, and the
device is served identically. It is gated on **how often a human is paged for nothing**, and
that count is what moved.

**And the honest other half:** the same rung that removes every false page also means a real
attack detected on fewer than 3 windows of any 10 raises **no page at all, at any confidence,
forever**. On every attack cohort measured that never happens — but it is a property of the
rung, not a property this deployment has verified against a real attacker, because **the project
still has no real attacked capture** (item (4), closed NEGATIVE for structural reasons).

---

## 1. ROUTE A — THE MECHANISM, AND WHY IT WAS THE CHEAPEST FIX

`core/ai_defense/monitoring_pipeline.py:167`, as deployed:

```python
if prediction["is_attack"] or win:      # consensus is an OR-term, never a GATE
```

**`ZT_WINDOW_ALERT=10:3` could not suppress anything.** It only ever *added* a second reason to
page. That is why the live run recorded `window_alerts_10_3 = 0` **and** five per-window alerts
on the same 775 windows — the two rungs were never alternatives, one was a superset of the other.

`ZT_ALERT_POLICY=consensus` (new, **default OFF**) makes consensus the gate. It touches no
weights, no features, no threshold, and no `decide()` verdict: **under either policy the device
is served exactly the same thing.** Only who gets paged changes. Detection and dispatch are now
separated in the pipeline, and a withheld page increments `alerts_withheld` rather than
vanishing — a gagged system must never be indistinguishable from a quiet one.

### 1.1 The faithfulness gate — PASS, exactly

Before any counterfactual, the replay reproduces what was actually served, from the committed
per-window arrays (`margin_window_pairing.json`) with per-window timestamps reconstructed from
`live_traffic_windows.jsonl`:

| | replay | committed |
|---|---|---|
| windows | 775 | 775 |
| alerts created | **5** | 5 |
| dispatched past dedup | **3** | 3 |
| dedup-suppressed | **2** | 2 |
| consensus (10:3) alerts | **0** | 0 |
| composition | **4 FAULT + 1 DPA** | 4 FAULT + 1 DPA |

The five FP windows and their confidences reproduce exactly: `run15` w0 FAULT 0.8948, `run17`
w15 FAULT 0.5495, `run27` w30 FAULT 0.9433, `run34` w1 FAULT 0.6552, `run38` w0 DPA 0.9314.

*One reconstruction detail, reported rather than hidden:* the second dedup gap comes out at
**35.7 s** against the committed 35.3 s, because intra-capture spacing is reconstructed from
`per_window_ms_mean` rather than stamped per window. Both are far below the 60 s dedup window,
so **no dedup outcome depends on it**; the 27.4 s and 546.5 s gaps reproduce exactly.

### 1.2 The FP side — and it is a REPRODUCTION, not a discovery

| | policy `any` (deployed) | policy `consensus` |
|---|---|---|
| **REAL**, 775 live windows | 5 created / **3 dispatched** | 0 created / **0 dispatched** |
| **SYNTHETIC**, 50 benign 31-window campaigns | **13 / 50 campaigns paged** | **0 / 50**, CP95 [0, 0.0711] |

The REAL zero is **already committed** (`window_alerts_10_3 = 0`) and is labelled a reproduction
everywhere it appears. The SYNTHETIC 13/50 → 0/50 is new, and it is the row with enough n to
separate: a benign per-window detection rate of **0.0084** produces a page on **26 %** of
campaigns under the deployed policy and on **none** under consensus.

### 1.3 The COST side — measured on eleven cohorts, and it is the deliverable

50 campaigns per cohort (25 for the hybrid), 31 windows each = one real capture's length.

| cohort | provenance | per-window detection | recall `any` | recall `consensus` | CP95 | campaigns silenced | added latency (median) |
|---|---|---|---|---|---|---|---|
| SPA / DPA / EM / FAULT / CACHE / COMBINED | SYNTHETIC | 1.0000 | 1.0 | **1.0** | [0.9289, 1.0] | **0** | **+2 windows** |
| TIMING | SYNTHETIC | 0.9981 | 1.0 | **1.0** | [0.9289, 1.0] | **0** | +2 windows |
| AM-CPA depth 0.10 | SYNTHETIC | 0.9645 | 1.0 | **1.0** | [0.9289, 1.0] | **0** | +2 windows |
| **AM-CPA depth 0.05** | SYNTHETIC | **0.3600** | 1.0 | **1.0** | [0.9289, 1.0] | **0** | **+4 windows** |
| `stochastic_markov_glitch` | SYNTHETIC | 0.6839 | 1.0 | **1.0** | [0.9289, 1.0] | **0** | +2 windows |
| **DPA on the REAL substrate** | **HYBRID** | 1.0000 | 1.0 | **1.0** | [0.8628, 1.0] | **0** | +2 windows |
| **NO_ATTACK** (negative control) | SYNTHETIC | 0.0084 | 0.26 | **0.0** | [0, 0.0711] | — | — |

**+2 windows = 44.5 ms; +4 windows = 89.0 ms — at the HARNESS cadence** (44.96 windows/s,
`campaign_cadence.json`). **That is a harness number and is never quotable as a fielded rate.**
For scale: one campaign is 711.6 ms, so the added latency is 6–13 % of a single press.

**Controls, because a zero without one is uninterpretable** (`all([])` is `True`): the positive
control PASSES — consensus does fire, on all eleven attack cohorts. The negative control is the
benign cohort at 0.0.

**Provenance is never averaged.** The HYBRID row is SYNTHETIC DPA leakage superimposed on REAL
silicon (`real_trace_ood.superimpose_dpa`); it is not a real attacked capture, and there is none.

### 1.4 Where the cost actually is — stated as arithmetic, not discovered as a surprise

Every cohort above sits at a per-window detection rate ≥ 0.36, where consensus loses nothing.
The cost lives below that, and two things bound it without inventing an attack cohort:

**Dilution (exact arithmetic on the rung).** With *k* detected windows in a 31-window campaign:
k = 1 or 2 is **structurally silent** — no placement can reach 3-in-10. At k = 3, **placement
decides**: contiguous pages, uniformly scattered (spacing 10.33 > 10) does not. From k = 5
(spacing 6.2) both placements page.

**Sensitivity (DERIVED — Bernoulli(p) through the same rung; independence assumed, which
*understates* consensus because real fires are time-correlated and correlation helps it):**

| per-window detection rate | P(page) `any` | P(page) `consensus` |
|---|---|---|
| 0.01 (≈ the benign rate) | 0.2705 | **0.0000** |
| 0.02 | 0.4707 | 0.0055 |
| 0.05 | 0.7976 | 0.0700 |
| **0.10** | **0.9606** | **0.2920** |
| 0.20 | 0.9990 | 0.8005 |
| 0.30 | 1.0000 | 0.9805 |
| ≥ 0.36 (every cohort above) | 1.0000 | **1.0000** |

**Read the two ends together: the benign population sits at ≈ 0.01 and every measured attack
population sits at ≥ 0.36 — a ~35× separation, with the crossover empty.** That is why the
routing change costs nothing measurable here. It is also exactly why it would cost a great deal
against an attacker who lands in the 0.05–0.20 band, and **no such attacker has been observed on
this system** — which is a statement about the evidence, not about the attacker.

### 1.5 What this costs an UNATTENDED deployment, in plain words

- A **single-window** deployment — one window per device, no campaign — is **completely silent**
  under `consensus`. It raises no alert ever.
- An attacker detected on 1 or 2 windows of any 10 is never paged, **at any confidence**.
- Real campaigns are paged **44–89 ms later** at the harness cadence.
- Against that: **every false page in the live record disappears**, and the FP population is
  ~35× below the detection rate at which consensus starts losing coverage.

**The one thing this session cannot tell you** is what an unattended deployment's *real* attack
traffic looks like, because there is none. Judging by the evidence that exists, the trade is
strongly favourable. Judging by what could exist, it is a policy that a competent low-and-slow
attacker is designed to survive.

---

## 2. ROUTE B — THE WARM-UP QUESTION, PRESENTED AND NOT ADOPTED

Three of the five REAL FPs sit at window 0 or 1 — the start-of-campaign **step** confirmed on a
curve by item (4b)/R3 (bracket 10.2 µs < τ < 44.5 ms; **mechanism uninstrumented and
unclaimed**). The other two sit at w15 and w30.

| | FP | n | rate | CP95 |
|---|---|---|---|---|
| all windows | 5 | 775 | **0.645 %** | [0.21 %, 1.50 %] |
| windows 0–1 excluded | 2 | 725 | **0.276 %** | [0.03 %, 0.99 %] |

**The intervals overlap heavily, so this is NOT a demonstrated reduction in the FP rate.** It
removes 3 of 5 *known* positives and **cannot reach the other two at any drop depth** short of
deleting most of the capture. Cost: **2 blind windows = 44.5 ms per capture** (6.5 % of a
capture) at the harness cadence.

**Not adopted.** Excluding data to make a number smaller is what I5 exists to prevent. It is
handed over as a deployment option with its cost, and the FP is reported both ways.

---

## 3. ROUTE C — THE ep2 → v6 RE-GRAFT

Built with the deployed v6 recipe defaults (TAU_Q 0.980, HID 32, no parity levers, seed 20260720)
on the ep2 base, calibrated identically to the deployed core (`--stage calib --temperature 0.25`).
The clobber window was **one guarded step** — backup → `EXIT` trap → calib → snapshot → restore —
with an assert that the snapshot's md5 differs from the deployed ep6, so a silently no-opped
calib could not have poisoned everything downstream while looking green.

### 3.1 THE STRUCTURAL FINDING — and it outlives the candidate

**The aux head trained on the ep2 base is BIT-IDENTICAL to the one trained on ep6.** `mu`, `sd`,
`w0`, `w1`, `w2` are all `np.array_equal`.

The reason is the architecture, not the seed: **the aux input is `raw88` — the model's own
input** — so the head's training data, objective and calibration never touch the base at all.
With the P1 determinism fix and one seed, the identical head comes out of any base.

**Consequence: no change of base can move AM-CPA low-depth coverage. Not ep2, not a v7, not
ever — while the aux gate reads raw88.** AM-1…AM-5 are identical to deployed *by construction*,
and the measurement confirms it to 4 decimal places. This is stronger than the ledger's
"head-class limit", and it corroborates the **v7 NO-GO on independent grounds**: the largest
motivation for a new base was AM-CPA headroom, and a new base is structurally incapable of
supplying it.

### 3.2 The four axes

| axis | candidate | deployed v6 | v5 ceiling | verdict |
|---|---|---|---|---|
| **acc8** (SYNTHETIC) | **0.9981** | 0.9969 | 0.9978 | **ABOVE the ceiling** |
| NO_ATTACK recall | 0.9900 | 0.9900 | 0.9975 | unchanged |
| benign → UNKNOWN fires | **3** | 3 | 0 | unchanged (identical head) |
| **AM-CPA d0.10** (user kill floor ≥ 0.90) | **0.9570** | 0.9570 | — | **clears** |
| AM-3 stretch d0.05 ≥ 0.20 | 0.3330 | 0.3330 | — | clears |
| AM-5 benign ≤ 0.02 | 0.0059 | 0.0059 | — | clears |
| **AM-6@1.20 ≥ 0.9062** | **0.9014** | 0.9160 | — | **FAIL — the kill** |
| AM-6@0.80 ≥ 0.7637 | 0.9775 | 0.9678 | — | clears |
| PJDL single-trace | **0.98** | **1.0000** | — | small regression |
| PJDL campaign | 1.0000 | 1.0000 | — | unchanged |
| VRIPPLE specificity | 0.9225 | 0.9050 | — | slightly better |
| **REAL FP**, 25 captures | **3 / 775** | **5 / 775** (control) | — | no regression |

**acc8 0.9981 is the headline the user asked for: the accuracy ceiling was the BASE, and a
better base lifts it** — without spending AM-CPA coverage, unlike the row-7 route, because the
gate is base-independent. It is +0.0012 over deployed and +0.0003 over the v5 ceiling.

### 3.3 The REAL axis had a control, and the control validated the backend

The committed 5/775 was served through **tflite**; the candidate exists only as `.h5`. Both were
therefore scored through the **same keras path**, front-end armed identically, band unset, each
engine built explicitly rather than through the `@lru_cache` factory.

**The control reproduced the committed result exactly — 5/775, NO_ATTACK 770 / FAULT 4 / DPA 1 —
so keras and tflite agree** and the control doubles as a faithfulness gate. The candidate gives
**3/775** (2 FAULT + 1 DPA). **Two fewer FPs sits inside both CP95s, so this is reported as NO
REGRESSION, not as an improvement.**

### 3.4 The kill fired, and it is honoured

The plan pre-registered: *d0.10 < 0.90 **or** any AM-CPA blocker fails ⇒ stop, report the
candidate as not promotable.* **AM-6@1.20 measures 0.9014 against a ≥ 0.9062 no-regression
target.** `all_blockers_pass: false`. **Verdict: NOT PROMOTABLE AS BUILT.**

Stated with its size, because the user is owed the magnitude and not just the verdict: the miss
is **0.0048, roughly 0.5 σ at B = 1024**, on a *no-regression* guard whose reference was itself
measured at B = 1024 — and the deployed v6 sits at 0.9160 on the same axis. PJDL single-trace
also fell 1.0000 → 0.98, which is a real regression, small and on the axis the v6 aux gate was
built to close.

**The candidate was NOT re-drawn on another seed.** A bar cleared by re-rolling until the sample
cooperates is exactly the manufacture this session forbids. If the user wants the AM-6 point
re-estimated at higher B, that is a legitimate follow-up and it must be pre-registered as such,
not discovered after a favourable draw.

---

## 4. THE FRONTIER — every candidate, every axis, every provenance

| candidate | acc8 (SYNTH) | AM-CPA d0.10 (SYNTH) | PJDL single (SYNTH) | REAL FP (n=775) | status |
|---|---|---|---|---|---|
| **deployed v6** | 0.9969 | **0.9570** | **1.0000** | 5/775 = 0.645 % | LIVE |
| **row-7 parity** `_v6_hn4_t990.h5` | **0.9978** | **0.8584** ❌ | — | not measured | committed, cited not recomputed |
| **ep2 re-graft** (this session) | **0.9981** | **0.9570** | 0.98 | 3/775 | built, **killed on AM-6@1.20** |
| **`ZT_ALERT_POLICY=consensus`** | *unchanged* | *unchanged* | *unchanged* | *rate unchanged*; **pages 3 → 0** | routing only, default OFF |

**Two things this table says that the session did not set out to find:**

1. **The accuracy/AM-CPA trade is NOT universal.** Row 7 buys +0.0009 acc8 by spending 0.0986 of
   d0.10. The ep2 re-graft buys +0.0012 acc8 and spends **nothing** on d0.10 — because it moves
   the base, and the gate does not read the base. The frontier the ledger describes is a property
   of *aux-head* tuning, not of accuracy-vs-coverage in general.
2. **The routing change is orthogonal to all of it.** It is the only row that improves the
   operator-facing number, and it is the only row that touches no weights.

### 4.1 The decision that is genuinely the user's

**Row-7 parity (acc8 0.9978 / NO_ATTACK 0.9975 / 0 benign fires) against AM-CPA d0.10 falling to
0.8584, under a stated 0.90 floor.** That is a choice, not a bug — and this session's evidence
**weakens the case for taking it**, because the ep2 route now demonstrates more accuracy than row
7 at *zero* AM-CPA cost. Row 7's only remaining advantage is the 0 benign UNKNOWN fires, which
is the 3-traces-in-3200 synthetic polish the ledger already calls "not a real-world defect".

### 4.2 Did FP fall only by giving up AM-CPA or PJDL sensitivity?

**No — and the plan required this to be answered either way.** Route A's page reduction costs
**zero measured campaign recall** on every cohort including AM-CPA at both low depths, with only
a structural exposure below a 0.20 per-window detection rate. Route C leaves AM-CPA d0.10
untouched at 0.9570 (bit-identically), and its only sensitivity loss is **PJDL single-trace
1.0000 → 0.98**, which is not what bought the accuracy — the base did.

---

## 5. GATES

| # | gate | result |
|---|---|---|
| 1 | md5s before | **ALL FIVE UNCHANGED** |
| 2 | A0 faithfulness | **PASS, exactly** — 5/3/2/0, composition and confidences reproduced |
| 3 | flag OFF ⇒ no behaviour change | asserted over the full truth table; `describe()` inert keys; `verify_workstream_d` **4/4, diffs []** |
| 4 | A cost side | 11 cohorts + positive control PASS + negative control 0.0 |
| 5 | B | reported **both ways** with CP95; **not adopted** |
| 6 | C | four axes measured; **kill honoured**; not promotable |
| 7 | frontier table | §4, every cell provenance-labelled |
| 8 | nothing promoted | no `setx`; new flag default OFF; 6 clobbered artefacts **0 of 6 drifted** |
| 9 | suite ALONE | **809 passed / 0 failed** (773 + **36 ADDED**) |
| 10 | md5s after | **ALL FIVE UNCHANGED** |

**A note on the suite, recorded so it is not mistaken for a regression later.** Two earlier runs
showed 1–2 failures in `test_ai_response.py::test_handle_attack_dispatch`, which asserts
`response_time_ms < 100.0` — a **wall-clock** `perf_counter` measurement that hit 242 ms under
load. It is a **third** member of the load-sensitive family the briefing names (alongside the two
`test_single_latency_under_target` tests): it passes in isolation, it **moved between
parameters** across runs, and `response_engine.py` imports neither `alert_policy` nor
`monitoring_pipeline` nor `model_registry`, so this session's changes are **provably not in its
path**. The clean run above is the reported result; the flake is logged, not hidden.

---

## 6. WHAT WAS NOT ACHIEVED

- **The per-window FP RATE was not reduced.** It was never reducible at this n, and the plan said
  so before measuring. Only the **page** count moved.
- **No real attacked capture exists**, so every attack-side number is SYNTHETIC or HYBRID. The
  routing policy's cost against a real adversary is **modelled, not observed**.
- **The ep2 candidate is not promotable as built** — the kill fired on a no-regression guard by
  ~0.5 σ, and PJDL single-trace regressed 1.0000 → 0.98.
- **Route A's structural exposure is untested against anything real**: an attacker detected on
  fewer than 3 windows of 10 is silent, and nothing in this project's evidence base can say how
  likely that is in the field.
- **`ZT_ALERT_POLICY` is unset**, like everything else. Arming it is the batched decision's call.

## 7. SIGN-OFF GATE — the session stops here

Handed to the user:

1. **`ZT_ALERT_POLICY=consensus`** — an unpromoted, default-OFF routing flag that removes every
   false page in the live record at a measured latency cost and no measured recall cost, with its
   structural exposure stated.
2. **The warm-up exclusion** — a deployment option, costed, deliberately not adopted.
3. **The ep2 re-graft candidate** — `models/trained/_v6_ep2_regraft.h5`, four axes measured,
   **acc8 0.9981 above the ceiling**, killed on AM-6@1.20, not promotable as built.
4. **The structural finding** — the aux gate is base-independent, so AM-CPA low-depth coverage is
   unreachable from any base change.
5. **The row-7 choice**, re-framed by (3) and (4).

**Next in the user's order is the BATCHED DEPLOYMENT (`PROMOTION_DECISION.md` §10), which is a
separate session. ESP32 remains out of scope.**

### Evidence

`models/robustness/reports/alert_policy_replay.json` · `.../ep2_regraft_real_replay.json` ·
`.../amcpa_gate_ep2_regraft.json` · `.../deployment_readiness_ep2_regraft.json` ·
`.../pjdl_zeroday_eval_ep2_regraft.json` · `core/ai_defense/alert_policy.py` ·
`models/robustness/alert_policy_replay.py` · `models/robustness/ep2_regraft_real_replay.py` ·
`tests/unit/test_alert_policy.py`.

**Untracked by design** (`.gitignore`, matching the `_v6_auxhead_*.npz` precedent — binary
checkpoints of an unpromoted candidate have no audit value in git, and their measurements are in
the reports above): the candidate `models/trained/_v6_ep2_regraft.h5`, its aux head
`_v6_ep2_regraft_auxhead.npz`, and **`models/trained/_v5_ep2_calib.h5`** — the ep2 base
calibrated at T=0.25, md5 `6fb6f396085f9edfe4ff2450847d3859`, which is **required to reproduce
the candidate** and is regenerated by the guarded calib step in §3.

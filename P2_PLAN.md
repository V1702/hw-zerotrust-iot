# P2 — FALSE POSITIVES + ACCURACY: the campaign plan and the PRE-REGISTRATION

Written 2026-08-10, at the open of P2, **before a single new capture exists**. That ordering is
the point of the document: §3 fixes the candidate list, the test, the corpus and the decision
thresholds while the new traces are still unrecorded. Anything decided after the traces land is
exploratory by construction and is labelled as such in the result.

Position in the binding order (`FUTURE_WORK.md`): **P1 ✅ closed** (`EASY_SWEEP_RESULT.md`,
`ee9beee`). **This is P2, and only P2.** P3–P6 are out of scope.

---

## 1. WHY THIS SESSION CAPTURES INSTEAD OF THINKING HARDER

§7 ran the thinking-harder version and closed honestly (`FP_ACCURACY_RESULT.md`): false **pages**
3 → 0, false-positive **rate** unmoved. It was not short of ideas. It was short of **events**.

The live corpus is **5 false positives in 775 windows = 0.645 % (REAL, 25 captures, one board)**.
Any software candidate is **re-scored on the same captured traces**, so every comparison is
**paired** and the admissible test is **exact McNemar on the discordant windows** — not two
independent proportions. A candidate that removes `b` false positives and adds none has exact
two-sided p = `2 · 0.5^b`:

| FPs removed `b` | 3 | 4 | 5 | **6** | 7 | 8 |
|---|---|---|---|---|---|---|
| exact two-sided p | 0.250 | 0.125 | 0.0625 | **0.031** | **0.016** | 0.008 |

**There are only 5 false positives in the entire corpus.** A perfect intervention that eliminated
every one of them lands at p = 0.0625 and cannot be claimed. That is a property of the corpus, not
of the intervention, and no cleverness substitutes for captures.

---

## 2. THE CAMPAIGN

### 2.1 Sizing — and a correction to the brief's arithmetic

The brief's table sizes the **total** corpus (25 old + new). This plan's **primary** test runs on
the **new captures only** — see §3.4 for why — so the number to fund is **new** captures:

| new captures | new windows | expected new FPs | expected FPs at w0/w1 (≈60 %) | primary test powered? |
|---|---|---|---|---|
| 25 | 775 | 5 | 3 | **no** |
| 50 | 1550 | 10 | 6 | **no** (needs b ≥ 7, §3.5) |
| **75 — THE FLOOR** | 2325 | 15 | 9 | yes, with no margin |
| **100 — THE TARGET** | 3100 | 20 | 12 | yes, with margin for a low draw |

Combined-corpus CP95 on the rate (secondary, §3.4): at 100 new the corpus is 125 captures /
3875 windows / ≈25 FPs ⇒ CP95 ≈ [0.42 %, 0.95 %], against today's [0.210 %, 1.499 %].

### 2.2 Bench cost — stated the way the user is actually funding it

The brief says "~300 BTNU presses". **That conflates arms with presses and overstates the human
cost by ~3×.** The live run measured **yield-per-press = 1.00** (25 presses → 25 admissible
captures), because both failure modes — `SAMPLE_COUNT > 0` at arming, and a FULL persisting
through a settled re-read — are caught **before** the press and cost none.

| | 75 new (floor) | 100 new (target) |
|---|---|---|
| **human BTNU presses** | ~75 | ~100 |
| Vivado arms (≈3–4 per good capture) | ~250–300 | ~300–400 |
| attended bench time (25 captures = 25.6 min measured) | ~1.5–2 h | ~2–2.5 h |

Best split across 4–6 blocks of ~20 arms. **This campaign cannot run unattended** — the design's
FSM ends in `S_DONE: ;`, so every capture needs a human finger.

### 2.3 Instrumentation — what runs, and what must NOT be touched

**Producer:** `vlsi/syn/vivado/v84_ila_livetraffic.tcl`, unchanged except for **one additive
change**: OUTDIR becomes a 6th `-tclargs` parameter, defaulting to today's value so existing
behaviour is byte-identical when the argument is absent.

**OUTDIR for P2 is `reports/p2_fp_runs/` — NOT `reports/live_traffic_runs/`.** This is not
tidiness. `vlsi/reports/live_traffic_runs/` is **tracked** (52 files), and both
`models/robustness/margin_window_pairing.py:105` and `dashboard_payload_probe.py:292` glob
`run*.csv` out of it. Dropping 100 captures in there leaves two pieces of committed evidence one
re-run away from silently changing, and `tests/unit/test_live_gaps_closure.py:141` pins
`n_windows == 775`. Same rule the tcl header already states for `timed_runs` / `repair_runs` /
`factor3_runs`. **Do not "fix" this by pointing OUTDIR back.**

**Scorer:** a new `models/robustness/p2_fp_campaign.py`. It must, in this order:

1. **Faithfulness gate (positive control).** Score the **committed 25** and reproduce them
   exactly: 775 windows, `NO_ATTACK` 770 / `FAULT` 4 / `DPA` 1, `allow` 770 / `block` 5, and every
   capture's `margin_min` / `margin_median` to 6 dp. **A scorer that cannot reproduce the served
   verdicts answers nothing** — if this gate fails, STOP and report it; do not score the new
   corpus with an unvalidated instrument.
2. Score the new corpus through the **same** deployed decision path (v6 / 10:3 / RAW front-end via
   the `ZT_BOARD_SERIAL` registry rung; band and persist UNSET, asserted).
3. **Persist per-window arrays, never reductions** — `w`, `margin`, `confidence`, `class_name`,
   `is_attack`, `decision` for every window. That is the G2 lesson, and `margin_min`-only is what
   made the pairing an open item in the first place.
4. Run the §3 tests and emit `models/robustness/reports/p2_fp_campaign.json` (**new file**;
   nothing tracked is overwritten).

**Not used, deliberately:** `live_traffic_run.py` as the scorer. It keeps reductions (point 3) and
its output JSON is tracked. Serving live is P5's job, not P2's; G2 established at 6 dp that an
offline re-score reproduces the served path exactly, so the FP rate does not need a live socket.

---

## 3. THE PRE-REGISTRATION — fixed before any new trace is looked at

### 3.1 What is being tested, and what is only being described

Of the three leads the brief names, **exactly one is an intervention**. Saying so is part of the
pre-registration: the multiplicity correction covers the interventions, and nothing else gets to
borrow their inferential status.

| | name | kind | test |
|---|---|---|---|
| **C1** | **warm-up exclusion** — drop windows 0 and 1 of every capture (§7 route B) | **intervention, CONFIRMATORY** | exact McNemar, §3.2 |
| **C2** | **ep2 → v6 re-graft**, the artefact already on disk | **intervention, CONFIRMATORY** | exact McNemar, §3.3 |
| **R1** | **margin/FP pairing replication** — is every FP still the lowest-margin window of its capture? | **replication of a closed finding**, not an intervention | exact uniform-null, §3.6; **outside the C-family multiplicity** |
| D1 | **accuracy proper** on REAL silicon | descriptive | §3.7 — no significance test, and the reason is itself the finding |
| D2 | **clustering + composition** — capture-level rate, FP position, per-block yield | descriptive | §3.8 |

### 3.2 C1 — warm-up exclusion

**Intervention.** The deployed path emits a verdict for all 31 windows of a capture. C1 emits none
for windows 0 and 1. It does not reclassify anything: it **removes** windows.

**Pairing, stated explicitly because "no verdict" is not a class.** For every window in the new
corpus, the pair is (deployed verdict, C1 verdict):

- deployed = FP, C1 = *no verdict* → **discordant, counts toward `b`** (the alert does not fire).
- deployed = correct `NO_ATTACK`, C1 = *no verdict* → concordant-benign; not a discordant pair, but
  it **is** the cost, and it is reported as blind time (§3.9), not hidden.
- C1 can **never add** an FP. So `a = 0` by construction, and the exact two-sided p reduces to
  `2 · 0.5^b` (capped at 1). This one-sidedness by construction is declared **now**, not discovered
  later.

**Prediction being tested:** `b` = the number of new FPs landing at window 0 or 1.

### 3.3 C2 — the ep2 → v6 re-graft

**This is NOT a promotion candidate and this test cannot make it one.** It was built, measured and
**KILLED** on the pre-registered AM-6@1.20 bar (0.9014 vs ≥ 0.9062) in §7. Its artefacts are kept
untracked on disk by the P1/E6 ruling. It is tested here for one reason: **it is the only
weight-level candidate that exists, and re-scoring an artefact already on disk costs zero
captures.** On the committed 25 it gave 3/775 against the deployed control's 5/775 — two fewer,
inside both CP95s, i.e. *no regression, not an improvement*. At n = 100 that becomes answerable.

**No second seed is drawn.** Re-rolling until a bar clears is the manufacture this project
forbids; the brief permits a second seed only if the user asks, and the user has not.

**Pairing:** a different model can both remove and add, so both `a` and `b` are live. Exact
two-sided McNemar (binomial on `b` out of `a+b` at p = 0.5).

### 3.4 The corpus each test runs on — primary is NEW-ONLY

C1 was **derived from** the old 5 FPs (3 of 5 sat at w0/w1; that is what motivated it). Testing it
on the data that generated it is partially circular.

- **PRIMARY: new captures only.** This is the confirmatory number, and it is the one the gate in
  §6 refers to.
- **SECONDARY: combined 125-capture corpus.** Reported alongside, labelled secondary, and it never
  overrides the primary.
- **Never pooled with anything SYNTHETIC or HYBRID.** The new captures are **REAL**. `CANONICAL_SIX`
  is untouched; no committed number is recomputed.

### 3.5 Multiplicity — the correction, and the `b` it implies

Two confirmatory interventions (C1, C2) ⇒ **Bonferroni, α = 0.05 / 2 = 0.025 per test**.

`2 · 0.5^b ≤ 0.025` ⇒ `b ≥ 7` (b = 7 gives 0.0156 ✓; b = 6 gives 0.031 ✗).

**The bar for a claimed reduction in this session is therefore b ≥ 7, not b ≥ 6.** It is stated
here, before the data, precisely so it cannot be relaxed to 6 afterwards when b comes back 6.

R1 (§3.6) is a replication of an already-closed finding and tests no intervention; it is reported
with its own exact p, **outside** this family, and labelled that way.

### 3.6 R1 — the margin/FP pairing replication

G2 found **5 of 5** FP windows were the lowest-margin window (rank 0 of 31) of their own capture,
`p = 3.5e-8`. Pre-registered here: the same statistic on the new corpus, exact under the uniform
null (`P(rank 0) = 1/31` per FP, independent across captures). No threshold is tuned and no band is
armed — this is a measurement of an existing quantity.

### 3.7 D1 — accuracy proper, and why it gets no significance test

Two foreclosures bind and are **not** re-derived: acc8 = 0.9978 is a structural ceiling of the
frozen v5 CNN (v6 = 0.9969; the aux gate is an OR-term and can only subtract), and the v6 aux head
is **base-independent** (`mu`/`sd`/`w0`/`w1`/`w2` `array_equal`, input is `raw88`), so **no change
of base can move AM-CPA low-depth coverage**.

What remains sayable about accuracy **on REAL silicon** is therefore bounded by the corpus, not by
the model: the board has exactly three inputs, so **no attacked REAL capture can exist without
re-synthesis, which is forbidden**. On REAL data "accuracy" collapses to **benign specificity**,
which is `1 − FP rate` — the same number C1 tests. Recall lives only on SYNTHETIC/HYBRID cohorts
and is not moved by anything this session does.

**That is the honest answer to "can anything be said about accuracy without a base change", and it
is a finding, not a dodge.** D1 states it with the arithmetic and reports the new specificity with
its CP95. No test, because there is no second arm to test against.

### 3.8 D2 — clustering and composition

**The windows are not independent.** 31 windows from one capture are one press, one arming, one
thermal state. Reporting a window-level CP95 as if 3100 windows were 3100 independent trials
overstates n, and 3 of today's 5 FPs sitting at w0/w1 is direct evidence of within-capture
structure.

So the result reports, always together:

- **capture-level rate** — captures with ≥ 1 FP / total captures, with its own CP95;
- **window-level rate** with CP95, explicitly annotated as clustering-naive;
- the FP **position** histogram and **class composition** (today: 4 FAULT + 1 DPA);
- per-block arming yield, since the last run degraded 11/40 → 8/20 → 2/20 → 4/20.

### 3.9 The cost side, pre-registered so it is reported whatever the p comes back

C1 buys its reduction by going blind. Reported regardless of significance: **2 windows ≈ 44.5 ms
of blind time per capture, at the start of every campaign** — and §7 already measured that a
detection needs k ≥ 3 windows to page under consensus, so blinding the first two is not free in a
world where an attack can start at window 0. **Judged for an unattended deployment**, per the end
goal: a human absorbs a missed first 44.5 ms, an autonomous system does not.

---

## 4. GATES

| | gate | pass condition | if it fails |
|---|---|---|---|
| **G-A** | operator at the board | user confirms **before** any arming | do not start; report and stop |
| **G-B** | plan committed | `P2_PLAN.md` in git before the first capture | commit it |
| **G-C** | corpus floor | **≥ 75 new admissible captures** | §7 stuck-protocol — report the corpus obtained and name the untestable candidates. **Do NOT silently fall back to analysing 25** |
| **G-D** | census, unrelaxed | every capture 2048 rows / 2048 strobes / **1024/1024** | reject the capture; never relax the bar |
| **G-E** | faithfulness | scorer reproduces the committed 25 exactly (§2.3 step 1) | STOP; the instrument is unvalidated |
| **G-F** | no drift | `git status` clean for `vlsi/reports/live_traffic_runs/`, `timed_runs/`, `repair_runs/`, `factor3_runs/`; tracked report JSONs unmodified | restore from backup, find the writer |
| **G-G** | md5s | five `ep2_guard.py` md5s **unchanged**; **0 of 6** deployed artefacts drifted | restore from backup; investigate before continuing |
| **G-H** | suite | **823 passed / 0 failed**, run **ALONE** | see the trap in §5 before believing a red |
| **G-I** | nothing promoted | no `setx`; every arming process-scoped | revert |

---

## 5. TRAPS — every one of these has already cost a session

**Board / capture**

- **BTNU press ONLY. NEVER CPU-RESET.** Reset aborts the campaign and still reads back "clean"
  with zero encryptions (4/8 vs 0/8). **Validate by strobe count**, never by the readback looking
  sane.
- One press = 2048 encryptions ≈ 711.6 ms, then the design is **inert** (`S_DONE: ;`).
- **A corrupted ILA readback is recoverable — NEVER reprogram the board to recover one.** The
  salvage ladder is S1 retry ×3 → S2 relink → S3 500 kHz → S4 reprogram-as-last-resort
  (item 4c, 3/3). `program_hw_devices` has exactly one legitimate call site.
- `SAMPLE_COUNT > 0` at arming ⇒ arithmetically doomed to 1024/1023. **Skip before the press.**
- A first-poll `FULL` **must** be re-read after a settle — a real FULL cannot survive a reprogram.
- Instrument names: the property is `STATUS.CORE_STATUS` (bare `CORE_STATUS` does not exist);
  `STATUS.SAMPLE_COUNT` is **frozen** between refreshes ⇒ `CORE_REFRESH_RATE_MS 10` before arming.
- Vivado's `-log` / `-journal` must come **BEFORE** `-tclargs`, or they land in `argv`.
- First `get_hw_targets` after a cold `connect_hw_server` returns **empty** — retry before
  declaring the board absent. JTAG serial **`210292B578F2A`**.
- Start each block at a **disjoint index** (G3). The tcl auto-advances past the highest logged run;
  confirm that path actually fires, and run `duplicate_run_numbers()` over the log in the result.
- Expect **yield degradation across blocks**. Budget arms accordingly; presses are not the loss.
- **No attack stimulus is possible** — three inputs, re-synthesis forbidden. This is a **benign**
  campaign. (And `v84` drops 3 of 7 UART frame bytes, which is why re-synthesis stays forbidden.)

**Repo / evidence**

- **New OUTDIR, new report JSON** (§2.3). Committed evidence must not move.
- Screening a model candidate **CLOBBERS six deployed artefacts** — back up with an **EXIT trap**,
  and **never pair `&` with `run_in_background`** (it kills the trap silently).
- `train_model_v5.py --stage clean` **overwrites the deployed v5 outright**. Never time or probe
  through the driver script.
- **Label every number SYNTHETIC / HYBRID / REAL.** Never average across provenance.

**Suite**

- Run it **ALONE**. Five wall-clock tests carry the `wallclock` marker; **deselecting them leaves
  those bars UNMEASURED, not passing**.
- `test_handle_attack_dispatch[COMBINED]` failed 2 of 3 full runs on a quiet host and passes in
  0.08 s alone. **If exactly that one is red, re-run before believing it — and do not relax the
  assertion.**

**Inference**

- **No bar, band or threshold is re-tuned to manufacture a result. If a result needs a bar moved,
  that is the finding.**
- The `b ≥ 7` bar in §3.5 is fixed. It does not become 6 because the data came back 6.
- Do not screen candidates beyond C1 and C2. Adding a third after seeing the traces is p-hacking,
  and if it happens anyway it is reported as **exploratory** with the multiplicity restated.

---

## 6. THE GATE FOR CALLING P2 DONE

`P2_FP_ACCURACY_RESULT.md`, stating:

1. the **new n** — new admissible captures, new windows, and the block-by-block yield;
2. the **new interval** — window-level CP95 **and** capture-level rate (§3.8), primary on the new
   corpus, secondary combined;
3. the **paired exact McNemar outcome for C1 and C2**, each with its `a`, `b`, exact p, and the
   §3.5 Bonferroni bar — **including a candidate that failed to reach significance, which is a
   real result and is reported as one, not buried**;
4. R1's replication and D1/D2 as described;
5. C1's cost (§3.9) whatever its p;
6. suite **green ALONE**, five md5s **unchanged**, **0 of 6** drifted, **nothing promoted**.

Then tick P2 in **`FUTURE_WORK.md` and `current_state.md`**, and **stop**. One part per session.

---

## 7. STUCK-PROTOCOL

- **Fewer than 75 new admissible captures** (board misbehaves, user out of time): **say so
  plainly.** Report the corpus actually obtained, state which candidates are untestable at that n,
  and do **not** silently analyse 25 as if that were the plan. A short corpus honestly reported is
  a result; a claim drawn from it is not.
- **G-E faithfulness gate fails:** stop. Do not score the new corpus with an unvalidated scorer.
  Diagnose against G2's committed arrays, which are the reference.
- **`b` comes back 6:** report `p = 0.031` against the pre-registered α = 0.025 bar as **not
  significant under the correction**, and note that it would clear a single-candidate bar. Do not
  drop C2 after the fact to buy the threshold — that is the same manufacture, wearing a hat.
- **A deployed artefact drifts (G-G):** restore from backup, then find the writer before doing
  anything else.
- **Anything genuinely hard:** ask the advisor.

---

## 8. KICKOFF

> Read `P2_PLAN.md`. Confirm the operator is at the board (**G-A**), then run the campaign in
> blocks of ~20 arms into **`reports/p2_fp_runs/`** — never `live_traffic_runs/`. Target **100 new
> admissible captures, floor 75**. Census every capture at **1024/1024**, unrelaxed. Then score
> with `models/robustness/p2_fp_campaign.py` (faithfulness gate first), run the **pre-registered**
> tests in §3 and nothing else, and write `P2_FP_ACCURACY_RESULT.md`. Suite ALONE, md5s unchanged,
> **nothing promoted**.

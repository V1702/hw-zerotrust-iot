# P2b — THE WARM-UP EXCLUSION, BUILT

**Closed 2026-08-10.** Plan `P2B_PLAN.md` (commit `fef490d`, committed before any code).
Inserted between P2 and P3 on the user's authority. **P3 is next.**

P2 *proved* C1 and did not build it. This session builds it. **Nothing here re-tests C1 and
no p-value is computed.**

**Nothing is promoted.** No `setx`. The flag ships **DEFAULT OFF**. Deployment is batched at
P4; "done, not promoted" is the intended terminal state.

---

## 1. Headline

| | value |
|---|---|
| flag | **`ZT_WARMUP_EXCLUDE`** — count of leading windows per capture to withhold |
| default | **UNSET = OFF**, and OFF is byte-identical to pre-P2b behaviour (test-pinned) |
| evidenced value | **2** (C1). Any other count is an **UNMEASURED VARIANT** and the re-score refuses it |
| acts | **after inference**, withholding the *verdict*; **absent** from the consensus deque, not benign |
| cost, visible at runtime | **45.9 ms/capture** blind, in the arm log, the per-device stats and `describe()` |
| re-score, 94 REAL captures | **14 → 2 exactly**, all 10 identity checks PASS — an *implementation* check |
| suite, ALONE, flag OFF | **862 passed / 0 failed** (823 + 39 added) |
| suite, ALONE, flag **ON** | **862 passed / 0 failed** — **not the ninth suite-breaker** |
| md5 guard | 5 of 5 unchanged; **0 of 6** deployed artefacts drifted |

**The one-line finding:** C1 reproduces exactly as built, down to the identity of all 14
windows — but the honest deliverable of this session is not the reproduction, it is that the
blind window it creates is now **loud instead of silent**, which is the only form in which an
unattended deployment can accept it.

---

## 2. The flag, and where the exclusion acts

### 2.1 Name and contract

```
ZT_WARMUP_EXCLUDE=2      # withhold adjudication of the first 2 windows of each capture
ZT_WARMUP_EXCLUDE=       # <-- UNSET IS THE DEFAULT AND THE ROLLBACK
```

`core/ai_defense/warmup_exclude.py`, following the `ZT_WINDOW_ALERT` / `ZT_TRIAGE_BAND`
contract exactly: `parse_warmup_exclude()` **raises** on a malformed value rather than
silently degrading, and `warmup_exclude_status()` is the one non-raising view, because a
readiness report must be able to *report* a broken configuration instead of dying on it.

`0` and negative counts are rejected: an armed exclusion that excludes nothing is the
"configured but silently inert" failure this project has already paid for. `>= 31` is
rejected because it would blind an entire capture.

`ZT_WARMUP_SKIP` was the obvious name and is **rejected — nothing is skipped.** See §2.2.

**The count is a tuning surface, so it is fenced.** C1 was selected *and* tested on the same
94-capture corpus, so **n = 2 is the only value with evidence**. `is_evidenced()` has exactly
one definition, and it is consulted in three places: the arm-time log warns loudly on any
other value, `describe()` carries `warmup_exclude_is_evidenced` plus an explicit
`UNMEASURED VARIANT` warning, and the offline re-score **hard-refuses to score n ≠ 2**
(exit 2, test-pinned).

### 2.2 It suppresses AFTER inference — it never drops before

Inference is **1.8 ms/window**, free at this cadence. A withheld window is **still inferred
and still recorded**: `is_attack` is forced `False`, `decision` is forced `allow`, and the raw
verdict is kept alongside as `adjudicated: False` + `withheld_is_attack: True`.

Dropping before inference would have been cheaper and would have destroyed the evidence.
**Judged for an unattended deployment that is the whole argument**: there is no human to
absorb a false alarm and equally none to notice a blind spot, so the blind window must be
able to say what it saw. In the re-score, that choice is what makes the sentence "12 of the
188 blinded windows would have fired, all DPA, all at w0" sayable at all.

Consumer check, read rather than assumed: `alerter.py:107` keys on `class_name`, but it is
only reached when `dispatch` is true, which requires `is_attack or window_alert`. Forcing
`is_attack=False` and keeping the window out of the deque means the alerter never sees a
withheld window. `PolicyEngine`, `MicroSegmentation` and the phase-12 verifier all key on
`is_attack`.

---

## 3. The consensus counter sees a withheld window as ABSENT, not benign

The brief is right that these are not the same thing, and the choice is taken explicitly:

- **benign-filled** would *assert* a benign adjudication that was never made;
- **absent** says only "no verdict was formed", which is the truth.

**Under the deployed 10:3 rung the two are behaviourally identical, and that is provable
rather than assumed.** The threshold is an **absolute count** (`sum(deque) >= threshold`),
fake-benign entries never contribute to it, and once more than `size - n` real windows have
been served the fakes have been evicted — so the attack count in the deque is the same at
every step, for every input. They diverge only under a **fractional** rule (e.g. "≥ 30 % of
the window"), where two fake benign entries would dilute the denominator.

So **absent costs nothing today and is the honest semantics**, which is why it was chosen.

**That choice is what forced the implementation into the engine.**
`InferenceEngine._build_prediction` calls `_update_window()` / `_update_quarantine_window()`,
so by the time `MonitoringPipeline` sees a prediction the deque has *already* been appended
to — pipeline-level suppression cannot produce "absent", only "benign". Hence
`InferenceEngine.predict(features, adjudicate=True)`; `adjudicate=False` skips both deque
updates. A test pins that three consecutive withheld attack windows leave `len(_window) == 0`.

---

## 4. The k ≥ 3 interaction, stated as a hole and not softened

Under the deployed 10:3 consensus a detection needs **k ≥ 3** attack windows to page. With
windows 0–1 withheld:

| case | consequence |
|---|---|
| attack starts at w0 and **persists** | pages at **w4 instead of w2** — a **delay of 2 windows = 45.9 ms**, not a loss |
| attack is **exactly 3 windows long, starting at w0** | contributes **1** counted window and **never pages at all**. This is a real hole |
| attack starts at w2 or later | **unaffected** |
| per-window rung (policy `any`) | fires from w2 onward as before; w0/w1 detections are withheld and **counted** (§5) |

An attack timed to power-up is precisely the one this trade gives up, and power-up is not an
arbitrary moment for an attacker to choose. **This cost is not offset by the FP reduction —
it is paid for by it**, and the adoption decision belongs to the user at P4.

For the record, the corresponding *risk* on the benign side is the 12 window-0 DPA misfires
this deletes. On real silicon those never paged either (the 10:3 rung absorbed them), so what
C1 actually buys today is **headroom, not a reduction in alarms** — the same reading P2 gave.

---

## 5. The blind window is VISIBLE at runtime, not only in this document

An operator must be able to tell that the first 45.9 ms of a capture was not adjudicated.
Unattended, a silent blind window is worse than a false positive.

| surface | what it shows |
|---|---|
| arm-time log (**WARNING**) | the count, the blind ms/capture, and `INERT until capture boundaries are signalled` |
| per-capture log (INFO) | boundary signalled, and how many windows are being withheld |
| **withheld-detection log (WARNING)** | *the page that did not happen* — class and confidence of a blinded window whose raw verdict was an attack: `WARM-UP BLIND WINDOW: a detection was WITHHELD, not cleared` |
| `get_device_stats()` | `warmup_blinded`, `warmup_suppressed_detections`, `warmup_captures_seen`, plus `warmup_exclude_windows` and `warmup_blind_ms_per_capture` as configuration |
| `get_device_stats()` (armed, never signalled) | `warmup_warning: ARMED BUT NO CAPTURE BOUNDARY HAS BEEN SIGNALLED` |
| `core.model_registry.describe()` | `warmup_exclude_status()` merged alongside the other five flags, so a half-applied cutover cannot look healthy |
| the time-series store | a withheld window is written with its **raw** class (`DPA` at w0), so it is tagged **`adjudicated=false`** — without that, a later query could not tell it from a real detection. Added only on a withheld window, so the default path is unchanged. Inert today (the deployed config has `influx_client=None` and falls back to the in-memory list), so it misleads nobody now; it is fixed because it *would* the moment a store is wired |

In the 94-capture re-score these read `warmup_blinded: 188`, `warmup_captures_seen: 94`,
`warmup_suppressed_detections: 12` — i.e. the runtime counters *independently* report the
same b = 12 the analysis does, and that agreement is one of the ten gate checks.

---

## 6. The capture boundary — and the §4.8 hazard it would otherwise recreate

Warm-up is a **capture** phenomenon: one BTNU press = one power-up transient = 31 windows.
`MonitoringPipeline` is a per-device *stream* and had no boundary notion, so
**`begin_capture(device_id)`** was added.

**Trap A — the flag acts ONLY after a boundary is signalled.** Armed-but-no-boundary is
inert. This is both physically correct (without a capture there is no warm-up to key on) and
the reason the flag did not become the ninth suite-breaker: every pre-P2b caller feeds traces
without signalling, and blinding the head of such a stream would have failed those tests.
**The ON suite is 862/0 (§8).**

**Trap B — but inert-without-a-producer is exactly §4.8's `enqueue()` defect**, which cost
this project a run once already. Three mitigations, all landed in this session:

1. **the production feeder signals** — `live_traffic_run.score_capture()` calls
   `begin_capture()` **unconditionally** (harmless when the flag is unset: it resets a counter
   nothing reads). Signalling only when armed is how a flag ends up armed in production with
   no producer;
2. **a test pins that the feeder calls it** — `test_the_production_feeder_signals_the_boundary`;
3. **`warmup_captures_seen` makes never-signalled visible** — 0 while armed means nobody is
   signalling, reported with an explicit warning rather than left to be inferred.

A fourth defect was found and fixed while wiring it: `tap_predictions()` wrapped `predict`
with a **positional-only** signature, so the recorder would have raised on
`adjudicate=False` — and a tap that silently dropped the kwarg would have made a withheld
window look adjudicated in the evidence file. It now forwards `*args, **kwargs`, pinned by
`test_the_prediction_tap_forwards_the_adjudicate_kwarg`.

---

## 7. The re-score: an IMPLEMENTATION check, reproducing 14 → 2

`python models/robustness/p2b_warmup_rescore.py` →
`models/robustness/reports/p2b_warmup_rescore.json`. **94 REAL, BENIGN-ONLY captures**, one
board (Nexys A7-50T, JTAG `210292B578F2A`), `vlsi/reports/p2_fp_runs/`. Never pooled with
SYNTHETIC or HYBRID. Band and persist asserted unset; `ZT_WARMUP_EXCLUDE` asserted unset in
the environment so the control arm cannot be silently armed.

**No p-value is computed and none is implied.** C1's significance was established in P2
against a bar fixed before the corpus existed. The single question here is whether the flag
*is* C1.

```
OFF: 14 FP / 2914 windows
ON : 2 FP / 2726 adjudicated (188 withheld, 12 of them would have fired)
gate PASS
```

**A count match was not accepted as a pass** — a count of 2 could coincide, an identity
cannot. All ten checks:

| | check | got |
|---|---|---|
| ✅ | OFF reproduces the committed window count | 2914 |
| ✅ | OFF reproduces the committed FP count | **14** |
| ✅ | ON adjudicates 2726 windows (188 withheld) | 2726 |
| ✅ | ON leaves exactly 2 surviving FPs | **2** |
| ✅ | ON withholds exactly b = 12 would-have-been FPs | 12 |
| ✅ | every withheld detection is at **w = 0** | `[0]` |
| ✅ | every withheld detection is class **DPA** | `['DPA']` |
| ✅ | the survivors are **identically** `run186` w29 / `run49` w16, both FAULT | matched |
| ✅ | **a = 0** — the exclusion created no NEW false positive (asserted, not assumed) | `[]` |
| ✅ | the runtime counters make the blind window visible | 188 / 94 / 12 |

The survivors' margins come back **0.125333** and **0.676418** against P2's published 0.125
and 0.676. This is C1, not something adjacent to it.

---

## 8. Suite, guards, promotion

| gate | result |
|---|---|
| suite ALONE, flag **OFF** | **862 passed / 0 failed** (823 baseline + **39 ADDED**), no wall-clock red |
| suite ALONE, flag **ON** (`ZT_WARMUP_EXCLUDE=2`) | **862 passed / 0 failed** |
| five `ep2_guard.py` md5s | **ALL FIVE UNCHANGED** |
| six deployed v5 artefacts | **0 of 6 drifted** |
| promoted | **nothing** — no `setx`, no bar/band/threshold moved, band and persist left unset |

Both suites were run **alone**. The flag ON is the gate the brief demanded: 8 of 10
previously-unset flags break the suite when turned on, and this one does not.

---

## 9. Accuracy — CLOSED, with nothing to apply. This is a finding, not a dodge

The question keeps being re-asked, so here it is with its evidence, one place:

1. **`acc8 = 0.9978` is a structural ceiling of the frozen v5 CNN.** The v6 aux gate is an
   **OR-term and can only subtract** (v6 = 0.9969). Lifting it needs a new base = the v7
   programme, **CLOSED NO-GO 2026-08-08** (`V7_PROGRAM_PLAN.md`).
2. **The v6 aux head is BASE-INDEPENDENT** — `mu`/`sd`/`w0`/`w1`/`w2` are `array_equal`
   across bases because its input is `raw88`, the model's own input. Therefore **no change of
   base can move AM-CPA low-depth coverage. Not ep2, not a v7, ever.** This is stronger than
   the ledger's head-class limit and corroborates the v7 NO-GO on independent grounds.
3. **No attacked REAL capture can exist.** The committed `v84_fpga_top` has exactly three
   inputs (oscillator, CPU_RESETN, BTNU) and re-synthesis is forbidden, so no stimulus can
   enter the design (`ATTACKED_CAPTURE_RESULT.md`, CLOSED NEGATIVE). On REAL data "accuracy"
   therefore **collapses to benign specificity = 1 − FP rate** — the same quantity C1 acts
   on, under another name. P2 measured it at **0.99520 [0.99195, 0.99737]** on 2914 REAL
   windows. Recall lives only on SYNTHETIC/HYBRID cohorts and nothing in this session moves
   it.

**Consequently: no base retrain, no v7, no ep2 revival was started, and none should be.**
The one thing this session *does* to accuracy is arithmetic and is stated as such: with the
flag ON, benign specificity on the same REAL corpus is `1 − 2/2726 = 0.99927` over the
**adjudicated** windows — which is not a better detector, it is 188 fewer windows judged.

---

## 10. Variants: BUILT-able, but UNMEASURABLE on this corpus

**No variant was built and none was measured, deliberately.** C1 was selected *and* tested
on these same 94 captures. Re-reporting C1 as pre-registered is legitimate; scoring a
*smarter* variant — a margin gate on w0, DPA-only suppression, a settle-time threshold, a
confidence rule — on that same corpus is **post-hoc selection on the data that already picked
the winner**, and its p-value would be meaningless.

The only variant surface that exists is the `n` knob, and it is **fenced three ways** (§2.1),
including a re-score that exits 2 rather than produce a number someone could quote.

Two variants are *obviously* attractive from the mechanism P2 resolved — all 12 removed
windows are w0 **and** DPA — so a DPA-only or margin-gated w0 rule would plausibly buy the
same reduction for less blind time. **That is a hypothesis, not a result, and it is not
sized here.** It goes to `FUTURE_WORK.md` as needing a **fresh capture campaign**, which
costs board time and human BTNU presses. Anyone tempted to score it on the 94 should read
`P2B_PLAN.md` §2 first.

---

## 11. Done-gate

| gate | result |
|---|---|
| flag name + default | `ZT_WARMUP_EXCLUDE`, **default UNSET/OFF** — §2.1 |
| where it acts, and why | after inference, verdict withheld — §2.2; **absent** from the deque with the proof — §3 |
| runtime visibility of the blind window | six surfaces incl. the withheld-detection WARNING — §5 |
| k ≥ 3 / consensus decision + w0-onset consequence | §4, including the hole that is not softened |
| offline re-score, 94 REAL captures | **14 → 2**, ten identity checks — §7 |
| accuracy section | §9 — closed, with evidence |
| variants marked unmeasurable | §10 |
| suite ALONE, OFF and ON | **862 / 0** and **862 / 0** — §8 |
| five md5s · six artefacts | **unchanged** · **0 of 6 drifted** |
| promoted | **nothing** |

**Artefacts:** `core/ai_defense/warmup_exclude.py` · `models/robustness/p2b_warmup_rescore.py`
· `models/robustness/reports/p2b_warmup_rescore.json` · `tests/unit/test_warmup_exclude.py`
(39 tests).

---

## 12. The deployment hand-off — added 2026-08-10 on user instruction

**The flag is built and unpromoted, and that combination has one specific failure mode: P5
re-runs live traffic and reports the window-0 false positives again, and someone reads that
as "the fix did not work" when the truth is "the fix was never switched on."**

So, recorded here and on the P4/P5 rows of `FUTURE_WORK.md`:

1. **The `ZT_WARMUP_EXCLUDE` decision is taken and recorded at P4, BEFORE P5 runs.** P4 now
   carries **fourteen** unset flags, not thirteen. This flag is the one in the batch that is
   a genuine trade rather than a free win (§4), so it deserves an explicit yes or no.
2. **If it is promoted**, P5 measures the fixed system, and its FP rate is over
   **adjudicated** windows — 188 per capture-set were inferred but not judged.
3. **If it is deliberately left off**, P5's w0 DPA misfires are **the fix being unpromoted,
   not the fix failing**, and the result doc must say so.

**This is enforced in code rather than prose.** `live_traffic_run.py` now records
`ZT_WARMUP_EXCLUDE` in `deployed_flags` **whether set or unset**, plus a `warmup_exclusion`
block carrying `windows_blinded`, `withheld_detections`, `capture_boundaries_signalled` and
an explicit `HOW_TO_READ_THE_FP_RATE`. Pinned by
`test_the_live_run_records_the_flag_STATE_either_way`. **A boundary count of 0 while the flag
is set means the exclusion was INERT and that run does not measure it** — the same
armed-without-a-producer tell as §6.

Suite after this addition: **863 passed / 0 failed** ALONE with the flag OFF (823 + 40
added). Still **nothing promoted**.

**P2b is closed. P3 (dashboard + alerts) is next, in a fresh session.**

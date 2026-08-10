# P2b — BUILD THE WARM-UP EXCLUSION P2 PROVED

**Status: PLAN, committed before any code.** Inserted between P2 and P3 on the user's
authority (2026-08-10). P3 stays next. P4/P5/P6 and ESP32 are out of scope.

**Input document:** `P2_FP_ACCURACY_RESULT.md` (`16eb6bf`). Its C1 result is the
specification, not a hypothesis to re-test.

---

## 1. What is already decided (re-deriving any of it wastes the session)

| | |
|---|---|
| C1 | drop windows 0 and 1 of every capture. **PROVEN**: b = 12, a = 0, p = 0.000488 vs a bar of b ≥ 7 fixed in `P2_PLAN.md` (`3aab6fd`) before the first new capture existed |
| effect | REAL benign FP 14/2914 = 0.480 % → **2/2726 = 0.073 %** window; 12/94 = 12.77 % → **2/94 = 2.13 %** capture |
| mechanism | **narrow, and that is the point** — all 12 removed windows are `w = 0`, all 12 are class DPA. The 2 survivors are FAULT, mid-capture (`run186` w29 margin 0.125, `run49` w16 margin 0.676). No warm-up rule reaches them |
| cost | 188 windows blinded = **45.9 ms per capture**, derived at the harness cadence constant (711.6 ms / 31 windows × 2), the same way P2 derived it |
| accuracy | **CLOSED, nothing to apply.** One section of the result doc restates why, with evidence. No base retrain, no v7, no ep2 revival |

**This session BUILDS C1. It does not re-test it.**

---

## 2. THE TRAP THAT GOVERNS THIS SESSION

C1 was **selected and tested on the same 94-capture corpus**. Therefore:

- Implementing C1 **exactly as pre-registered** — drop windows 0 and 1, unconditionally —
  and re-reporting its already-measured effect is **LEGITIMATE**.
- Inventing a smarter variant (a margin gate on w0, DPA-only suppression, a settle-time
  threshold, a confidence rule) and **scoring it on those same 94 captures is post-hoc
  selection on the data that already picked the winner.** Its p-value would be meaningless.

**Rule for this session:** a variant may be BUILT if it is better engineering, but **no
measured advantage may be claimed for it over C1 on this corpus.** If a variant looks
better, that is a hypothesis needing a fresh capture campaign, and it goes to
`FUTURE_WORK.md` as such. If I find myself sizing a variant's benefit from the 94 —
**stop and ask the advisor.**

The `ZT_WARMUP_EXCLUDE=<n>` knob (§3) is a tuning surface, so it is fenced: **n = 2 is
the only value with evidence**, the module logs loudly on any other value, and the
offline re-score (§6) **hard-refuses to score n ≠ 2 on the 94.**

---

## 3. The flag

```
ZT_WARMUP_EXCLUDE=2      # withhold adjudication of the first 2 windows of each capture
ZT_WARMUP_EXCLUDE=       # <-- UNSET IS THE DEFAULT AND THE ROLLBACK
```

Name: `ZT_WARMUP_EXCLUDE`, value = **count of leading windows per capture**, mirroring the
`ZT_WINDOW_ALERT` / `ZT_TRIAGE_BAND` contract (parse raises on malformed; a never-raising
`warmup_exclude_status()` for readiness reports). Default **unset = OFF**, and OFF is
byte-identical to today (§7 G-3).

`ZT_WARMUP_SKIP` was the obvious name and is rejected: nothing is *skipped*. Inference
still runs — see §4.

---

## 4. Where the exclusion acts, and why

### 4.1 Suppress AFTER inference, never drop before

Inference is **1.8 ms/window** — free at this cadence. Dropping before inference destroys
the evidence; suppressing after preserves it. So a blinded window is **still inferred and
still recorded**, with `is_attack` forced `False`, `decision` forced `allow`, and the raw
verdict retained alongside under `adjudicated: False`.

For an **unattended** deployment this is the whole argument: the operator can be told
*what the blinded window said*. A silent blind spot is worse than a false positive,
because there is no human to notice either one.

Consumer check: `alerter.py:107` reads `class_name`, but it is only reached when
`dispatch` is true, which requires `is_attack or window_alert`. Forcing `is_attack=False`
and keeping the window out of the consensus deque means the alerter never sees a blinded
window. `PolicyEngine` / `MicroSegmentation` / the phase-12 verifier key on `is_attack`.

### 4.2 The consensus counter sees the dropped windows as ABSENT, not benign

They are **not** the same thing, and the difference is decided here rather than by
accident:

- **Benign-filled** would *assert* a benign adjudication that was never made.
- **Absent** says only "no verdict was formed", which is the truth.

Under the deployed **10:3** rung the two are **behaviourally identical**, and that is
provable rather than assumed: the threshold is an **absolute count** (`sum(deque) >= 3`),
fake-benign entries never contribute, and once more than `size - n` real windows have been
served the fakes have been evicted — so the attack count in the deque is the same at every
step. They diverge only under a **fractional** rule. Absent is chosen because it is the
honest semantics, and it costs nothing today.

**Mechanically this forces the suppression INSIDE the engine**, not in the pipeline:
`_update_window()` / `_update_quarantine_window()` are called from
`InferenceEngine._build_prediction`, so by the time `MonitoringPipeline` sees the
prediction the deque has already been appended to. Hence `predict(features,
adjudicate=True)` — `adjudicate=False` skips both deque updates and marks the prediction.

### 4.3 The capture boundary — and the two traps it carries

Warm-up is a **capture** phenomenon (one BTNU press = one power-up transient = 31
windows). `MonitoringPipeline` is a per-device stream and has no boundary notion, so one
is added: **`MonitoringPipeline.begin_capture(device_id)`**, resetting a per-device window
counter.

**TRAP A — the ninth suite-breaker.** 8 of 10 previously-unset flags break the suite when
turned on (`FUTURE_WORK.md` 2.10). If the flag blinded the first two windows of *any*
stream, every existing `MonitoringPipeline` test that feeds a trace and asserts an alert
would go red. **Resolution: the flag acts ONLY after `begin_capture()` has been
signalled.** Armed-but-no-boundary is inert. This is also the physically correct rule —
without a capture boundary there is no warm-up to key on.

**TRAP B — inert-without-a-producer is §4.8's `enqueue()` bug, which this project has
already paid for once.** Trap A's fix creates exactly that hazard: a flag that is armed
but silently does nothing because nobody signals boundaries. Three mitigations, **all in
this session**:

1. the **production feeder calls it** — `live_traffic_run.py:score_capture()` (the
   per-capture loop at `:440`) signals `begin_capture()`. The serving path is not
   "implemented" until the real feeder signals boundaries;
2. a **test pins** that the feeder calls it;
3. **loud runtime state** — see §5.

---

## 5. Runtime visibility of the blind window (deliverable #2)

An operator must be able to tell that the first 45.9 ms of a capture was not adjudicated.
Not in a document — at runtime.

| surface | what it shows |
|---|---|
| arm-time log (WARNING) | `armed, n=2, ~45.9 ms/capture NOT adjudicated; INERT until capture boundaries are signalled` |
| per-capture log | boundary signalled, and how many windows are being withheld |
| **withheld-detection log (WARNING)** | a blinded window whose raw verdict *was* an attack is logged by class and confidence — the page that did not happen |
| pipeline stats | `warmup_blinded` (windows withheld), `warmup_suppressed_detections` (of those, how many would have fired), `warmup_captures_seen` (**0 = armed but never signalled**, i.e. Trap B, visible not inferred) |
| `core.model_registry.describe()` | `warmup_exclude_status()` merged in alongside the other five flags, so a half-applied cutover cannot look healthy |

---

## 6. The k ≥ 3 interaction, stated explicitly (deliverable #3)

Under the deployed 10:3 consensus a detection needs **k ≥ 3** attack windows to page.
With windows 0–1 withheld:

- an attack whose evidence starts at w0 and **persists** pages at **w4 instead of w2** — a
  **delay of 2 windows = 45.9 ms**, not a loss;
- an attack that is **exactly 3 windows long starting at w0** contributes only 1 counted
  window and **never pages at all**. That is a real hole and it is stated as one;
- the per-window alert rung (policy `any`) fires on w2 onward as before; w0/w1 detections
  are withheld and **counted**, per §5.

Judged for unattended operation: nobody is watching either the false alarm or the blind
spot, so the withheld detection **must** be visible in stats. That is why §5 exists.

---

## 7. Gates — all must pass to call this done

| | gate |
|---|---|
| G-1 | `P2B_PLAN.md` committed **before** any code, with the P2b row added **unticked** to `FUTURE_WORK.md` |
| G-2 | flag ships **DEFAULT OFF**; **nothing promoted**, no `setx` |
| G-3 | **OFF is byte-identical** to today's behaviour — a test pins it |
| G-4 | tests for flag **ON** and **OFF**, plus the feeder-calls-`begin_capture` pin and the Trap-B visibility pin |
| G-5 | **offline re-score of the 94 committed REAL captures** with the flag ON reproduces **14 → 2 exactly**, as an IMPLEMENTATION check (§8) |
| G-6 | full suite **ALONE**, flag **OFF**: ≥ 823 passed / 0 failed (+ whatever is added) |
| G-7 | full suite **ALONE**, flag **ON**: 0 failed — the flag must not become the ninth suite-breaker |
| G-8 | five `ep2_guard.py` md5s unchanged; **0 of 6** deployed artefacts drifted |
| G-9 | result doc `P2B_WARMUP_EXCLUSION_RESULT.md`; P2b row ticked in `FUTURE_WORK.md` **and** `current_state.md` |

---

## 8. The re-score is a FAITHFULNESS CHECK, not a new statistical test

`models/robustness/p2b_warmup_rescore.py`, over the 94 REAL benign captures in
`vlsi/reports/p2_fp_runs/` (untracked, large; **REAL**, **BENIGN ONLY**, one board, JTAG
`210292B578F2A`, never pooled with SYNTHETIC/HYBRID).

It must reproduce, and a count match alone is **not** accepted — a count of 2 could
coincide, an identity cannot:

1. flag **OFF** over the 94 → **14 FP / 2914 windows** (matches the committed
   `p2_fp_campaign.json`);
2. flag **ON** → **2 FP / 2726 adjudicated windows**;
3. the **12 withheld** would-have-been-FPs are *identically* the P2 set — every one at
   `w = 0`, every one class **DPA**;
4. the **2 survivors** are exactly `run186` w29 and `run49` w16;
5. `n != 2` ⇒ **hard refusal to score**, because any other n is an unmeasured variant.

**If it does not reproduce, I built something other than C1, and the correct response is
to fix the code — not to report a new number.**

---

## 9. Standing constraints (all bind)

- **NOTHING IS PROMOTED.** No `setx`. Deployment is batched at P4; "done, not promoted" is
  the intended terminal state, not a loose end.
- **No bar, band or threshold is re-tuned to manufacture a result.** If a result needs a
  bar moved, *that is the finding* — report it, do not move it.
- Run the full suite **ALONE**; five tests are wall-clock. Deselecting them leaves those
  bars UNMEASURED, not passing. If `test_handle_attack_dispatch[COMBINED]` is the single
  red, re-run before believing it (`FUTURE_WORK.md` 2.9) and **do not relax the assertion**.
- Label every number **SYNTHETIC / HYBRID / REAL**; never average across provenance.
- No board time, no BTNU presses, no bench campaign. No ESP32. No v7.

---

## 10. Stuck-protocol

| symptom | action |
|---|---|
| re-score gives anything but **2** survivors | **fix the code, do not report the number.** Diff the withheld set against P2's 12 rows to find which window disagrees |
| a variant looks better on the 94 | **STOP. Ask the advisor.** It is unmeasurable on this corpus by construction (§2); record it in `FUTURE_WORK.md` as needing a fresh campaign |
| suite red with the flag ON | the flag is **not done**. Do not deselect the test; find the coupling. First suspect is a boundary being signalled where §4.3 says it should be inert |
| a gate needs a bar moved to pass | that **is** the finding. Report it, do not move the bar |
| the deployed md5s drift | stop and find the writer before scoring anything against them |
| anything genuinely hard | ask the advisor |

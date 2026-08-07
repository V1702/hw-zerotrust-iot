# ATTACKED-BOARD CAPTURE — close-out item (4), CLOSED 2026-08-06

## 0. The answer in four lines

**There is no honest attack stimulus reachable on this host, and the reason is
structural, not budgetary: the committed bitstream has exactly three inputs — the
onboard oscillator, CPU_RESETN and BTNU — so no disturbance can enter the design
at all without re-synthesis, which is forbidden.** Every other candidate is either
benign *stress* (thermal, supply), instrument-side, or needs gear that does not
exist here. **The attacked corpus is therefore still EMPTY, and that is the
finding.** Task S0 stopped the item exactly where plan §3 said it should. Two
things were nonetheless obtained and are worth more than a manufactured attack:
the **positive control the §4.8 zero never had** (Gate A2, at the *deployed* band),
and the deployed path's behaviour on the **one real countermeasure contrast** the
board already produces — which is null, and which turned up a **census defect in
three of the six canonical captures**.

**Nothing promoted. Five md5s unchanged. Band never armed on the host. Suite 671
passed / 0 failed** (659 + **12 ADDED**; none deleted, skipped, xfailed or relaxed).

---

## 1. Scope note, because the deliverable was never "catch an attack"

Plan §1: *when a real board is genuinely disturbed, what does the deployed v6 path
actually output, and does any of it land where a human would have to adjudicate
it?* The honest answer this session produces is that **the board cannot be
genuinely disturbed with what is on this desk**, plus everything that could be
learned without disturbing it.

---

## 2. Task S0 — the stimulus inventory. GATE A1: see §2.3

### 2.1 The structural fact that decides it

`vlsi/rtl/top/v84_fpga_top.sv` and `vlsi/constraints/nexys_a7_v84.xdc` were read in
full. The module's **entire input surface is three pins**:

| pin | net | what it is |
|---|---|---|
| E3 | `clk_100m` | the board's own 100 MHz oscillator. No external clock path. |
| C12 | `btn_rstn` | CPU_RESETN, active low |
| M18 | `btn_start` | BTNU, active high |

Outputs are `uart_txd` (C4) and four LEDs. **No switches, no PMOD, no external
clock input, no exposed core rail.** Unconstrained board I/O is not routed into the
design, so driving it does nothing.

Therefore **every in-fabric vector is out of reach by construction** — no glitch
FSM, no software trigger, no clock manipulation, no new stimulus mode — and adding
one means re-synthesising `v84_ila.bit`, which `QUEUE_VOLUME_PLAN.md` §3 and this
plan's §7 both forbid. This is not a judgement call; it is the pin list.

### 2.2 The inventory

Every disturbance reachable without re-synthesis and without buying anything:

| candidate | what it physically does | dialable? | attack or stress? | verdict |
|---|---|---|---|---|
| The campaign's own TVLA/DPA acquisition pattern | The FSM emits fixed-vs-random plaintexts — the canonical first-order DPA acquisition setup. Real-silicon TVLA \|t\| = 8.94 unprotected | **no** — `N_FIXED`/`N_RANDOM`/`phase_sel` are `localparam`s in RTL | **attack** (acquisition side) | **already in hand, already captured, not dialable.** Scored in §4 |
| BTNU re-press during a campaign | Nothing. `btn_start` is sampled only in `S_IDLE` (`v84_fpga_top.sv:239–246`); in every other state the press is a literal no-op | n/a | neither | **verified null** |
| CPU_RESETN (C12) | Aborts the campaign; the ILA still reads back "clean" with zero encryptions | n/a | neither | **forbidden.** 0/8 vs 4/8 in item (3) |
| Thermal | Sustained load / external heat. The device does expose `IS_SYSMON_SUPPORTED` and an over-temp alarm bit over JTAG, so it is at least *measurable* without re-synthesis | crudely | **stress**, not attack | plan §7 forbids sustained thermal abuse of the only board |
| Supply perturbation | USB VBUS quality, powered hub, hot-plug | crudely, and not reproducibly | **stress** — and this is the **VRIPPLE** axis, where a *false alarm* is the failure, not a miss | not an attack; relabelling it as one is exactly what plan §2 forbids |
| RO-induced EMI | The design's own ring oscillators corrupted **8 of 16** JTAG readbacks in item (3). A real, measured, in-band EM disturbance | **no** — it is a by-product, with no control input | ambiguous, and it disturbs the **instrument**, not the AES | documented; not usable as a stimulus |
| Concurrent JTAG / debug-hub activity | On-die switching from the debug hub during a campaign. Dialable via `CORE_REFRESH_RATE_MS` and poll rate | yes | **instrument-side**, not an attack | rejected: a 1 MHz TCK hub against a 25 MHz AES core is far below the RO sensor's resolution, and raising it *lowers capture yield*, spending the operator's time to measure the apparatus |
| EM probe / injection, voltage or clock glitcher | The only genuine fault-injection vectors | yes | **attack** | **needs gear. Costed in §6, not faked** |

### 2.3 Gate A1 — NOT MET as literally written, and that is the result

A1 asks for *"chosen stimulus dialable with ≥ 3 levels"*. **There is no admissible
stimulus to choose**, so A1 as written cannot pass. It is recorded here as
**NOT MET, with cause**, in exactly the way item (3) recorded `G2`-literal as
FAIL-with-cause rather than hiding it. Plan §3's own escape clause is what applies:

> *If nothing in the inventory is honestly an attack, say so and stop at S0 — that
> is the finding.*

**Said. Stopped.** No benign stress was relabelled, and no stimulus was
manufactured to avoid writing this paragraph.

### 2.4 The board leg is alive — checked, not assumed

`vlsi/syn/vivado/v84_scan_only.tcl` (new, **read-only**: no programming, no reset,
no ILA) → `vlsi/reports/board_scan_20260806.txt`. Target
`Digilent/210292B578F2A`, device `xc7a50t_0`, part `xc7a50t`. **So Gate A3 is N/A
because S0 stopped the campaign, NOT because the board was unavailable.**

**New apparatus trap, measured today.** The **first** `get_hw_targets` after a cold
`connect_hw_server` returned empty and raised `Labtoolstcl 44-199 No matching
targets found`. The second attempt, seconds later, found the board: hw_server was
still enumerating. **One empty scan is not evidence that a board is absent** — the
script now retries 5× before saying so. Had this been believed on the first sample,
this document would have contained a false "the board did not enumerate".

---

## 3. Task S1 — the positive control. GATE A2: **PASS**

`models/robustness/attacked_capture_s1_control.py` →
`vlsi/reports/attacked_capture_s1_control.json`.

§4.8 read 0/183 and 0/123 partly because `enqueue()` had **no producer at all**.
Its own positive control used a **degenerate** band, `(0.0, 1.01)`, which
quarantines every non-attack window by construction — that proves wiring, not that
the **deployed operating point** can ever route anything. This control closes that
gap: it runs at the **deployed** `(0.0, 0.20)`.

Command:

```
python models/robustness/attacked_capture_s1_control.py
```

| cohort (**SYNTHETIC**) | n | quarantined | queue rows | feature len | margin p05 |
|---|---:|---:|---:|---:|---:|
| `benign_vripple_s1.0` — **expected to fire** | 2048 | **178** (0.0869) | **178** | **88** | 0.1104 |
| `benign_plain` — **expected null** | 2048 | 2 (0.00098) | 2 | 88 | 0.9815 |

The committed per-trace rate for VRIPPLE s1.0 is 0.0776 (`triage_band_verify.json`).
This is **a different draw** — seed 20260806, and scored through the *serving*
pipeline rather than `evaluate_ood.Predictor` — so 0.0869 is an order-of-magnitude
agreement, not a reproduction, and nothing was tuned to make the two match.

**What A2 buys:** the deployed band *can* route real traffic to the queue through
`MonitoringPipeline.process_trace`, and the queue *does* persist the 88 features.
Every zero in §4 is therefore a statement about the substrate, not a dead producer.
The null cohort matters just as much: a control that fires on everything proves
nothing, which was §4.8's original failure mode wearing the opposite coat.

Flags were **process-scoped `os.environ` only** — nothing `setx`-ed, rollback is
"the process exited". The queue DB is a throwaway under `vlsi/reports/`, never the
deployed dashboard's sqlite.

---

## 4. Task S3 — the deployed path on the one REAL contrast available

`models/robustness/attacked_capture_s3_phase_split.py` →
`vlsi/reports/attacked_capture_s3_phase_split.json`.

### 4.1 What this is, and what it is NOT

Every capture ever taken contains both campaign phases:

* `dbg_phase == 0` — **unprotected**. Real-silicon TVLA **\|t\| = 8.94: leaking.**
* `dbg_phase == 1` — **plaintext-masked**. Real-silicon TVLA **\|t\| = 2.44:
  suppressed.** A 3.67× reduction, the project's strongest patent evidence.

That is **countermeasure-OFF vs countermeasure-ON on real silicon**. It is **NOT**
attacked-vs-benign: both phases are the board running its own campaign and no
adversary is present in either. The evidence JSON carries a top-level
`NOT_AN_ATTACKED_CAPTURE` key saying so, and a test asserts it is still there. It
is scored because it is the only contrast in the project where the
security-relevant physical property genuinely differs **and both sides are REAL**.

### 4.2 A census defect in the canonical six — found here, reported here

The plan's admissibility bar (2048 rows, `dbg_phase` splitting 1024/1024) was
applied to the canonical six for the first time:

| capture | rows | strobes | phase 0 / 1 | admissible |
|---|---:|---:|---|---|
| `factor3_runs/run01.csv` | 2048 | **2047** | 1024 / **1023** | ✗ |
| `factor3_runs/run02.csv` | 2048 | 2048 | 1024 / 1024 | ✅ |
| `factor3_runs/run03.csv` | 2048 | 2048 | 1024 / 1024 | ✅ |
| `factor3_runs/run06.csv` | 2048 | 2048 | 1024 / 1024 | ✅ |
| `factor3_runs/run08.csv` | 2048 | **2047** | 1024 / **1023** | ✗ |
| `factor3_runs/run11.csv` | 2048 | **2047** | 1024 / **1023** | ✗ |
| `timed_runs/` run01, 11, 12, 13, 22 | 2048 | 2048 | 1024 / 1024 | ✅ ×5 |

**Three of the six canonical captures carry the ILA trigger-position artefact** —
the same defect `QUEUE_VOLUME_RESULT.md` §4c characterised and used to reject arms
03, 04 and 23. It went unnoticed because the bar postdates the captures: the V8.4
procedure required a full ILA buffer, not a 1024/1024 split.

**Impact assessment, stated plainly and not minimised:** the artefact row carries
`dbg_strobe = 0`, and **every consumer in the repository filters on
`dbg_strobe == "1"`** (`v5rs_bridge.py:77`, and everything downstream of
`load_real_sequences`). So the null sample never entered a feature vector. The only
material effect is that those three captures contain **1023 masked encryptions
instead of 1024** — 0.05 % of the campaign. **No committed number is materially
affected**, and none was recomputed to make anything agree. It is recorded because
half of the canonical set failing a bar the project itself wrote is something the
next person must know before quoting *n*.

### 4.3 The result, in the DEPLOYABLE regime — **REAL SILICON**

Band armed **process-scoped** at the deployed `(0.0, 0.20)`; `ZT_RAW_FRONTEND`
never set, the affine front-end applied **in-process** exactly as §4.8 L2/L3 did.
Windowing identical to `v5rs_bridge.py` (len 128, stride 64).

| cohort (**REAL**) | n | classes | quarantined | window alerts 10:3 | margin p05 | median |
|---|---:|---|---:|---:|---:|---:|
| canonical six — **unprotected** | 45 | 44 NO_ATTACK, 1 FAULT | 0 | 0 | 0.99999 | 0.999998 |
| canonical six — **masked** | 45 | 45 NO_ATTACK | 0 | 0 | 0.99999 | 0.999998 |
| item (3) five — **unprotected** | 75 | 74 NO_ATTACK, 1 DPA | **1** | 0 | 0.9280 | 0.999999 |
| item (3) five — **masked** | 75 | 75 NO_ATTACK | 0 | 0 | 0.99999 | 0.999998 |

**The phases are not separable.** Mann-Whitney on the margins: p = **0.967**
(canonical six) and **0.724** (item 3). Band occupancy is 0 vs 0 and 0.0133 vs 0.
Fisher on the non-`NO_ATTACK` counts: p = 1.0 and **0.497**.

**Three windows out of 240 are not a confident `NO_ATTACK`, and all three fall in
the unprotected phase** — which is the direction leakage would predict, and which
**is not a result**: at these counts it is not significant, and there is a simpler
explanation that the evidence file checks explicitly.

**The start-of-campaign confound. All three are the FIRST window of their
capture.** `run06` window 0 (FAULT, blocked), `timed run01` window 0 (DPA,
blocked), `timed run11` window 0 (`NO_ATTACK` at confidence 0.489, margin 0.098 —
quarantined). **This is not leakage detection**, and any future claim that the
detector "sees" the unprotected phase has to exclude it first. The check is
computed in the JSON (`start_of_campaign_confound`), not asserted in prose.

> **CONFIRMED 2026-08-07 by close-out item (4b) task R3 — §10.3.** This paragraph
> originally called the transient the *leading explanation* and deliberately did
> not prove it. It has now been tested on a curve rather than on three points and
> **the confound is real**: dropping position 0 of every capture-phase takes the
> notable count from **3 → 0 with nothing new appearing**, and position 0 is
> distinguishable from the rest of its phase in **both unprotected cohorts**
> (p = 0.0052 / 0.0011) and in **neither masked cohort** (p = 0.16 / 0.36).
> **The mechanism is refined, not confirmed as written:** `S_WARMUP` runs before
> *both* phases (`v84_fpga_top.sv:305-309`) and leaves no mark on phase 1, so
> `S_WARMUP` is **not** the cause. The measured bracket is
> **10.2 µs < τ < 44.5 ms** — it outlasts `S_WARMUP` and is gone within one
> window. What the evidence supports is a transient that a long `S_IDLE` sets up
> and that continuous operation has already worked off; **the physical mechanism
> was not instrumented and is not claimed.**

**The first real-silicon window ever to land in the triage band.** §4.8 reported
0/183 offline and 0/123 live. This is **1 in 240** — one window, at margin 0.098,
in `timed_runs/run11`, and by the paragraph above it is most likely a campaign-start
transient. It does not overturn "the band is INERT on real silicon"; it puts a
non-zero floor under it. **The band was not re-tuned in response (invariant I5).**

### 4.4 The raw regime, reported because suppressing it would be dishonest

In the `raw` regime (device scale and offset untouched, no front-end) **every**
window in **both** phases is `UNKNOWN` at confidence ~1.0 and margin **exactly
1.0**, and the 10:3 consensus fires on 43/45 and 73/75. That is the documented
raw-regime mismatch — real device mean ~2860 against a synthetic substrate near
1.6 — the exact effect the affine front-end exists to correct. It is **not**
evidence about the phases, and the phase comparison in that regime is vacuous by
construction. It is in the evidence file because the project's two-regime
convention reports the worst case, not only the flattering one.

---

## 5. Gates

| # | gate | outcome |
|---|---|---|
| **A1** | stimulus inventory; chosen stimulus dialable, ≥ 3 levels, labelled | **NOT MET AS WRITTEN, with cause.** Inventory written (§2.2) and every row labelled; **no admissible stimulus exists**, so plan §3's escape clause applies. Recorded as a fail, not hidden |
| **A2** | positive control fires > 0 through the identical path | **PASS** — 178/2048 at the **deployed** band, 178 queue rows, 88 features; null cohort 2/2048 |
| **A3** | ≥ 4 admissible captures, ≥ 2 stimulus levels, every failed arm reported | **N/A — no board campaign was run**, because S0 stopped it. Zero arms attempted, so zero arms to report. The board leg was verified alive (§2.4) |
| **A4** | margins + band occupancy per capture, band not armed | **PASS** — §4.3/§4.4, both regimes, band process-scoped only |
| **A5** | every row labelled REAL vs SYNTHETIC, disturbed vs undisturbed | **PASS** — §3 SYNTHETIC, §4 REAL; and "disturbed" is explicitly refused as a label, since nothing was disturbed |
| **A6** | suite does not regress; tests added, none removed | **PASS** — **671 passed / 0 failed** (659 + 12 added) |
| **A7** | five md5s unchanged before AND after | **PASS** — `vlsi/sca/ep2_guard.py`, both ends |
| **A8** | nothing promoted; no `setx`; the five untracked 2026-08-04 files untouched | **PASS** |

---

## 6. What it would take to close this properly — a costed procurement item

This is the sentence plan §2 said was a legitimate and valuable close. Filed
alongside §2.6 and §2.8 as a funding decision, **not** as engineering work:

| # | item | buys | rough cost |
|---|---|---|---|
| **P1** | **Near-field EM probe set + LNA** (H-field loops, ~1 mm–10 mm, 30 dB preamp) | EM *acquisition* at the die, and with a pulse source, EM fault **injection** — a genuinely dialable attack with a natural amplitude ladder, exactly like the AM-CPA depth sweep | low hundreds USD (probe set + preamp) |
| **P2** | **Voltage/clock glitcher** (ChipWhisperer-class, or Husky) | Dialable fault injection with glitch width/offset as the two swept axes. The canonical hardware-attack corpus | mid hundreds USD |
| **P3** | **A second Nexys A7** | Removes the "only board the project has" constraint that rules out every irreversible stimulus, and gives a second real substrate against the one-board caveat that qualifies every real number in this repo | ~ USD 300 |
| **P4** | Bench supply + shunt / current probe | Reproducible, *calibrated* supply perturbation — turns the VRIPPLE axis from "crudely dialable" into a measurement | low hundreds USD |

**P1 or P2 alone converts item (4) from impossible into a one-session job**, since
S1 (the positive control) and the scoring path are now both banked and tested.
Until then, **AM-CPA, PJDL, SSEM-PN, markov and all ten novel vectors remain
SYNTHETIC**, and `docs/security_audit_report.md`'s risk register stays correct.

---

## 7. What this changes, and what it does not

* **`FUTURE_WORK` §4.8's finding stands and is now narrower.** The band is inert on
  real silicon; the floor is 1 in 240, not 0 in 306, and the one firing has a
  mundane explanation.
* **The §4.8 zero is now interpretable.** A2 proves the producer fires at the
  deployed band. It did not, before today.
* **No detector claim changed.** No weights, thresholds, generators or bars were
  touched. The band was not re-tuned. Nothing was promoted.
* **The canonical six needs a footnote** wherever *n* is quoted (§4.2).

---

## 8. Artefacts

| path | what |
|---|---|
| `models/robustness/attacked_capture_s1_control.py` | S1, the positive control at the deployed band |
| `models/robustness/attacked_capture_s3_phase_split.py` | S3, the deployed path on the real countermeasure contrast |
| `vlsi/syn/vivado/v84_scan_only.tcl` | read-only JTAG presence check, with the enumeration retry |
| `vlsi/reports/attacked_capture_s1_control.json` | S1 evidence (Gate A2) |
| `vlsi/reports/attacked_capture_s3_phase_split.json` | S3 evidence: census, margins, band occupancy, confound check |
| `vlsi/reports/board_scan_20260806.txt` | board-leg scan log, including the failed first attempt |
| `tests/unit/test_attacked_capture.py` | 12 added tests: census, confound, gate A2, labelling |

Throwaway queue DBs (`vlsi/reports/s1_control_queue.sqlite`,
`s3_phase_queue.sqlite`) are run scratch and are not committed.

---

## 9. Open, and deliberately not decided here

1. **Sampling vs batching vs slowing the poll vs more staffing** — owed since item
   (3) and still the user's call. Nothing this session moves it: the real queue
   rate is now 1 in 240 rather than 0, which is still far inside any budget.
2. **Whether §2.6 / §2.8 get funded or ship as documented limitations** — §6 above
   now adds P1–P4 to that same decision.

Next in the close-out order: **§2.7, the production CA.**

---

# 10. Item (4b) — loose ends, 2026-08-07

Item (4) is **CLOSED and NEGATIVE and stays that way**: nothing below re-opens the
stimulus inventory, and no attack vector was sought. 4b exists because §4.2 turned
up a defect that board time *can* address, and because task S0 stopped the
campaign before a single arm — so the board time budgeted for item (4) was never
spent.

**Result in three lines.** The confound of §4.3 is **CONFIRMED on a curve** and its
mechanism **corrected** (R3). The footnote sweep is **done**, with `CANONICAL_SIX`
unchanged (R2). The census repair **fell short**: 12 arms produced **one**
fully-admissible capture, not three, so **the canonical six could not be repaired
within budget and the footnote is the mitigation** (R1). Nothing promoted, five
md5s unchanged, band never armed on the host.

## 10.1 R1 — the census repair. **GOAL NOT MET**, 1 of 3

`vlsi/syn/vivado/v84_ila_repair.tcl` → `vlsi/reports/repair_runs/`, censused by
`vlsi/sca/census_repair_runs.py` → `vlsi/reports/repair_runs_census.json`. The bar
is **imported**, not restated: `admissibility()` from
`attacked_capture_s3_phase_split.py`, the same function that produced §4.2.

**Every arm, including the ones that produced nothing:**

| arm | outcome | press? | detail |
|---|---|---|---|
| 01 | WEDGED | no | stale `FULL`, count 2048 at arming |
| 02 | CAPTURED | **yes** | 2048 rows, **2047 strobes, 1024/1023 — INADMISSIBLE** |
| 03 | CORRUPTED | **yes** | `Labtools 27-3176` hw_server failed during readback |
| 04 | WEDGED | no | stale `FULL` |
| 05 | PRE-TRIGGERED | no | `count=1` at arming |
| 06 | CORRUPTED | **yes** | `Labtools 27-3176` |
| 07 | PRE-TRIGGERED | no | `count=1` at arming |
| 08 | PRE-TRIGGERED | no | `count=1` at arming |
| **09** | **CAPTURED** | **yes** | **2048 rows, 2048 strobes, 1024/1024 — ADMISSIBLE** |
| 10 | WEDGED | no | `FULL` persisted after a settled re-read |
| 11 | CORRUPTED | **yes** | `Labtools 27-3176` |
| 12 | PRE-TRIGGERED | no | `count=1` at arming |

**12 arms → 1 admissible (8.3 %). 5 presses → 1 admissible (20 %).** Item (3)'s
31 % per-arm yield was **not** reproduced; the dominant failure was RO-EMI readback
corruption, **3 of the 5 press-requesting arms**, which no script change touches.

**`run09` is the one good capture**, and it independently corroborates the item (3)
cadence: `trig_to_full = 674 ms` against a derived campaign of **712 ms**.

Two apparatus findings, both worth more than the arm they cost:

1. **`PRE-TRIGGERED` is detectable at arming, and it is arithmetic, not a
   heuristic.** If `STATUS.SAMPLE_COUNT > 0` before the operator presses anything,
   the ILA has already stored its trigger-position null (§4c's mechanism). The
   buffer holds 2048 slots, one is spent, and the campaign emits 2048 real
   strobes — so **at most 2047 can be stored and the capture must come out
   1024/1023**. Arm 02 is the worked example: `count=1` at arming, 2047 strobes in
   the CSV. Four later arms were skipped on this test **without spending a press**.
   *This detects a doomed arm; it does not relax the bar, and no arm was ever
   accepted at 1024/1023.*
2. **A `FULL` on the first poll after arming must be RE-READ before it is
   believed.** A genuine `FULL` cannot survive `program_hw_devices` +
   `reset_hw_ila` + `run_hw_ila` — configuring the fabric clears the ILA. What
   survives is the **status cache**, which §4b established is refreshed only on the
   `CORE_REFRESH_RATE_MS` cadence. Arms 01 and 04 were declared WEDGED on that
   stale read, arm 04 within milliseconds of a full reconnect and reprogram. After
   a 300 ms settle plus a re-read, arm 10's `FULL` persisted and is a real wedge.
   The original guidance ("a stale FULL means the previous arm wedged the
   readback") is **right about the condition and wrong about how to test it**.

A third, banal one: **Vivado's `-log`/`-journal` must precede `-tclargs`.** Placed
after, they are swallowed into `argv`, `CORE_REFRESH_RATE_MS` silently became
`"-log"` and failed into its `catch` — reintroducing the frozen-`SAMPLE_COUNT`
trap §4b exists to prevent. Caught before any press was spent; the script now
refuses to start on a non-integer argument.

**Verdict, stated as the plan requires.** Three admissible captures were not
obtained inside the 12-arm budget, so **a fully-admissible six does not exist**.
Per the plan's own escape clause this is a **legitimate and complete close**: the
canonical six could not be repaired within budget, and **the R2 footnote is the
mitigation**. `run09` is banked as an **ADDITIONAL** fully-admissible capture — it
does **not** join, replace or dilute the canonical six, and no published number is
computed on it.

> **Open, and the user's call, not mine:** 7 of the 12 arms never asked for a
> press, so the real operator cost was **5 presses**. Whether to authorise a
> further budget is a decision about their time; the arm log above is what that
> decision should be made on.

## 10.2 R2 — the footnote sweep. **DONE**

The census footnote now sits beside every place that quotes the six or *n* = 183:
`TRIAGE_BAND_LIVE_RESULT.md` (headline and close-out), `FUTURE_WORK.md` §4.8,
`QUEUE_VOLUME_RESULT.md` §4c, `docs/security_audit_report.md` risk register,
`UNKNOWN_ROUTING_RESULT.md`, `vlsi/sca/V8_4_fpga_capture_procedure.md`,
`vlsi/sca/v5rs_bridge.py`, `models/robustness/triage_band_real_rate.py`,
`models/robustness/triage_queue_volume.py`,
`models/robustness/triage_band_live_run.py`.

**Rules kept, and they mattered more than the sweep:**

* **No committed number was recomputed.** The footnote sits *beside* each figure.
* **`CANONICAL_SIX` still resolves to the same six files** in both modules that
  define it, and a test pins that. Editing the list would silently change every
  published figure; the footnote is the mitigation, not the edit.
* **No admissible-only default path was introduced.** The repair set writes to its
  own directory and its own evidence file.
* **The three defective captures stay exactly where they are** — they are the
  evidence that the defect was real. A test asserts they are still on disk and
  still 1024/1023.

**One real correction surfaced.** `TRIAGE_BAND_LIVE_RESULT.md` asserted that the
fresh captures matched the canonical six at "1024/1024 phase split". That is true
of the fresh captures but **false for three of the six**. Footnoted in place; the
comparison and the 0/183 rate stand and were not recomputed.

**The procedure that produced the defect now carries the bar.**
`V8_4_fpga_capture_procedure.md` predates the 1024/1024 rule and required only a
full ILA buffer — which is *how the defect got in*. It now states the bar, says to
validate by strobe count, and points at the census script.

## 10.3 R3 — the start-of-campaign confound. **CONFIRMED, mechanism corrected**

`models/robustness/attacked_capture_s3_confound_curve.py` →
`vlsi/reports/attacked_capture_s3_confound_curve.json`. **REAL SILICON**,
deployable (front-end) regime, band process-scoped at the deployed `(0.0, 0.20)`,
never re-tuned. The `raw` regime saturates at margin exactly 1.0 in both phases and
is vacuous here (§4.4). **A new script writing a new file** — re-running the S3 main
to regenerate committed evidence would be indistinguishable from covering a
regression. Only the `start_of_campaign_confound` block of the S3 JSON was patched.

| test | result |
|---|---|
| **1.** drop window 0 of every capture-phase, re-score | notable **3 → 0**, and **nothing new appears** |
| **2.** position 0 vs rest, **unprotected** | distinguishable, p = **0.0052** / **0.0011** |
| **2.** position 0 vs rest, **masked** | **not** distinguishable, p = 0.16 / 0.36 |
| **2.** any material margin dip anywhere in **masked** | **none, at any position** |
| **3.** shape of the curve | a **step**: position 1 is already back at the pinned baseline |

**The confound is real.** §4.3's three windows are a start-of-campaign artefact and
**not leakage detection**. §4.3's wording is tightened from *leading explanation* to
confirmed, and the evidence JSON matches.

**But §4.3's stated mechanism was wrong, and that is the substantive finding.** The
RTL runs `S_WARMUP` before **both** phases — `S_NEXT` re-enters it on the phase
switch (`v84_fpga_top.sv:305-309`) — and it leaves **no mark whatsoever** on the
masked phase. So `S_WARMUP` cannot be the cause. What differs is what *precedes*
each phase: phase 0 follows an arbitrarily long `S_IDLE`, phase 1 follows 1024
back-to-back encryptions. The step shape plus the committed campaign timing
brackets the transient to **10.2 µs < τ < 44.5 ms** — it outlasts `S_WARMUP` and is
gone within one window (128 encryptions × 347.52 µs). **The physical mechanism was
not instrumented and is not claimed**; the bracket is published so the next person
can test a specific one.

**Not oversold.** The "material dip" line used to read the curve is **descriptive,
not a detection bar**, and a sensitivity table shows every threshold in [0.9, 0.999]
gives the same partition. And position 0 does **not** explain every dip: position 13
of the unprotected phase also dips (margin 0.761), nowhere near a campaign start.
It stays a confident `NO_ATTACK`, never reaches the band, and does not disturb
test 1 — but a pure position-0 story is an approximation, not the whole curve.

## 10.4 Gates

| # | gate | outcome |
|---|---|---|
| **B1** | repair script writes to `reports/repair_runs` only; `timed_runs/`+`factor3_runs/` byte-identical; `timed_runs_validation.json` unchanged | **PASS** — 31/31 tracked capture files md5-identical before and after; `validate_timed_runs.py --check` re-verified "matches the recomputed result"; `git status` clean on all three paths |
| **B2** | every arm reported, including corrupted and inadmissible | **PASS** — all 12 in §10.1 and in `repair_runs/timing.csv`; nothing dropped |
| **B3** | anything called admissible is 2048 rows, 1024/1024; bar not relaxed | **PASS** — `run09` only; `run02` recorded INADMISSIBLE and kept; bar imported from §4.2's own function |
| **B4** | sweep done; no committed number recomputed; `CANONICAL_SIX` unchanged; admissible-only path opt-in and elsewhere | **PASS** — §10.2, test-pinned |
| **B5** | confound confirmed on a curve or falsified, and §4.3 matches | **PASS** — §10.3; §4.3 and the evidence JSON both updated |
| **B6** | suite does not regress from 671; tests may be added, none removed | **PASS** — see §10.5 |
| **B7** | five md5s unchanged before AND after | **PASS** — `vlsi/sca/ep2_guard.py`, both ends |
| **B8** | nothing promoted, no `setx`, the five 2026-08-04 untracked files untouched | **PASS** |

**R1's goal is NOT MET and is recorded as such** — 1 admissible of 3. B1–B3 are
about how the attempt was conducted, and they hold; the *goal* is a separate line,
and the plan named this outcome an acceptable close in advance.

## 10.5 Verification

Re-run after all edits — suite, `verify_v5_gates`, `verify_g10_pjdl_closure`,
`verify_workstream_d` (**without** `--fast`), `ep2_guard.py`. Numbers in §10.6.

## 10.6 Artefacts

| path | what |
|---|---|
| `vlsi/syn/vivado/v84_ila_repair.tcl` | R1 capture script — own OUTDIR, enumeration retry, settled stale-FULL re-read, pre-trigger skip, integer-arg guard |
| `vlsi/sca/census_repair_runs.py` | R1 census; imports the §4.2 bar rather than restating it |
| `vlsi/reports/repair_runs/` | `run02.csv` (inadmissible, kept), **`run09.csv` (admissible)**, `timing.csv` arm log, `fill*.csv`, Vivado logs |
| `vlsi/reports/repair_runs_census.json` | R1 evidence: every arm, press accounting, yield |
| `models/robustness/attacked_capture_s3_confound_curve.py` | R3 — the three tests and the timescale bracket |
| `vlsi/reports/attacked_capture_s3_confound_curve.json` | R3 evidence |
| `tests/unit/test_attacked_capture_4b.py` | 13 added tests: confound, threshold-insensitivity, `CANONICAL_SIX` pinning, footnote presence, repair-set rules |

---

# 11. Item (4c) — the capture repair, second attempt. **GOAL MET, 3 of 3**

Plan: `CAPTURE_REPAIR_PLAN.md` (commit `b997ad9`). **Board work only** — no new
analysis, no new metric, no re-scoring. Item (4)'s NEGATIVE verdict is untouched.

**Result in three lines.** The §2.1 salvage hypothesis is **CONFIRMED on real
silicon**: the one arm that raised `Labtools 27-3176` was recovered, and its
capture is fully admissible and in family. Ten arms and **two presses** produced
**two new admissible captures**, so `run09` + `run15` + `run19` are a
fully-admissible three. §2.2 was **not built** — deliberately, and the reason is
recorded below. Nothing promoted, five md5s unchanged, band never armed.

## 11.1 The finding — the corrupted readback was recoverable all along

When `Labtools 27-3176` fires, the operator has **already pressed** and the ILA
buffer is **already full**. Only the JTAG transaction failed. Item (4b)'s
recovery path then ran `program_hw_devices`, which reconfigures the fabric and
**destroys the very data it was trying to read** — so each of its three
corrupted arms threw away a press that had already succeeded.

`v84_ila_repair.tcl` now escalates and **never reprograms until every stage has
failed**:

| stage | what it does | why it is safe |
|---|---|---|
| **S1** | retry `upload_hw_ila_data` + `write_hw_ila_data` ×3, back-off 0.5/1.5/3 s | the buffer is still full; only the transaction failed |
| **S2** | `close_hw_target` / `open_hw_target`, re-acquire the `hw_ila`, retry ×2 | closing a JTAG target does **not** unconfigure the FPGA; the capture buffer is fabric BRAM and survives |
| **S3** | same at `PARAM.FREQUENCY_HZ` **500 kHz**, ×2 | an **instrument** setting, not a design change; 1 MHz is restored on the next arm |
| **S4** | log `CORRUPTED`, reprogram, move on | only now is the arm genuinely lost |

**Arm 15 is the worked example, and it is the whole item.** The direct read
failed with `27-3176` at +136 ms; S1 retry 1 failed at +675 ms; **S1 retry 2
succeeded at +2 311 ms**. Total salvage cost: **2.3 seconds of link time and
zero presses**. Under item (4b)'s script this press would have been destroyed by
a reprogram. `trig_to_full = 700 ms`, against run09's 674 ms.

**Salvage rate: 1 of 1 faulted arms recovered.** One fault is one fault — this
is a confirmed mechanism on n = 1, not a rate estimate, and it is reported that
way.

## 11.2 The arm log — all 10 arms of item (4c), nothing dropped

| arm | outcome | press? | detail |
|---|---|---|---|
| 13 | PRE-TRIGGERED | no | `count=1` at arming |
| 14 | PRE-TRIGGERED | no | `count=1` at arming |
| **15** | **RECOVERED** | **yes** | `27-3176` → salvaged via **S1-retry** → **2048 strobes, 1024/1024 — ADMISSIBLE** |
| 16 | PRE-TRIGGERED | no | `count=1` at arming |
| 17 | PRE-TRIGGERED | no | `count=1` at arming |
| 18 | PRE-TRIGGERED | no | `count=1` at arming |
| **19** | **CAPTURED** | **yes** | direct read, **2048 strobes, 1024/1024 — ADMISSIBLE** |
| 20 | WEDGED | no | `FULL` persisted after a settled re-read |
| 21 | PRE-TRIGGERED | no | `count=1` at arming |
| 22 | WEDGED | no | `FULL` persisted after a settled re-read |

**10 arms → 2 admissible. 2 presses → 2 admissible (100 % per press).** Budget
was 20 arms and 12 presses; the campaign **stopped the moment the third
admissible capture existed**, spending half the arms and one sixth of the
presses. Cumulative over 4b + 4c: **22 arms, 7 presses, 3 admissible**
(0.136/arm, 0.429/press).

## 11.3 The fully-admissible three

| capture | item | readback | strobes | phase | `trig_to_full` |
|---|---|---|---:|---|---:|
| `run09.csv` | 4b | direct | 2048 | 1024/1024 | 674 ms |
| `run15.csv` | **4c** | **salvaged (S1-retry)** | 2048 | 1024/1024 | 700 ms |
| `run19.csv` | **4c** | direct | 2048 | 1024/1024 | 704 ms |

All three corroborate the item (3) derived campaign of **712 ms** independently.

**These are an ADDITIONAL set.** `CANONICAL_SIX` still resolves to the same six
files, nothing is pooled, no committed number was recomputed, and the three
defective canonical captures stay exactly where they are — a test asserts they
are still on disk and still 1024/1023. The R2 footnote remains the mitigation
for the canonical six; item (4c) did **not** repair them and never intended to.

## 11.4 Gate C4 — a salvaged capture is identical *in kind*, and this was tested

Passing the bar is necessary and **not sufficient**: a subtly truncated or
mis-assembled upload could in principle still land on 2048 rows and 1024/1024.
`census_repair_runs.py` therefore adds `family_check()`, which tests structure
the bar does not look at — gap-free buffer index, no duplicate indices,
contiguous 1024/1024 phase blocks, 512×4 group blocks, all 256 `dbg_ctxor`
values, and `dbg_sample` statistics within ±4 reference SDs. It **never
overrides admissibility in either direction**; it is reported beside it.

| capture | readback | in family | `dbg_sample` mean / sd | ctxor values |
|---|---|---|---|---:|
| `run09` (reference) | direct | YES | 2860.52 / 2.016 | 256 |
| **`run15`** | **salvaged** | **YES** | **2859.56 / 1.895** | 256 |
| `run19` | direct | YES | 2859.21 / 1.956 | 256 |
| `run02` | direct | NO (and inadmissible) | 2858.83 / 1.974 | 256 |

**The salvaged capture sits between the two directly-read ones on every axis.**

**The check was proven to have teeth, not merely asserted.** Two synthetic
captures in `tests/unit/test_capture_repair_4c.py` are constructed to **pass
`admissibility()`** — 2048 strobes, exactly 1024/1024 — and must still be
rejected: one with a duplicated and a skipped buffer index (the signature of an
upload that dropped a chunk and repeated another), one with the phase blocks
interleaved rather than contiguous. Both are caught. Without those, gate C4
would be an assertion rather than a check. `run02` is the natural negative
control on real data: it is in family on every axis except the two the missing
strobe breaks.

## 11.5 §2.2 was NOT built, and that is a decision, not an omission

The plan made §2.2 (re-arm pre-triggered arms instead of reprogramming) second,
and said to **do §2.1 first and re-measure**, because it might disappear once
§2.1 landed. It was re-measured, and it did **not** disappear — it got worse:
**6 of 10 arms** came up pre-triggered in item (4c), against 4 of 12 in (4b).

It was still not built, for a reason that survives the measurement: **a
pre-triggered arm is detected at arming and costs no press.** It costs a ~15 s
reprogram, and arms were not the binding constraint — 16 arms remained against
11 presses. Running more arms was strictly cheaper than writing and validating
new recovery code on the one board the project has. Had the arm budget been the
scarce side, the trade would have gone the other way.

**This leaves §2.2 open as a genuine, unclaimed improvement**, and the observed
clustering (pre-triggered arms follow other arms; 20 and 22 wedged around them)
is unexplained. It is carried to `FUTURE_WORK.md`, not silently closed.

## 11.6 Gates

| # | gate | outcome |
|---|---|---|
| **C1** | repair script writes to `reports/repair_runs` only; `timed_runs/`+`factor3_runs/` byte-identical; `timed_runs_validation.json` unchanged | **PASS** — `git status` clean on all three paths; `validate_timed_runs.py --check` re-verified "matches the recomputed result"; pinned by a test |
| **C2** | every arm reported, **and every recovery attempt and its outcome** | **PASS** — all 10 arms in §11.2 and in `timing.csv`; every attempt in `repair_runs/recovery.csv`, failures included; two tests pin it |
| **C3** | anything called admissible is 2048 rows, 1024/1024, censused by the **imported** bar; never relaxed | **PASS** — bar still imported from `attacked_capture_s3_phase_split.admissibility()`; the salvaged capture met it unmodified |
| **C4** | a recovered capture is identical **in kind** to a normally-read one | **PASS** — §11.4, and the check is demonstrated to reject two captures that pass the bar |
| **C5** | new captures are an **ADDITIONAL** set; `CANONICAL_SIX` unchanged; nothing pooled | **PASS** — §11.3; test-pinned in both `test_attacked_capture_4b.py` and the new file |
| **C6** | suite does not regress from 684; tests may be ADDED, none deleted/skipped/xfailed/relaxed | **PASS** — see §11.7 |
| **C7** | five md5s unchanged before AND after | **PASS** — `vlsi/sca/ep2_guard.py`, both ends |
| **C8** | nothing promoted; no `setx`; band never armed | **PASS** |

## 11.7 Verification

Re-run after all edits — full suite, `verify_v5_gates`, `verify_g10_pjdl_closure`,
`verify_workstream_d` (**without** `--fast`), `ep2_guard.py`. Numbers in
`current_state.md`.

## 11.8 Artefacts

| path | what |
|---|---|
| `vlsi/syn/vivado/v84_ila_repair.tcl` | the salvage ladder (S1→S4), press cap, JTAG-frequency restore, `RECOVERED` outcome |
| `vlsi/reports/repair_runs/recovery.csv` | **new** — every salvage attempt, stage, elapsed time and result |
| `vlsi/reports/repair_runs/run15.csv` | **the salvaged admissible capture** |
| `vlsi/reports/repair_runs/run19.csv` | the directly-read admissible capture |
| `vlsi/sca/census_repair_runs.py` | `capture_shape()` + `family_check()` (gate C4), `RECOVERED` press accounting, salvage block |
| `vlsi/reports/repair_runs_census.json` | regenerated: 22 arms, 7 presses, 3 admissible, salvage and family blocks |
| `tests/unit/test_capture_repair_4c.py` | 16 added tests: the no-reprogram-during-salvage invariant, ladder ordering, the two teeth tests, arm and recovery accounting |

# ATTACKED-BOARD CAPTURE — close-out item (4)

**Status: OPEN, planned 2026-08-06. Not started.**
Predecessor: item (3), `QUEUE_VOLUME_RESULT.md`, closed at `e2a810b` (+ `1514c1b`, `9be95b0`).
Order: item (4) → §2.7 production CA → §2.6/§2.8 (funded or documented) → batched
promotion → live traffic. **One item per session: execute this, close it out, stop.**

---

## 1. The question

**Every real capture in this project is benign traffic.** Six Nexys A7-50T captures, plus
the sixteen arms of item (3) — all of it the board running its own AES campaign
undisturbed. Every attack number in the project, without exception, comes from a
**SYNTHETIC** cohort: AM-CPA, PJDL, SSEM-PN, the markov glitch, the ten novel vectors,
every row that ever moved the triage band.

So the detector's headline claims rest on synthetic attacks, and `docs/security_audit_report.md`
already says so in the risk register. Item (4) is the one evidence gap that **money does not
block** — the board is in hand and the operator is available.

The deliverable is **not** "the detector caught an attack". It is: *when a real board is
genuinely disturbed, what does the deployed v6 path actually output, and does any of it land
where a human would have to adjudicate it?*

---

## 2. THE FRAMING TRAP — read this before designing a stimulus

Two ways to waste the session, both easy:

**(a) An obvious attack proves nothing.** If the stimulus is violent enough — yank the
supply, heat the die until it browns out — the model will flag it at margin ~1.0 and the
capture teaches you nothing you did not already know. The band lives between the confident
answers. **The target is AMBIGUOUS real traffic**, near the decision boundary. Design the
stimulus to be *dialable*, and sweep it, exactly as `AMCPA_LOW_DEPTH_FRONTIER_RESULT.md`
swept modulation depth. A single amplitude is not a result.

**(b) The stimulus you can actually apply is severely constrained, and pretending otherwise
is the failure mode.** **No re-synthesis** — the committed `v84_ila.bit` is the artefact
behind the project's strongest patent evidence, and `QUEUE_VOLUME_PLAN.md` §3 forbids
rebuilding it. That rules out every in-fabric attack: no injected glitch FSM, no software
trigger, no clock manipulation, no new stimulus mode. Whatever is done must come from
**outside the bitstream** or from **re-purposing what the bitstream already does**.

Be honest about which of these an inventory actually yields. **"The attacked corpus
obtainable on this host without new gear is limited to X, and vectors Y and Z stay
SYNTHETIC until lab gear arrives" is a legitimate and valuable close** — it converts a
vague evidence gap into a costed procurement item, which is exactly what §2.6 and §2.8
already are. Do not manufacture an attack to avoid writing that sentence.

---

## 3. Task S0 — the stimulus inventory (do this FIRST, it gates everything)

Enumerate, in the result document, every disturbance reachable **without re-synthesis and
without buying anything**, and for each: what it physically does, whether it is dialable,
and whether it is honestly an *attack* or merely *benign stress*.

Known starting points, none of them yet verified as usable:

| candidate | what it is | dialable? | attack or stress? |
|---|---|---|---|
| The fixed-vs-random campaign itself | The committed FSM already emits a **TVLA/DPA acquisition pattern** — the canonical first-order DPA setup. Already captured and already detected | phase counts are frozen in RTL | **attack** (acquisition-side), already in hand |
| RO-induced EMI | The design's own ring oscillators corrupted **8 of 16** JTAG readbacks in item (3). That is a real, measured, in-band EM disturbance | not directly | ambiguous — document it |
| Thermal | Sustained load / external heat. G5 thermal is an existing evaluation axis | yes, crudely | **stress**, not attack |
| Supply perturbation | Powered hub under load, peripheral hot-plug, cable quality | yes, crudely | **stress** — and note this is the **VRIPPLE** cohort, where a *false alarm* is the failure, not a miss |
| EM probe / injection | Near-field probe, glitcher | yes | **attack** — **needs gear, cost it, do not fake it** |

**Gate S0:** the chosen stimulus is written down with (i) what it physically perturbs,
(ii) how it is dialed, (iii) at least **three** levels including one expected-null, and
(iv) an explicit `attack` / `stress` label that carries into every report row. If nothing
in the inventory is honestly an attack, **say so and stop at S0** — that is the finding,
and §6 stuck-protocol applies.

---

## 4. Task S1 — the positive control, BEFORE any board time

**`§4.8 CLOSED — the band is INERT on real silicon`** is the precedent that matters:
0/183 offline and 0/123 live, margins pinned ~1.0, and the reason it took so long to
believe was that `enqueue()` had no producer at all. **A zero-expected result is worthless
without a positive control.**

So before the board is touched: prove the scoring path can produce a non-zero queue at all.
Feed a SYNTHETIC cohort known to fall in the band through the *same* code path the real
captures will use, and show it enqueues. Only then is a real-silicon zero meaningful.

**Gate S1:** the positive control enqueues > 0 items through the identical path, and the
command that produced it is in the result document.

---

## 5. Task S2 — the board campaign

Reuse `vlsi/syn/vivado/v84_ila_timed.tcl` and `vlsi/sca/validate_timed_runs.py` unchanged;
both are item (3) by-products built for exactly this.

- **Target 6 admissible captures** across the stimulus levels of S0, ideally paired: same
  level, one undisturbed and one disturbed, so the comparison is within-board.
- **Yield was 31 % (16 arms → 5).** Budget **~3 arms per good capture, ~20 arms total**, and
  say so up front — the operator's time is the real cost here.
- **Validate every capture by strobe count**: admissible only at **2048 rows with `dbg_phase`
  splitting 1024/1024**. `validate_timed_runs.py --check` now exists and does not write.
- **Report every corrupted and inadmissible arm.** Never silently drop one.

**Gate S2:** ≥ 4 admissible captures spanning ≥ 2 stimulus levels, with the full arm log
including failures. Fewer than 4 ⇒ record what was obtained and go to §6.

---

## 6. Task S3 — score it through the LIVE path

Score the captures with `vlsi/sca/v5rs_bridge.py` on the **deployed** configuration —
`ZT_MODEL_VERSION=v6`, `ZT_WINDOW_ALERT=10:3`, RAW front-end **OFF** — and report:

1. Per-window class and margin distribution, disturbed vs undisturbed.
2. **How many windows land inside the triage band** — computed, with the band **NOT armed**.
3. Whether the disturbed captures move the margin at all relative to the paired benign ones.
4. Everything labelled **REAL**, and the benign-vs-disturbed split explicit.

Expect the margins to be pinned near 1.0 again. **If they are, that is a real result about
real silicon**, and it strengthens the §4.8 finding rather than repeating it — provided S1
proved the path can fire.

**Gate S3:** margins reported for every admissible capture; band occupancy computed;
nothing armed; `--frontend` left off (it measured benign FP 1.0000 on this host).

---

## 7. Out of scope — do not do these

- **Do not re-synthesise anything.** No new bitstream, no software trigger, no added probe.
- **Do not arm `ZT_TRIAGE_BAND`.** Arming is live traffic, the last step of the project.
- **Do not arm `ZT_RAW_FRONTEND`** (benign FP 0.0000 → 1.0000 on this host).
- **Do not `setx ZT_BOARD_SERIAL`** — the registry works now, so on a board-less scoring
  path it would *apply* the front-end instead of failing closed.
- **Do not re-tune the band** to make a real capture land in it (invariant I5).
- **Do not fix the v84 UART byte-drop** — recorded, not fixed, deliberately.
- **Do not damage the board.** No over-volting, no sustained thermal abuse, nothing
  irreversible. It is the only board the project has, and §2.8 already says so.
- **Promote nothing.** Item (2)'s answer stands: (a) promote nothing yet.
- Do not start §2.7, §2.6, §2.8 or item (5).

---

## 8. Gates

| # | gate |
|---|---|
| **A1** | Stimulus inventory written, chosen stimulus dialable with ≥ 3 levels, `attack`/`stress` labelled |
| **A2** | Positive control fires > 0 through the identical scoring path |
| **A3** | ≥ 4 admissible captures (2048 rows, 1024/1024), ≥ 2 stimulus levels, every failed arm reported |
| **A4** | Margins + band occupancy reported per capture, band **not armed** |
| **A5** | Every row labelled REAL vs SYNTHETIC and disturbed vs undisturbed |
| **A6** | Suite does not regress — **659 passed / 0 failed** baseline. Tests may be ADDED; none deleted, skipped, xfailed or relaxed |
| **A7** | Five md5s unchanged before AND after, via `vlsi/sca/ep2_guard.py` |
| **A8** | Nothing promoted; no `setx`; the five 2026-08-04 untracked files untouched |

---

## 9. Traps

**Board and ILA** (all measured in item (3), all still true):

- The property is **`STATUS.CORE_STATUS`**, not `CORE_STATUS` — a bare `get_property` raises
  `Labtoolstcl 44-155`, and wrapped in a `catch` it fails silently. It cost a whole batch.
- **`STATUS.SAMPLE_COUNT` is frozen between refreshes.** Set **`CORE_REFRESH_RATE_MS 10`
  before arming** or any timing derived from it measures the refresh period.
- The ILA **stores its trigger-position sample** even when the capture qualifier is false:
  2048 rows split **1025/1023** with one `dbg_strobe=0`. Three captures died this way.
  **Exclude them; never relax the bar.**
- **A stale FULL on the first poll after arming** means the previous arm wedged the readback.
  Reprogram; do not trust the data.
- **Press BTNU (M18) AFTER the arm, not before** — prompt, wait ~5 s, then press. Arm 23
  triggered at arming (`arm→trig = 5 ms`) and was inadmissible.
- **BTNU only — NEVER CPU-RESET (C12).** Reset aborts the campaign and still reads back
  "clean" with zero encryptions. Validate by strobe count, always.
- **Leave JTAG at 1 MHz.** It is what makes readback survive the RO EMI.
- Vivado 2025.2 is at `F:\2025.2\Vivado\bin` — not on PATH, not on C:.

**Host and repo:**

- `promotion_suite_under_flag.py` without `--full` starts from an empty dict, so `--cases X`
  **discards every other case** in its tracked report. Back it up first.
- `verify_workstream_d.py` rewrites a tracked JSON and `--fast` downgrades check 1 to
  SKIPPED. Run it **without** `--fast`. Its baseline is now **659**, refreshed at `9be95b0`.
- `get_inference_engine` and `IdentityManager` are `lru_cache` singletons that resolve flags
  once in `__init__` — **every flag scenario needs its own child process**. Reuse
  `models/robustness/promotion_flag_probe.py`; do not re-invent it.
- KNOWN FLAKE: `tests/unit/test_ai_inference.py::test_single_latency_under_target` (p99 over
  50 samples == max under concurrent load). Re-run in isolation; do not relax the bar.
- PowerShell 5.1: **no `&&` or `||`**. Write a real `.py`/`.ps1` and run it by path — piping
  through PowerShell injects a UTF-8 BOM that breaks `json.load`.
- `git commit -m` with a long message gets parsed as pathspecs. Use `git commit -F <file>`.
- Never run `train_model_v5.py --stage calib|adv` casually — it clobbers 6 deployed
  artefacts. Back up with a `trap restore EXIT`, and never pair a trailing `&` with the Bash
  tool's `run_in_background` (it kills the trap silently).

---

## 10. Stuck protocol

- **If S0 yields no honest attack stimulus** — write that as the finding, cost the gear that
  would (near-field probe / glitcher), file it beside §2.6 and §2.8 as a procurement item,
  and stop. Do not substitute benign stress relabelled as an attack.
- **If the board will not enumerate, or the arms come back corrupted past the budget** —
  record the attempt log, report what was obtained, and stop. Do not invent a capture.
- **If the disturbed captures are indistinguishable from benign** — that is a *result about
  real silicon*, not a failure, provided A2 held. Report it plainly next to the §4.8 finding.
- **If something disagrees with a committed number** — capture the evidence and write up the
  real cause. **Never adjust a derivation or a bar to make a gate close.**
- Never self-promote. Nothing serves traffic without the user's explicit sign-off.

---

## 11. Close-out

1. `ATTACKED_CAPTURE_RESULT.md` — the answer in the first four lines, then the inventory,
   the positive control, the arm log, the margins, the finding, the gates.
2. Evidence JSON under `vlsi/reports/`; captures under `vlsi/reports/`.
3. `FUTURE_WORK.md` row 37 ⬜ → ✅ with the result; advance the close-out list to §2.7.
4. Update `current_state.md` (terse), `RESUME_PROMPT.md` top box, `vlsi/ENG_NOTES.md` (long).
5. Re-run the suite and `ep2_guard.py` **after** all edits.
6. Commit locally with `git commit -F`. **LOCAL ONLY — never `git push`.**
7. **Stop.** One item per session.

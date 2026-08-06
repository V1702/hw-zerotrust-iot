# QUEUE VOLUME — plan of record (close-out item (3))

Written **2026-08-06**, immediately after `config/boards.yaml` was repaired (`44b8e90`)
and close-out item (2) was answered **(a) promote nothing yet** (`a057cc5`).

This is the **next** FUTURE_WORK item under the user's ordering: *work every remaining
item and land its fixes → then promote + deploy as one batch → then live traffic, last.*
Item (4), the attacked-board capture, is **not** in scope here. Neither is arming
`ZT_TRIAGE_BAND`, and neither is live traffic.

**Read `FUTURE_WORK.md` §6 (standing invariants) before executing. They all apply.**

---

## 1. The question, stated exactly

`FUTURE_WORK.md` row 32 has been 🟨 since §4.8 closed:

> **§4 queue VOLUME** — windows/board/day **UNMEASURED**.

§4.3 requires the operating band be judged against a **volume** — items landing in the
human adjudication queue per board per day. Step 0 measured the **rate** (the *fraction*
of traffic that quarantines). Rate × cadence = volume, and the cadence has never been
measured. `models/robustness/triage_queue_volume.py` already exists and already converts
any cadence into items/board/day; it prints a table precisely because the one input it
needs does not exist.

**§4.8 did not yield it, and no number was invented.** The `elapsed_s` there
(123 windows / 0.675 s) is *host serving throughput on a replayed capture* — how fast
this PC scores windows — not how fast a board emits them. Those are different numbers and
conflating them is the single easiest way to get this item wrong.

---

## 2. What is already true, and must not be re-derived

- **Rates are measured and committed.** `vlsi/reports/triage_band_verify.json`, at the
  deployed band and the deployed 10:3 consensus. Per window, tumbling:
  `benign_plain` **0.00000** · `benign_mixture` **0.00667** · `benign_vripple_s1.0`
  **0.04645**. `triage_queue_volume.py` **reads** these; it does not retype them, and
  neither should you.
- **The real-silicon queue rate is 0** — 0/183 offline, 0/123 live (§4.8), 95% upper
  bound **2.0%** of windows. So the volume answer is bounded above no matter what the
  cadence turns out to be. This item is not load-bearing for safety; it is load-bearing
  for *staffing*.
- **The windowing is fixed and committed.** `vlsi/sca/v5rs_bridge.py`: `WIN_LEN=128`,
  `WIN_STRIDE=64`. One window per 64 encryption strobes in steady state.
- **The board is reachable.** FTDI 0403:6010 present, Vivado 2025.2 at
  `F:\2025.2\Vivado\bin`, `vlsi/syn/vivado/v84_ila.bit` + `v84_ila.ltx` on disk, JTAG
  serial `210292B578F2A` — the same serial `config/boards.yaml` is now keyed on.

---

## 3. THE FRAMING TRAP — read this before measuring anything

**The board's strobe cadence is throttled by a UART frame that a fielded node would not
have.** `vlsi/rtl/top/v84_fpga_top.sv` sends 7 bytes per encryption through
`uart_tx #(.CLK_HZ(25_000_000), .BAUD(115_200))` and the FSM **blocks** in `S_SEND` /
`S_WAIT_TX` until they are clocked out — on this host the UART line is dead, but the
transmitter still runs and `tx_ready` still gates the FSM. `DIV = 25e6/115200 = 217`
clocks/bit × 10 bits × 7 bytes = **15 190 clocks ≈ 607.6 µs**, against ~40 clocks of
actual AES + sensor work. The campaign is ~**97% UART wait**.

So a timed campaign measures **the characterisation harness**, not a deployment. Two
consequences, both mandatory:

1. Every number produced here is labelled **HARNESS CADENCE (REAL silicon, UART-throttled
   test wrapper)** — never "the fielded cadence".
2. Chasing precision past a few percent buys nothing, because the quantity being measured
   is not the quantity that would govern a deployment. **Do not re-synthesise the
   bitstream to add a timestamp probe.** That rebuilds the artefact behind the project's
   strongest patent evidence to sharpen a number that is the wrong number anyway.

**The decision-relevant output is therefore not a single cadence.** It is §6's L3: the
**maximum cadence at which the queue stays adjudicable**, with the harness point and the
plausible fielded points both marked on it.

---

## 4. Why the derivation is admissible evidence, not a guess

The campaign FSM is **fully deterministic**: fixed key, fixed `GATE_LEN=24`, fixed
`SENSOR_WINDOW=8`, an iterative AES-256 with fixed round latency, a fixed 7-byte frame,
and **no data-dependent stalls anywhere in the loop**. Every state has a known cycle count
at a known 25 MHz clock (100 MHz ÷ 4 via `div_cnt[1]` + BUFG). The strobe period is a
constant of the committed RTL, not a distribution to be sampled.

That makes the exact per-encryption cycle count **derivable from source**, and the board
run a **validation** of the derivation rather than the sole source of it. This is the
honest way to get a number here, and it is why L2 below is allowed to be coarse.

---

## 5. Out of scope — do not do these

- **Do not arm `ZT_TRIAGE_BAND`.** Volume is computed, not observed. Arming is §4.8/live
  traffic, and live traffic is the last step of the project.
- **Do not arm `ZT_RAW_FRONTEND`** (measured catastrophic on this host: benign FP
  0.0000 → 1.0000), and do not `setx ZT_BOARD_SERIAL` — the registry now *works*, which
  on a board-less scoring path means it would *apply* the front-end rather than fail
  closed. Both stay unset. **Promote nothing.**
- **Do not start item (4)**, the attacked-board capture. If BTNU is being pressed anyway
  it is tempting to fold it in; don't — it is its own item with its own evidence bar.
- **Do not re-tune the band** to make a volume look acceptable (invariant I5). If the
  volume is not adjudicable at some cadence, *that is the finding*, and what to do about
  it is the user's call.
- **Do not touch the ep2 re-graft**, and do not commit the five untracked 2026-08-04
  files (`verify_v6_deployment_readiness.py` + its result JSON,
  `models/robustness/custom_unseen_attack_v6.py`, two reports under
  `models/robustness/reports/`). They are not yours.

---

## 6. The work, in three legs

### L1 — derive the strobe cadence exactly, from the committed RTL

New: `vlsi/sca/campaign_cadence.py` (read-only; no model, no training, no artefact).

It walks the `v84_fpga_top` FSM loop and reports, per encryption, the cycle count of each
state — `S_START`, `S_WAIT_DONE`, `S_WAIT_SAMP`, `S_SEND`, `S_WAIT_TX`, `S_NEXT` — plus
the once-per-phase `S_WARMUP` (256 cycles) and the two-phase 2×1024 structure. **Each
constant must be sourced by `file:line`** from the RTL — `GATE_LEN`, `SENSOR_WINDOW`,
`DIV`, `N_FIXED`, `N_RANDOM`, the `div_cnt[1]` divider, and the AES round latency read out
of `vlsi/rtl/crypto/aes256_core.sv`. A constant that cannot be pointed at is a constant
that gets a stated bound instead, and the bound is carried through to the answer as an
interval.

Output → `vlsi/reports/campaign_cadence.json`: cycles/encryption, strobe period,
strobes/s, seconds for a 2048-strobe campaign, and windows/s at `WIN_STRIDE=64`.
**Expected ≈ 0.61 ms/encryption, ≈ 1.6 kstrobes/s, ≈ 1.25 s/campaign, ≈ 26 windows/s** —
written here so that a wildly different result is visible as a *disagreement* rather than
being quietly accepted. It is a prediction, not a target: if the derivation disagrees,
**the derivation wins and this line is what was wrong.**

### L2 — validate against the board (one campaign, coarse, honest error bars)

`vlsi/syn/vivado/v84_ila_timed.tcl` — a copy of `v84_ila_multicapture.tcl` with the
capture wrapped in `clock milliseconds` timestamps and the CSV written to
`vlsi/reports/timed_runs/`. **The RTL and the bitstream are untouched.**

The measurable interval is *arm → ILA full*, which includes the human's reaction time
before BTNU. At a ~1.25 s campaign that reaction is a **large** fraction of the total, so
this leg is a **sanity check, not a precision measurement**, and its gate is set
accordingly (G2). Reduce the reaction component by pressing BTNU promptly on the printed
prompt, take **3 runs**, and report the **minimum** elapsed as the tightest upper bound on
the true campaign duration — the minimum is the run with the least human latency, and the
true duration can only be shorter. Report all three, not just the minimum.

Validate the capture by **strobe count**, never by exit code: a run is admissible only if
its CSV holds **2048 rows** with `dbg_phase` splitting 1024/1024. A `reset_hw_ila` that
returns cleanly with zero encryptions has happened on this board before.

**BTNU (M18) only. Never CPU-RESET (C12)** — reset aborts the campaign and still reads
back "clean" with zero encryptions (4/8 vs 0/8, recorded in memory and ENG_NOTES).
Expect ~50% of runs to be corrupted by RO-induced EMI on the capture clock; the
multicapture script already recovers from this, so budget ~6 arms for 3 good runs.

### L3 — the answer, and the number that is actually decision-relevant

1. `python models/robustness/triage_queue_volume.py --windows-per-day <L1 value>` for the
   harness cadence, labelled as such — both `--semantics tumbling` (Step 0's published
   figure) and `sliding` (the deployed engine's deque).
2. **Invert it.** New: `--max-cadence-for <items_per_day>` in `triage_queue_volume.py`,
   reporting the highest windows/day at which each cohort's queue stays under an
   adjudication budget. Report at **20 items/board/day** (one analyst, a few minutes each)
   and at **100/day**. This is the deliverable: *how fast can a board be polled before the
   queue stops being adjudicable*, which is a question a deployment can actually act on.
3. Apply the §4.8 **real** rate — 0 observed, 95% upper bound **2.0%** — as the
   real-silicon row alongside the SYNTHETIC cohort rows. **Label every row SYNTHETIC or
   REAL.** The real row is an upper bound, not a measurement of a positive rate, and must
   say so.
4. Write `vlsi/reports/queue_volume.json` and a short `QUEUE_VOLUME_RESULT.md`.

---

## 7. Gates — all must pass, none may be waived

| # | Gate | Pass condition |
|---|------|----------------|
| **G1** | Derivation is sourced | Every constant in `campaign_cadence.json` carries a `file:line`, or an explicit stated bound. No unsourced number. |
| **G2** | Board agrees with the derivation | ≥1 admissible run, and **min(elapsed) ≥ derived campaign duration** (arm→full can only exceed it) **and** min(elapsed) ≤ **4×** derived. A miss by more than 4× means the model of the loop is wrong — stop and find out why. |
| **G3** | Captures are real | Every run counted has **2048 rows**, `dbg_phase` 1024/1024. Corrupted runs are *reported and excluded*, never silently dropped. |
| **G4** | Volume is answered both ways | `queue_volume.json` carries the harness-cadence volume **and** the max-adjudicable-cadence inversion, tumbling and sliding, with SYNTHETIC/REAL labels on every row. |
| **G5** | Suite does not regress | `pytest` **644 passed / 0 failed**. Tests may be ADDED (expected for the new `--max-cadence-for` path). None deleted, skipped, xfailed or relaxed. |
| **G6** | Five md5s unchanged | `python vlsi/sca/ep2_guard.py` → ALL FIVE UNCHANGED, **before and after**. "exit 0" is not evidence. |
| **G7** | Nothing promoted | No `setx`. All eight flags unset at process, User and Machine scope (`ZT_TRIAGE_UI=1` remains the one authorised exception). `git status` reviewed; the five 2026-08-04 untracked files untouched. |

---

## 8. Traps

- **`promotion_suite_under_flag.py` without `--full`** starts from an empty dict, so
  `--cases X` **discards every other case** in its *tracked* report. Back it up before any
  subset re-run. (Found the hard way on 2026-08-06.)
- **`verify_workstream_d.py` rewrites a tracked JSON**, and `--fast` downgrades check 1 to
  SKIPPED, overwriting committed 4/4 evidence. Run it **without** `--fast`; `git checkout`
  the result file **only if nothing but the timing string moved**.
- **Singletons.** `get_inference_engine` and `IdentityManager` are `lru_cache`'d and
  resolve flags once in `__init__`. Every flag scenario needs its **own child process** —
  reuse `models/robustness/promotion_flag_probe.py`, do not re-invent it.
- **KNOWN FLAKE** `tests/unit/test_ai_inference.py::test_single_latency_under_target`
  (p99 over 50 samples == max, under concurrent load). Re-run in isolation; **do not
  relax the bar**.
- **PowerShell 5.1**: no `&&`, no `||`. Write a real `.py`/`.ps1` and run it by path —
  piping through PowerShell injects a UTF-8 BOM that breaks `json.load`. Use
  `git commit -F <scratchpad file>`; a long `-m` gets parsed as pathspecs.
- **Vivado is on `F:`**, not `C:`, and is not on the default PATH for every shell.
- **The board's JTAG frequency is force-set to 1 MHz** by the existing scripts. Leave it
  there; it is what makes the readback survive the RO EMI at all.

---

## 9. Stuck protocol

- **The board will not enumerate / the capture is corrupted 6 times running.** L1 still
  stands on its own — it is a derivation from committed RTL, not a measurement. Record
  G2 as **NOT MEASURED** with the attempt log, ship L1 + L3, and say plainly in the result
  that the board leg is owed. Do **not** substitute a plausible-looking wall-clock number.
- **The derivation and the board disagree by more than 4×.** Stop. That means the FSM loop
  is not what §3/§4 says it is. Capture the evidence, write up the real cause, and stop —
  a wrong model of the harness is a more valuable finding than a volume number.
- **The volume turns out not to be adjudicable at any plausible cadence.** That is a
  legitimate outcome and it is the finding. Report it, propose sampling or batching as
  options, and **put it to the user** — do not re-tune the band (I5) and do not pick the
  sampling policy on the user's behalf.
- **Anything requires promoting a flag to measure.** Stop and ask. Nothing serves traffic
  without the user's explicit sign-off.

---

## 10. Close-out

1. `vlsi/reports/campaign_cadence.json` + `queue_volume.json` written, all rows labelled.
2. `QUEUE_VOLUME_RESULT.md` — the number, the inversion, the harness-vs-fielded caveat.
3. `FUTURE_WORK.md` row 32 🟨 → ✅ (or → an honest 🟨 with G2 owed, if §9 leg 1 fired),
   and the close-out list advanced: item (3) done, **item (4) the attacked board is next**.
4. `current_state.md`, `RESUME_PROMPT.md` top box, `vlsi/ENG_NOTES.md`, and
   `vlsi/BUGS_FIXED.md` if anything was actually broken.
5. G6 re-run **after** all edits. Commit locally with `git commit -F`. **Never push —
   there is no remote and there never will be one.**
6. **Stop.** One item per session. Item (4) needs its own kickoff.

---

## 11. Kickoff prompt for a fresh session

> Resume the Hardware Zero-Trust IoT project. Repo root = CWD, branch main. **LOCAL ONLY
> — no git remote exists and there never will be one. Never git push.** THIS SESSION'S
> JOB: close-out item (3), queue volume. The spec is `QUEUE_VOLUME_PLAN.md` — read it in
> full, including §3 (the UART-throttling trap) and §5 (out of scope), and follow it. L2
> needs me to press BTNU on the board; prompt me and wait. One item, then stop.

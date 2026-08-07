# CAPTURE REPAIR — close-out item (4c). Board work only.

**Status: EXECUTED 2026-08-07 — GOAL MET, 3 of 3 admissible.** Result:
`ATTACKED_CAPTURE_RESULT.md` **§11**. §2.1 landed and is confirmed on silicon;
**§2.2 was deliberately not built** and is carried to `FUTURE_WORK.md` §2.9
(§11.5 has the reasoning). Predecessor: `ATTACKED_CAPTURE_RESULT.md`
§10.1 (item 4b task R1), commit `7bc492b`.

## 0. The one-line goal

**Two more fully-admissible captures**, so that `run09` plus two others form a
fully-admissible set of three — and, with the item-(3) five, a defensible
fully-admissible corpus that does not depend on the canonical six's three
defective members.

This is **board work only**. No new analysis, no new metric, no re-scoring.

## 1. Where item (4b) got to, and why it stopped

12 arms → **1 admissible** (`run09`, 2048 strobes, 1024/1024). Target was 3.

| outcome | arms | cost a press? |
|---|---:|---|
| CAPTURED, admissible | **1** | yes |
| CAPTURED, inadmissible (1024/1023) | 1 | yes |
| CORRUPTED (`Labtools 27-3176`) | **3** | **yes** |
| PRE-TRIGGERED (skipped at arming) | 4 | no |
| WEDGED (skipped at arming) | 3 | no |

**Only 5 arms cost a press. Three of those five died to RO-EMI readback
corruption** — that is the binding constraint, and item (4b) changed nothing about
it. Yield per press was 20 %; item (3)'s 31 % per-arm was not reproduced.

**Do not re-litigate the close.** Item (4b) closed legitimately: the R2 footnote is
the recorded mitigation and the plan sanctioned that in advance. 4c is an
*improvement*, not a correction.

## 2. The two engineering fixes, in priority order

### 2.1 SALVAGE THE CORRUPTED READBACK — this is the whole item

**The insight:** when `Labtools 27-3176` fires, the operator has *already pressed*
and the campaign has *already run and filled the ILA buffer*. Only the **JTAG
readback** failed. The current script's recovery path then does
`close_hw_target` → reconnect → **`program_hw_devices`** → `continue`, which
**reconfigures the fabric and destroys the very data it was trying to read.**

So each corruption throws away a press that had already succeeded. Fixing this
alone could roughly triple the effective yield per press.

**The fix, in escalating order, and NEVER reprogram until all of it has failed:**

1. Retry `upload_hw_ila_data` + `write_hw_ila_data` **N = 3** times with a short
   back-off. The buffer is still full; the JTAG transaction is what failed.
2. If that fails, `close_hw_target` / `open_hw_target` (reconnect the *link*),
   re-acquire the `hw_ila` handle, and retry the upload — **still without
   `program_hw_devices`**.
3. Optionally drop `PARAM.FREQUENCY_HZ` to **500 kHz** for the retry only. 1 MHz is
   what makes readback survive the RO EMI at all; slower should survive more of it.
   This is an **instrument** setting, not a design change.
4. Only if all of the above fail: log CORRUPTED, reprogram, and move on — the arm is
   genuinely lost.

**Gate:** at least one arm that first raises `27-3176` must be recovered and pass
the census, or the finding is "the buffer is not readable after the fault" — which
is itself a publishable apparatus result and closes this line honestly.

### 2.2 CONVERT PRE-TRIGGERED ARMS FOR FREE

4 of 12 arms came up with `SAMPLE_COUNT > 0` at arming, which is arithmetically
doomed to 1024/1023 (§10.1). They are correctly skipped without a press, but they
still burn a budget slot and a ~15 s reprogram.

**Try, before reprogramming:** `reset_hw_ila` → `run_hw_ila` → settle → re-poll,
up to 3 times. If the ILA comes up clean, the arm is usable and cost nothing. Only
reprogram if re-arming will not clear it.

**Observed pattern worth checking:** pre-triggered arms clustered *after* corrupted
ones (05 after 03; 07, 08 after 06; 12 after 11). If 2.1 lands, this may largely
disappear on its own — so **do 2.1 first and re-measure before building 2.2.**

## 3. Budget and the stuck protocol

* **20 arms maximum**, and **12 presses maximum** — the press count is the real
  budget because it is the operator's time. Stop at whichever comes first.
* Stop early the moment **2 new admissible captures** exist. The goal is not "use
  the budget".
* If the budget is exhausted short of 2: **record the arm log, report what was
  obtained, stop.** Do not ask for more presses. "The corruption rate is the
  binding constraint and it is not fixable without new gear" is a legitimate and
  complete close — §6's P1–P4 already cost that decision.

## 4. Gates

| # | gate |
|---|---|
| **C1** | `v84_ila_repair.tcl` still writes to `reports/repair_runs` **only**. `timed_runs/` and `factor3_runs/` byte-identical afterwards; `timed_runs_validation.json` unchanged; `validate_timed_runs.py --check` still matches |
| **C2** | Every arm reported — captured, inadmissible, corrupted, wedged, pre-triggered, **and every recovery attempt and its outcome**. Nothing dropped |
| **C3** | Anything called admissible is **2048 rows, `dbg_phase` 1024/1024**, censused by `vlsi/sca/census_repair_runs.py`, which imports the bar from `attacked_capture_s3_phase_split.admissibility()`. **The bar is never relaxed** — a salvaged readback earns no leniency |
| **C4** | A recovered capture is proven **identical in kind** to a normally-read one: 2048 strobes, monotone `enc_id` coverage, sample statistics in family with `run09`. A salvaged readback that is subtly truncated must be caught, not trusted |
| **C5** | New captures are an **ADDITIONAL** set. `CANONICAL_SIX` still resolves to the same six files; nothing is pooled; every number says which set it is on |
| **C6** | Suite does not regress from **684 passed / 0 failed**. Tests may be ADDED; none deleted, skipped, xfailed or relaxed |
| **C7** | Five md5s unchanged before AND after, via `vlsi/sca/ep2_guard.py` |
| **C8** | Nothing promoted; no `setx`; band never armed on the host |

## 5. Traps — all measured, all cost something already

* **`v84_ila_timed.tcl` writes tracked files.** `reports/timed_runs/run<NN>.csv` and
  an appended `timing.csv`; `validate_timed_runs.py --check` recomputes
  `timed_runs_validation.json` from that directory **inside a committed test**. One
  new file there turns the suite red, and regenerating the evidence to fix it would
  look exactly like covering a regression. **Never point `OUTDIR` back.**
* **Vivado `-log`/`-journal` must come BEFORE `-tclargs`**, or they land in `argv`
  and silently break `CORE_REFRESH_RATE_MS`. The script now refuses a non-integer
  argument — do not remove that guard.
* **`STATUS.` prefix.** `STATUS.CORE_STATUS` / `STATUS.SAMPLE_COUNT`. A bare
  `CORE_STATUS` raises `Labtoolstcl 44-155` into a `catch` and costs the whole
  measurement.
* **`CORE_REFRESH_RATE_MS 10` before arming**, else `SAMPLE_COUNT` is frozen between
  refreshes and the poll measures the refresh period, not the campaign.
* **A `FULL` on the first poll must be re-read after a ~300 ms settle.** A genuine
  FULL cannot survive `program_hw_devices` + `reset_hw_ila` + `run_hw_ila`; an
  immediate read is the **status cache**. Two arms were wrongly condemned by this.
* **`SAMPLE_COUNT > 0` at arming ⇒ arithmetically doomed to 1024/1023.** Skip before
  asking for a press. This detects a doomed arm; it does **not** relax the bar.
* **The first `get_hw_targets` after a cold `connect_hw_server` returns EMPTY**
  (`Labtoolstcl 44-199`). That is not an absent board — retry (already implemented).
* **BTNU (M18) ONLY. NEVER CPU-RESET (C12)** — reset aborts the campaign and still
  reads back "clean" with zero encryptions. Validate by strobe count, always.
* **Prompt, wait ~5 s, then press.** A press landing at arming triggers on a stray
  strobe (the arm-23 signature, `arm→trig` a few ms).
* **Do not damage the board — it is the only one the project has.**

## 5a. Working tree

**The tree is clean as of 2026-08-07.** The five untracked 2026-08-04 files that had
survived six sessions were the user's own throwaway v6 readiness test run via an
external model; they were **deleted on the user's instruction** after their three
FAILs were checked and found spurious (two invented bars, plus raw ASCAD with no
domain adaptation — the documented raw-regime saturation). Nothing is owed here, and
that harness should not be resurrected.

## 6. Out of scope

Do not re-open item (4)'s NEGATIVE verdict · do not re-derive the stimulus
inventory · **do not re-synthesise anything** · do not touch the three defective
canonical captures (they are the evidence the defect was real) · do not arm
`ZT_TRIAGE_BAND` or `ZT_RAW_FRONTEND` · do not `setx ZT_BOARD_SERIAL` · promote
nothing · do not start §2.7.

## 7. Close-out

1. Fold into `ATTACKED_CAPTURE_RESULT.md` as **§11 "Item (4c) — the capture
   repair, second attempt"**, with the arm log, the recovery log and the gates.
2. Evidence: `vlsi/reports/repair_runs_census.json` (regenerated),
   captures under `vlsi/reports/repair_runs/`.
3. Update `FUTURE_WORK.md`, `current_state.md` (terse), `RESUME_PROMPT.md` top box,
   `vlsi/ENG_NOTES.md` (long).
4. Re-run the full suite, `verify_v5_gates`, `verify_g10_pjdl_closure`,
   `verify_workstream_d` (**no `--fast`**), and `ep2_guard.py` **after** all edits.
5. Commit locally with `git commit -F`. **LOCAL ONLY — never `git push`.**
6. Stop. One item per session. **§2.7, the production CA, is next and needs its own
   committed plan file first.**

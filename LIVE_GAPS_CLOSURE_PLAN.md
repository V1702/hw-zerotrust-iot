# LIVE-TRAFFIC GAPS — CLOSURE PLAN

Opened **2026-08-09**, immediately after the standing goal was met
(`LIVE_TRAFFIC_RESULT.md`). The live run left **two** open items that are **pure work and need
no hardware**, and the same session logged **two small hazards**. This plan closes all four.

**User instruction for this session (2026-08-09), and it overrides the standing one-item rule
and the "get my approval before executing" rule:** *"close all the gaps which were found during
the last session … and any new ones as well. Complete all of them. Leave only the ones which
require additional hardware. The ESP32 part is a future thing."* The plan is therefore committed
and **executed in the same session**, not held for approval.

## 0. Scope — what is in, what is deliberately out

| | item | in/out | why |
|---|---|---|---|
| **G1** | P3's four **dashboard payloads** (`dashboard_live` = 4×401) | **IN** | offline; the defect is the probe's own auth |
| **G2** | **per-window margin pairing** behind the low-margin/FP correlation | **IN** | offline re-score of the 25 **committed** capture CSVs |
| **G3** | the `timing.csv` **duplicate-run-index hazard** | **IN** | pure work, cheap, and the audit that saved it was luck |
| **G4** | untracked `models/robustness/reports/live_traffic_queue.sqlite` | **IN** | decide and state it; never commit a sqlite |
| — | §2.6 real HSM · §2.8 second board · §2.9 ILA pre-trigger clustering | **OUT** | money / hardware / only worth doing if a campaign is arm-limited |
| — | harness degradation mechanism; the +7 % inference creep | **OUT** | both need board time to separate; mechanism must not be asserted |
| — | alert-channel wiring (`ZT_ALERT_CHANNELS`), `CERT_OPTIONAL` device-route listener | **OUT** | both belong to the **batched promotion** / their own items |
| — | the pre-existing docstring-guard suite failure (761 / **1**) | **OUT, and named** | it is from the §3 v7 session, not the live run; both naive fixes are recorded as WRONG and the correct one (make the guard docstring-aware) belongs to whoever owns that gate |
| — | ESP32 | **OUT** | user, explicitly: a future thing |

## 1. Standing invariants that bind every task here

1. **NOTHING IS PROMOTED.** No `setx`. Every environment variable is set in
   `os.environ` of the running process only; rollback is process exit.
2. **The five md5s do not change.** `python vlsi/sca/ep2_guard.py` before and after.
3. **I5 — no bar, band or threshold is re-tuned** in response to anything measured here.
4. **No committed number is recomputed.** The live run's 775 windows / 5 FP / 0.645 % stand as
   committed. Everything produced here is **ADDITIONAL** and labelled as such. `CANONICAL_SIX`
   is not touched, nothing is pooled.
5. **SYNTHETIC vs REAL is labelled at every site.**
6. **The suite is run ALONE** (the two `test_single_latency_under_target` tests are wall-clock).
   Baseline at HEAD is **761 passed / 1 failed**, and that 1 is **pre-existing** — prove it with
   a stash if it is ever in doubt; do not "fix" it here.

## 2. Traps that will bite, taken from the ledger

- **`@lru_cache(maxsize=1)` on `get_inference_engine` / `get_feature_extractor`.** Set every
  process-scoped var **before** the first call, or `cache_clear()`. Setting it later silently
  serves an **unarmed** front-end (this exact bug cost §4.8 L3 a run).
- **Carry the token, never re-mint** (`feedback_carry_the_token`). In-process is *necessary but
  not sufficient*: a second `IdentityManager` inside one process is still a second root. Mint
  once at start-up, when auth is known to work, and carry the header dict.
- **The RAW regime is degenerate on real captures** — every margin pins at exactly 1.0 and any
  margin analysis is vacuous. G2 must arm the **registry rung** front-end
  (`ZT_BOARD_SERIAL=210292B578F2A` → `config/boards.yaml`), which is what the live run served.
- **Never route through a driver script.** `train_model_v5.py --stage clean` overwrites the
  deployed v5 h5; `--stage calib|adv` clobbers six artefacts.
- **Never write the deployed queue DB.** `gateway/db/*.sqlite` is the promoted dashboard's.
  Use a throwaway path under `models/robustness/reports/`.
- **`ZT_TRIAGE_PERSIST` is set FIRST, `ZT_TRIAGE_BAND` second** — band-first re-creates §4.8's
  L1 bug (quarantined-but-unrecorded) by hand.
- **Zero-expected results need a positive control** (§4.8 L3's lesson). A dashboard whose queue
  is empty renders four trivially-true payloads.

---

## 3. G1 — the four dashboard payloads

### 3.1 What is actually broken

Nothing in the gateway. `LIVE_TRAFFIC_RESULT.md` §5.1: auth **is** enforced on all four
endpoints (the finding), and the probe failed because it **minted a fresh device cert mid-run**
instead of reusing the token the process already held —
`AUTH cert_invalid: device=dev_live_p3_probe` at 13:55:31, in the same process that had
authenticated `device=nexys_a7_50t_real` with a **200** at 13:20:15.

Note for the record, to be **verified not assumed** in P1.0: the committed
`models/robustness/live_traffic_run.py` already takes `hdrs = bearer()` once at line 477 and
passes it to `dashboard_snapshot(hdrs)` at line 707, and `DEVICE_ID` is `nexys_a7_50t_real`. No
committed file contains the string `dev_live_p3_probe`. So the committed script appears to be a
**post-hoc tidied** version of what ran. Establish which, and say so plainly.

### 3.2 Tasks

| # | task | gate |
|---|---|---|
| **P1.0** | Establish whether the committed `live_traffic_run.py` carries the defect or was tidied after the run. Read it; grep the tree for `dev_live_p3_probe`. **Report the finding either way** — if the committed code is already correct, that is itself the answer to "why can I not reproduce the 401" | a written, evidenced statement in the RESULT |
| **P1.1** | New script `models/robustness/dashboard_payload_probe.py`. Gateway on a **thread of this process**, token minted **once** at start-up and carried; **no second `IdentityManager`**, ever. Snapshot all four endpoints (`system_health`, `triage`, `triage/queue`, `metrics`) | **4 × HTTP 200** with real JSON bodies |
| **P1.2** | **Snapshot A — the DEPLOYED config**: `v6` + `10:3` + `ZT_TRIAGE_UI=1`, band and persist **UNSET**. This is the honest operator view of the system as it actually runs | 4 × 200; queue empty, and that is recorded as the CORRECT outcome, not a defect |
| **P1.3** | **Snapshot B — the POSITIVE CONTROL**, so A's empty queue is interpretable. Feed a SYNTHETIC cohort through the live pipeline with `ZT_TRIAGE_PERSIST` **then** `ZT_TRIAGE_BAND` armed process-scoped at the **deployed** band `(0.0, 0.20)`, into a throwaway DB | 4 × 200 **and** `triage/queue` returns ≥ 1 row with 88 features |
| **P1.4** | **Snapshot C — REPLAY of the 25 committed REAL captures** through the same armed path. Free (no press), and it answers what an operator would have seen. Every window labelled **REPLAY**, never pooled with the live run's numbers | 4 × 200; the payloads committed as evidence |
| **P1.5** | Turn §5.4's UI guarantees from a **code reading** into an **observation**: assert in the retrieved payloads that (a) the AM-CPA exclusion is stated in the frame, (b) quarantine is reported as *not* block, (c) band provenance reads SYNTHETIC | each of the three either observed in a payload, or explicitly reported as still-a-code-reading |
| **P1.6** | Tests: the probe's auth helper mints exactly once (pin it), and a regression test that a second `IdentityManager` in one process yields a cert the gateway rejects — the defect, pinned so it cannot come back | tests pass, ADDED not modified |

### 3.3 Evidence

`models/robustness/reports/dashboard_payloads.json` — the three snapshots, full bodies,
each labelled with its config and its cohort provenance.

---

## 4. G2 — pair margin to window

### 4.1 The question, stated so it can be answered wrong

All five live FPs sat in captures with depressed `margin_min` (run17 **0.0996**, run34 0.4112,
run15 0.8167, run38 0.8956, run27 0.9031) while `margin_median` was 0.999996–0.999999
everywhere. **But three low-margin captures had no FP**, and `live_traffic_windows.jsonl` kept
per-capture **reductions only**. So the committed claim is a **capture-granularity correlation**.

The question: **is the FP window itself the low-margin window?** And, arithmetically on recorded
margins only: **would the deployed band `(0.0, 0.20)` have landed on the windows that went
wrong?** A NO here is as publishable as a YES and must be written up the same way.

### 4.2 Tasks

| # | task | gate |
|---|---|---|
| **P2.1** | New script `models/robustness/margin_window_pairing.py`. Re-score the **25 committed capture CSVs** offline through the LIVE objects, wired as `live_traffic_run.py` wires them, with the **registry-rung** front-end armed process-scoped. **Per-window arrays persisted**, not reductions (the harness lesson) | runs read-only; five md5s unchanged |
| **P2.2** | **FAITHFULNESS GATE, before any analysis.** The re-score must reproduce the live run: **770 NO_ATTACK / 4 FAULT / 1 DPA over 775 windows**, the same five captures carrying the FPs, and per-capture `margin_min`/`margin_median` matching `live_traffic_windows.jsonl`. TFLite float32 is deterministic ⇒ an exact match is the expectation | exact match, or the mismatch is **reported as a finding**, never smoothed |
| **P2.3** | Pair FP ↔ margin at **window** granularity: the margin of each of the five FP windows, and the rank of that window inside its own capture's margin distribution | numbers, with the window index |
| **P2.4** | The band arithmetic, on recorded margins only: how many of the 775 windows fall in `(0.0, 0.20)`, how many of those are the five FPs, and how many benign windows the band would have quarantined. **No band is armed for this and no threshold is changed** (I5) | a 2×2 table |
| **P2.5** | State the limits: SYNTHETIC vs REAL, ADDITIONAL vs committed, and what a `n=5` positive class can and cannot support. If the correlation does **not** survive per-window, say so in the headline | the RESULT's headline is the measured answer, not the hoped one |
| **P2.6** | Tests: the faithfulness gate runs in the suite against the committed JSONL, so a future change that moves the served verdicts fails visibly | ADDED tests pass |

### 4.3 Evidence

`models/robustness/reports/margin_window_pairing.json` — per-window margins for all 775
windows, the pairing table, the band arithmetic.

---

## 5. G3 — the duplicate-run-index hazard

Blocks 1 and 2 of the live campaign both started at index 1, so `timing.csv` holds **40 rows
over run numbers 1–20 with duplicates**, while the consumer's `seen` set is keyed on run number.
It **audited clean** — but that was luck. Fix: the capture harness refuses (or offsets) a block
whose start index is already present in `timing.csv`, and the consumer detects duplicate run
numbers rather than silently keeping the first. Gate: a test that a duplicated run number is
**detected**, on synthetic rows — no board.

## 6. G4 — the untracked sqlite

`models/robustness/reports/live_traffic_queue.sqlite` is the live run's throwaway queue DB and
is untracked. **Decision: gitignore the pattern, never commit a binary DB**, and say so. Gate:
`git status` clean at close, with the ignore rule visible.

---

## 7. Close-out

Each of G1 and G2 gets its own RESULT section in **`LIVE_GAPS_CLOSURE_RESULT.md`** (one file,
two clearly separated verdicts — they were opened by one session and close in one). Then terse
updates to `current_state.md`, `FUTURE_WORK.md` (flip the two ⬜ rows and the count),
`vlsi/ENG_NOTES.md`, `vlsi/BUGS_FIXED.md`, and a refreshed `RESUME_PROMPT.md`.

**Terminal state, stated up front so it is not read as a loose end: DONE, NOT PROMOTED.**

## 8. Stuck protocol

- **G1 returns 401 again** → do not re-mint, do not widen `PUBLIC_PREFIXES`, do not disable
  verification anywhere. Dump the gateway's auth log line, compare the token's issuing root
  against `get_identity_manager()`'s, and report the mechanism. A second failure with a named
  mechanism is a better result than a payload obtained by weakening auth.
- **G2 fails the faithfulness gate** → **stop the analysis**. A re-score that does not reproduce
  the served verdicts cannot answer the question. Report the delta, its size, and the most
  likely cause (front-end rung, model resolution, window construction) and close G2 as
  NOT-MET-with-cause rather than analysing the wrong numbers.
- **Anything wants a board press** → it is out of scope by construction. Stop and say so.

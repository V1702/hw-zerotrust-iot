# FUTURE_WORK §4.8 — ARM THE BAND, SERVE LIVE TRAFFIC, EXERCISE THE DASHBOARD

**Plan of record. Written 2026-08-02. NOT YET APPROVED — no sub-task executes until the
user signs off on this file.**

Closes at `TRIAGE_BAND_LIVE_RESULT.md` with terse updates to `current_state.md`,
`FUTURE_WORK.md` (STATUS AT A GLANCE + deployment ledger), `vlsi/ENG_NOTES.md`,
`vlsi/BUGS_FIXED.md`, and a refresh of `RESUME_PROMPT.md`.

**This is the LAST item.** Per the user's 2026-08-02 sequencing decision — *"we will do
this last, and while we are testing it with live traffic we can do this part as well"* —
band + live traffic + dashboard + queue-volume are **ONE combined session**, not four
items. The fixable backlog (§3.2-1, §3.2-2, §3.1, §3.2-3) is closed; nothing else is
open that is not blocked on money, hardware, or a user go.

**SYNTHETIC vs REAL:** every band rate in the repo today is SYNTHETIC. L2 produces the
project's **first real quarantine rate**, and L3 the first live one. All real-silicon
evidence remains **ONE Nexys A7-50T**, no hardware serial recorded. Say so in every
number this plan produces.

---

## 0. Baseline verified before this plan was written (2026-08-02)

| check | result |
|---|---|
| `python -m pytest -q` | 609 passed / 0 failed |
| `python verify_v5_gates.py` | 10/10 PASS |
| `python verify_g10_pjdl_closure.py` | 12/12 PASS (amended gate) |
| `python verify_workstream_d.py` | PASS 4/4 |
| `python -m gateway --check` | `ready: true` |
| five frozen md5s | identical before and after |
| `git status` | clean |

`verify_workstream_d.py` rewrites its own tracked `verify_workstream_d_result.json` with
a duration-only diff on every run. Revert it (`git checkout --`) rather than committing
noise.

---

## 1. TWO FINDINGS THAT CHANGE §4.8 AS WRITTEN

`FUTURE_WORK.md:413-431` describes §4.8 as four steps beginning with a `setx`. Both of
the following were found while preparing this plan and neither is recorded anywhere in
the repo. **They are the reason this item is not a one-line flag flip.**

### 1.1 Arming the band alone will NOT populate the dashboard — the producer was never wired

`gateway/db/quarantine_queue.enqueue()` **has no production caller.** The only callers in
the repository are three test modules (`tests/unit/test_quarantine_queue.py`,
`tests/integration/test_triage_ui.py`, `tests/integration/test_triage_endpoints.py`).

`MonitoringPipeline.process_trace()` (`core/ai_defense/monitoring_pipeline.py:121-153`)
reads `prediction["is_attack"]` and `prediction["window_alert"]` and **never inspects
`prediction["decision"]`**.

T3 shipped the `quarantine_queue` table and its repository; T4 shipped the read
endpoints; T5 shipped the UI. Nobody wired the **writer**. So §4.8 step 3 as written —
`setx ZT_TRIAGE_BAND 0.0:0.20` and run the board — would deliver a board run, a live
gateway, real traffic, and a **still-empty queue**. The conclusion on offer would be "the
band never fired on real silicon" when the truth is "nothing writes rows." That is a
false negative of exactly the kind §3.2-1 and §3.2-3 were opened to correct.

**Consequence:** L1 below is real code and must land, with tests, before the board is
powered.

### 1.2 `run20.csv` is now TRACKED, and three documents still call it untracked

`vlsi/reports/factor3_runs/` holds **seven** `run*.csv` files. `run20.csv` was committed
in `f16c5be` ("Commit Workstream A evidence + v6 build tooling before Workstream B"), so
it is tracked today. But `FRONTEND_DEPLOYMENT_PLAN.md:804`, `vlsi/ENG_NOTES.md:711` and
`WORKSTREAM_D_PLAN.md:428` all still describe it as **UNTRACKED and of undocumented
provenance**, and the whole project quotes **six** real captures.

`v5rs_bridge.load_real_sequences()` globs `run*.csv` (`vlsi/sca/v5rs_bridge.py:65`), so
it silently loads **all seven** — 213 windows rather than the committed 183. A number
computed without deciding this is not comparable to anything already published.

**Consequence:** L2 reports the rate on the **canonical six** (`run01,02,03,06,08,11`) as
the headline, reports the seven-file figure alongside it, and the stale
tracked/untracked claim is corrected in the three documents at close-out. The provenance
of `run20.csv` is still undocumented; being committed did not document it.

---

## 2. What arming actually changes, for the record

`setx ZT_TRIAGE_BAND 0.0:0.20` — margin-only, confidence gate off
(`core/ai_defense/triage_band.py:67-68`).

| unchanged | changed |
|---|---|
| `is_attack` (`inference_engine.py:191`) — `PolicyEngine`, `MicroSegmentation`, the alerter and the phase-12 verifier all key off it | `decision`: `block` iff `is_attack` (identical), else `quarantine` if `margin < 0.20`, else `allow` |
| `window_alert` (10:3) | `quarantine_window_alert` goes from permanently `False` to live |
| `margin` — already computed every inference regardless of the flag (`:198`) | `describe()` reports `triage_band_active: true` and stops matching the pre-D baseline (the flag's own tell, by design) |
| weights, features, model thresholds, latency | queue rows begin to exist — **only after L1** |

**Nothing is newly blocked.** Quarantine is observe + log + flag *while still serving*; a
`block` is never downgraded to `quarantine` (`triage_band.py:162-169`). No device loses
service by arming this.

**The band catches 0.000 of AM-CPA** and does not close the markov residue. It recovers
part of the *uncertain* leak, never the confident one. Do not let the dashboard imply
otherwise.

**Rollback, one line:** `setx ZT_TRIAGE_BAND ""` (new shell required; `setx` does not
affect the running process). L1's writer gets its own independent flag with its own
one-line rollback, so the two can be backed out separately.

---

## 3. Sub-tasks, each with its gate

### L0 — Guard

Snapshot the five md5s, `git status`, and `describe()` with all D flags unset.

**Gate L0:** five md5s match the frozen values; tree clean; `describe()` byte-identical
to the pre-D baseline. Recorded as text, not as "exit 0".

### L1 — Wire the producer (CODE — the missing piece from §1.1)

Add a flag-gated writer so `decision == "quarantine"` reaches the queue.

- New flag, **default OFF**, independent of `ZT_TRIAGE_BAND` so each rolls back alone.
  Name it in the result file; `ZT_TRIAGE_PERSIST` is the working proposal.
- Call site: `MonitoringPipeline.process_trace()`, after `_store_prediction`, guarded on
  `prediction["decision"] == "quarantine"`. Pass `features` (the §4.4 payout depends on
  the 88 dims being persisted) and `device_id`; `board_serial` resolves from
  `ZT_BOARD_SERIAL` inside `enqueue()`.
- Failures to persist must **never** break serving — the queue is an audit path, not the
  decision path. Wrap and log, mirroring the `alert_callback` handling at
  `monitoring_pipeline.py:146-150`.
- Do not re-derive the decision at the call site. `enqueue()`'s docstring
  (`quarantine_queue.py:69-72`) is explicit that the band logic lives in exactly one
  place.
- Tests: writes when armed; writes nothing when the flag is off; writes nothing when
  `ZT_TRIAGE_BAND` is unset even if the persist flag is on; a DB failure does not
  propagate; features round-trip at `active_feature_version()` width.

**Gate L1:** full suite green at **≥ 609 + new tests, 0 failed**; `verify_workstream_d.py`
PASS 4/4; `describe()` still byte-identical with the new flag unset; five md5s unchanged.

*Expected but must be CONFIRMED, not assumed:* `verify_workstream_d.py` check 4 strips
`D_FLAGS` in a subprocess env (`verify_workstream_d.py:138-146`), so it should stay valid
even once the band is armed. Confirm by running it armed.

### L2 — The first REAL quarantine rate, offline, band NOT armed on the host

Read-only. Score the real captures through the deployed **v6** engine and report the
`decide()` outcome distribution. Reuse `v5rs_bridge.load_real_sequences()` and `window()`
rather than re-implementing the slicing.

- Band passed **in-process** (`enable_triage_band()` / constructor arg). `ZT_TRIAGE_BAND`
  stays unset on the host through all of L2 — the study scripts in
  `models/robustness/` already assert this and those asserts stay.
- Headline = canonical **six** captures. Seven-file figure reported alongside (§1.2).
- Report both domain regimes with the established honesty convention: `raw` is the
  deployable worst case, `domain_matched` is an **evaluation oracle** that normalises
  attack amplitude away and must never be claimed as deployable.
- `ZT_RAW_FRONTEND` stays UNSET (per-board; measured benign FP 0.02 → 1.00 on this box).

**Gate L2:** a real quarantine rate exists with a Clopper–Pearson interval, labelled
REAL-substrate / one board / n windows stated. **No threshold is tuned in response to
it.** If it lands far from the synthetic 0.0433, that is a finding to report, not a
reason to move the band (I5, §6.7).

### L3 — Arm, serve, and run the board — ENTERED AS A MEASUREMENT

**This sub-task needs its own explicit user sign-off at the gate. Arming is a promotion,
and promotions are batched (§6.2). The dashboard was the one authorized exception and it
does not generalise.**

**Recommended: process-scoped, not `setx`.** For run 1, set `$env:ZT_TRIAGE_BAND` in the
shell that launches the gateway. It arms the run without changing user-scope environment,
and the rollback is "close the shell" rather than a second `setx` plus a new shell.
`setx` only if the user later wants it permanent — that is a separate decision, made
after the volume number exists.

- Board powered, USB-JTAG on the PROG port, bitstream loaded (the 2026-07-19 v5-RS path).
- The new stimulus needs a **human BTNU press**; it cannot be host-triggered.
- uvicorn must run on a **thread of the same process** — `IdentityManager` is an
  in-process `lru_cache` singleton with an in-memory root CA and `/devices/enroll` is
  itself token-protected, so a separate client process can never mint a valid token.
- Record wall-clock start/stop. **The cadence is the deliverable**; without timestamps the
  run produces no volume number and L4 cannot run.
- Expect sliding-vs-tumbling ordering to differ from the synthetic cohorts: real campaign
  traffic is temporally **clustered**, and `TRIAGE_DASHBOARD_HANDOFF.md` §6.3 records that
  the measured ordering on i.i.d. cohorts inverts under clustering.

**Gate L3:** the dashboard shows non-empty queue rows sourced from a real device, with
wall-clock bounds recorded. **The band is not touched during the run.** If the rate looks
wrong, the run ends and the finding is written — it is not re-tuned mid-flight (I5).

### L4 — Cadence → volume

`python models/robustness/triage_queue_volume.py --windows-per-day N`, with **N derived
from L3's measured wall-clock**, plus the Cadence sim if the user has it by then.

Nothing in the repo can supply N today: the six captures give a *count* (91 windows over
6 captures) with no record of how long they took, and `MonitoringPipeline`'s
`interval_s=0.05` is a **code default**, not a deployment rate. **No number is invented.**

**Gate L4:** items/board/day stated with the cadence it came from and how that cadence was
measured. If the volume is not adjudicable, the finding is **"adjudication must be sampled
or batched"** — never "widen the band."

### L5 — Adjudicate, and test whether §4.4 actually pays out

Adjudicate what landed through `/dashboard/triage/queue/{id}/adjudicate`. Then check the
claim §4.4 rests on: do rows with a human verdict **and** 88 persisted features
constitute the labelled real-silicon data source both §3 goals were starved of?

**Gate L5:** an honest yes/no with the row count. Six captures is the current real corpus;
state what this run added. A handful of rows is a mechanism demonstration, not a corpus —
say which.

### L6 — Close out

`TRIAGE_BAND_LIVE_RESULT.md`; terse updates to `current_state.md`, `FUTURE_WORK.md`
(STATUS AT A GLANCE + deployment ledger + close §4.8 and the 🟨 volume row),
`vlsi/ENG_NOTES.md`, `vlsi/BUGS_FIXED.md` (§1.1 belongs there — a shipped feature with no
producer), `RESUME_PROMPT.md`. Correct the three stale `run20.csv` references (§1.2).

**Gate L6:** full suite green, four verifiers green, five md5s unchanged, and the
deployment ledger states exactly what is armed and its one-line rollback.

---

## 4. Traps

1. **The queue has no producer** (§1.1). Verify rows appear in L1's tests before trusting
   any empty queue in L3.
2. **`run*.csv` globs seven files** (§1.2). 183 vs 213 windows. Pin the set explicitly.
3. **`verify_workstream_d.py` rewrites a tracked JSON** with a duration-only diff on every
   run. `git checkout --` it.
4. **`InferenceEngine` silently falls back TFLite → Keras.** Assert on `engine._backend`,
   never on the path requested.
5. **`deployment_readiness` overwrites three TRACKED plots** of the deployed model. Not
   expected in this plan; if it runs, `git checkout --` the `readiness_*.png` or pass
   `--plot-prefix`.
6. **`setx` does not affect the running shell.** A rollback that "did nothing" is usually
   this. Also why L3 recommends process-scoped env.
7. **`ZT_RAW_FRONTEND` stays UNSET on this box.** Per-board; benign FP 0.02 → 1.00 here.
8. **Never fp16 the v6 aux gate**; never hardcode 88 — call `active_feature_version()`.
9. **The known flake:** `tests/unit/test_ai_defense.py::test_single_latency_under_target`.
   p99 over 50 samples == max, so one cold call fails the 10 ms bar under load. Re-run in
   isolation before believing it; **do not relax the bar.**
10. **PowerShell 5.1 — no `&&`/`||`.** Write a real `.py`/`.ps1` and run it by path; piping
    through PowerShell injects a UTF-8 BOM that breaks `json.load` between processes.
11. **Do not describe the queue as an AM-CPA safety net.** It catches 0.000 of it.

## 5. Stuck protocol

- **L1 tests won't go green** → the writer is wrong, not the queue. Do not "fix" it by
  loosening a test or by re-deriving the decision at the call site.
- **L2's real rate is wildly off the synthetic 0.0433** → that is the *result*. Report it
  with its interval. Do not move the band; L3 still runs, and the discrepancy becomes the
  headline finding.
- **The board won't enumerate / JTAG fails** → stop and hand back. L1 and L2 are complete
  work on their own and close honestly as "wired and measured offline; live run blocked on
  hardware." Do not substitute a synthetic cohort for the board and call it §4.8.
- **The queue floods in L3** → let it. End the run, record the cadence, and take it to L4.
  A flood is a volume measurement, and the answer is sampled or batched adjudication.
- **Any gate fails twice** → stop, write what was seen with the actual output, and hand
  back. Do not open a study; §3 is closed.

## 6. Invariants this plan runs under

LOCAL ONLY, never `git push` · never self-promote — **L3 needs its own sign-off** · md5-guard
before and after every step, "exit 0" is not evidence · never delete `zerotrust_ai_v1.h5` ·
every change behind a reversible flag with a one-line rollback · `StopGradient` stays a
registered custom layer · no benchmark gaming — no eval-generator edits, no metric
redefinition, no loosened bars, no deleted/skipped/xfailed tests, and **609 passed / 0
failed never regresses** · never fp16 the v6 aux gate · never hardcode the feature width ·
never run `train_model_v5.py --stage calib|adv` casually · **label SYNTHETIC vs REAL in
every report.**

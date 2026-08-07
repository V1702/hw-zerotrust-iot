# FUTURE_WORK §4.8 — RESULT: the triage band is INERT on real silicon

**Executed 2026-08-02.** Plan: `TRIAGE_BAND_LIVE_PLAN.md` (451e9a0).
Commits: L1 `8620052` · L2 `b0b918e` · L3 `f3dfc7f` · L5 `fb5e509` · L6 (this).

**NOTHING PROMOTED.** `ZT_TRIAGE_BAND` and `ZT_TRIAGE_PERSIST` are UNSET on this
box. Every arming in this work was **process-scoped** `os.environ`; rollback was
process exit. No `setx` was run. Per §6.2 "done, not promoted" is the intended
terminal state.

---

## The headline

> **The band never fires on real benign silicon.**
> **0 / 183** windows at L2 (CI95 [0.0000, 0.0200]) and **0 / 123** fresh windows
> served live at L3. Every prior band rate in this project was SYNTHETIC
> (0.0433/trace, 0.0067 at 10:3 consensus).
>
> *Census footnote (2026-08-07): the n = 183 is over the **canonical six**, three
> of which carry the ILA trigger-position artefact — see the footnote in
> "Verification at close-out" below. The rate is **not** materially affected and
> was **not** recomputed.*

Real benign margins are pinned at the ceiling: **median 0.999999, p05 0.999987,
min 0.4395**. The whole distribution clears the 0.20 bound by better than 2×;
`below_band_bound = 0`. The synthetic 0.0433 came from generator families whose
ambiguity the real substrate does not reproduce.

**The band is not broken. It is correct, and inert on this substrate.** The only
windows under 0.20 are DPA, and they `block` rather than quarantine — `is_attack`
short-circuits before the band, exactly as designed.

**No threshold was tuned in response to any of this** (I5).

---

## L1 — the queue had no producer

§4 shipped the band, the queue schema, the adjudication API and the dashboard —
but **`quarantine_queue.enqueue()` had no production caller.** Only tests called
it. `MonitoringPipeline.process_trace` read `is_attack` and `window_alert` and
never `prediction["decision"]`.

So §4.8 as originally written (`setx ZT_TRIAGE_BAND` + run the board) would have
produced a real board run with a still-empty dashboard, which reads as *"the band
never fired on real silicon"* — the same sentence as the true result, arrived at
for a false reason. This is recorded in `vlsi/BUGS_FIXED.md`: a shipped feature
with no producer.

Wired behind a **new, separate flag `ZT_TRIAGE_PERSIST`** (default OFF). Separate
from `ZT_TRIAGE_BAND` because they are different decisions: the band is
**routing**, persistence is **retention**. The queue is an **audit** path, so an
enqueue failure is logged and swallowed — a DB problem can never break serving.
The `quarantined` stat counts **decisions, not writes**, so it stays comparable
across the flag.

## L2 — the first real rate

| regime | deployable? | benign result |
|---|---|---|
| `raw` | **degenerate here** | 183/183 → `UNKNOWN`, margin 1.0, all block — no window is ever band-eligible. This is the known raw-regime benign FP of 1.0, **not** a band result. |
| `domain_matched` | **no — ORACLE** | 181 allow / 2 block |
| `raw_frontend` | **yes — THE deployable column** | 181 allow / 2 block |

`raw_frontend` matching the oracle exactly independently corroborates the affine
front-end's measured oracle parity. `ZT_RAW_FRONTEND` stayed **UNSET**; the
front-end was applied in-process.

## L3 — armed, live, on fresh silicon

Four **fresh** captures taken that night (run43/44/45/47), served through the
live path: `gateway.api.dependencies` engine + feature extractor →
`MonitoringPipeline.process_trace` → rows read back over HTTP from a real
uvicorn server **on a thread of the same process** (`IdentityManager` is an
in-process `lru_cache` singleton, so a separate client process could never mint
a valid token).

| pass | band | quarantine decisions | dashboard rows |
|---|---|---|---|
| measurement | `0.0:0.20` | **0** | 0 |
| positive control | `0.0:1.0` | 123 | 123, 88 features each |

The control is a **wiring proof only** — it quarantines every non-attack window
by construction, uses the widest **legal** band (`parse_triage_band` rejects
`margin_lo > 1`), and **no reported rate comes from it**. Without it, an empty
queue is indistinguishable from a broken producer.

**It earned its keep immediately.** `get_inference_engine` is
`@lru_cache(maxsize=1)` and `InferenceEngine` resolves `default_triage_band()`
**once** in `__init__`, so setting `os.environ` after the singleton exists leaves
the engine with the band it was born with. The first draft armed 1.01 and still
quarantined nothing — a 0 that meant "never armed", not "inert". Fixed by
dropping the cache so the flag genuinely re-resolves through the live path, plus
an assert that the band is armed before a single trace is served.

Queue integrity: 123 rows, 123 distinct `window_id`s, 0 null feature vectors.
The dashboard returned 100 because that is the endpoint's default page size
(`Query(100, ge=1, le=1000)`), not lost writes.

## L5 — adjudication works; §4.4's payout does not

**Mechanism — PASS.** 12 rows adjudicated through the real endpoint; all 12 carry
the verdict *and* the 88-dim feature vector, retrievable in one GET. All three
legal verdicts exercised. 111 left pending.

**Payout — NO, at the deployed operating point.** §4.4 claims a real board
"produces labeled real traces continuously" and is "the cheapest known path to
more real data". At band `0.0:0.20` it produces **nothing**. Every adjudicated row
exists only because the control band was armed.

Rows verdicted `unclear` are counted separately: they are not training data
whatever the mechanism did with them.

**Corpus delta, honestly attributed:** real captures **6 → 10**. The four new
captures came from the **board directly**, not from the queue. §4.4's mechanism
contributed **zero** rows at the deployed band.

---

## What this does NOT say

- Nothing here speaks to an **attacked** board. Every real capture is benign
  traffic, so a queue fed by genuinely ambiguous real **attack** traffic is
  **untested** — no such capture exists.
- The queue is **not** an AM-CPA safety net. It catches **0.000** of it.
- One board, no hardware serial recorded beyond the JTAG serial. All ten novel
  attack vectors remain SYNTHETIC.

## STILL OPEN — L4, and it was not faked

**Queue volume (windows/board/day) remains UNMEASURED.** L3's `elapsed_s` is the
serving **throughput** of a replayed capture (123 windows in 0.675 s) — a property
of the host, not of how fast a board emits windows. Quoting it as a cadence would
be the invented number the plan forbids.

What would close it: a timed campaign measuring **wall-clock from BTNU press to
ILA-full** for a known encryption count, or the Cadence sim.
`models/robustness/triage_queue_volume.py --windows-per-day N` converts any
cadence into items/board/day.

Given the headline, the volume question is now **much less load-bearing**: at the
deployed band the queue rate is 0 with an upper 95% bound of 2.0% of windows, so
adjudication load is bounded regardless of cadence.

## Capture-procedure finding (real silicon, worth keeping)

**Do not press CPU-RESET before BTNU.** `CPU_RESETN` (C12) is active-low and
resets the campaign FSM, so a reset landing just after BTNU aborts the campaign
mid-flight and yields a *clean readback containing zero encryptions* — which
looks like success until the strobe count is checked.

Measured this session: **0 usable captures from 8 attempts** with the reset in the
loop; **4 from 8** with BTNU alone. `v84_ila_multicapture.tcl` already reprograms
the device each iteration, which resets the FSM — the manual reset is not merely
redundant, it is destructive.

Empty captures were moved to `vlsi/reports/factor3_runs/rejected/` so the
`run*.csv` glob keeps its known membership (the run20 trap).

Fresh captures are statistically indistinguishable from the canonical six:
1024/1024 phase split, mean 2864–2866 sd 1.8–1.9 vs 2858–2860 sd 1.9–2.0. The
~+5 LSB offset is the documented per-session thermal DC drift.

> **CENSUS FOOTNOTE, added 2026-08-07 (close-out item (4b)).** The clause
> "1024/1024 phase split" is true of the **fresh** captures but **not of all six
> canonical ones**: `run01`, `run08` and `run11` hold 2048 rows but only **2047
> strobes, splitting 1024/1023** — the ILA trigger-position artefact
> (`ATTACKED_CAPTURE_RESULT.md` §4.2, `QUEUE_VOLUME_RESULT.md` §4c). **The
> comparison above still stands and no number on this page was recomputed:** the
> artefact row carries `dbg_strobe = 0` and every consumer filters
> `dbg_strobe == "1"` (`v5rs_bridge.py:77`), so the null never entered a feature
> vector — the mean/sd and the 0/183 rate are unaffected. The only material
> effect is 1023 masked encryptions instead of 1024 in those three captures.

## Verification at close-out

- full suite, four verifiers, five frozen md5s — see the L6 commit message.
- `ZT_TRIAGE_BAND` / `ZT_TRIAGE_PERSIST` / `ZT_RAW_FRONTEND` all **unset**.

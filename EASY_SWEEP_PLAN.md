# P1 — THE EASY SWEEP

**Status:** IN EXECUTION (2026-08-09 evening) · **Part P1 of six** — see the order table at the
top of `FUTURE_WORK.md`, which is the authoritative progress tracker.

This is the mechanical residue §7 left behind. It is deliberately **low-judgment**: no weights,
no thresholds, no bars, nothing promoted. Every item is either a defect with one obvious fix, a
measurement to re-take, or a count to correct.

---

## The standing constraints, restated so they are not lost

- **Nothing is promoted.** No `setx`, no flag flipped in the user environment.
- **No bar, band or threshold is re-tuned** to manufacture a result.
- The five `ep2_guard.py` md5s must come back **unchanged**; `ep2_deployed_guard.py check` must
  report **0 of 6 drifted**.
- Every number is labelled **SYNTHETIC / HYBRID / REAL**, never averaged across provenance.
- The full suite is run **ALONE** (`feedback_run_suite_alone`) — concurrent load flakes the
  wall-clock tests, and that is not a regression.
- Do **not** start a v7 or a base retrain (§3 is CLOSED NO-GO). Do **not** touch ESP32.

---

## The six items

### E1 — record the re-set order · **DONE** (commit `d53a521`)

Six-part table at the top of `FUTURE_WORK.md`, mirrored as checkboxes in `current_state.md`,
mirrored again in memory with a *read-this-first* index line. Both reordering decisions are
recorded with their reasons so they are not re-litigated.

### E2 — the `live_traffic_run.py` token **carry-AND-refresh** · **BLOCKS P5**

**The defect.** `main()` calls `bearer()` exactly once (`:509`) and the dashboard probe runs at
the very end of the run (`:741`). `TOKEN_TTL_SECONDS = 900`; the last live run took **2116 s**
mint→probe. Every dashboard payload therefore came back **401**. The G1 closure fixed the
*standalone probe script*; it never touched the *live run script*, so P5 would silently lose its
dashboard payloads again.

**The fix.** A `TokenCarrier` that holds one token and **refreshes it before it expires** through
the real `/api/v1/auth/refresh` route (which requires a *still-valid* token — waiting for the 401
is too late). Headers are fetched per request, not frozen at mint time.

- The carrier takes `expires_in` **from the auth response**; it does not restate `900`.
- Refresh margin 120 s, against a live cadence of roughly one access per minute.
- **`TOKEN_TTL_SECONDS` is NOT raised.** The `== 900` pin in
  `tests/unit/test_live_gaps_closure.py` stays exactly as it is.
- A full re-mint survives as a liveness fallback (an operator stall longer than the whole TTL
  would kill even a carried token), but it is **counted and reported as an anomaly**, never
  silent — a re-mint breaks the carried-token property this probe exists to demonstrate
  (`feedback_carry_the_token`).

**The test.** `mint`, `refresh` and the clock are **injected**, so the test needs no server and
no `time.sleep` — writing a wall-clock test in the same session E3 exists to quarantine them
would be self-defeating. It asserts: unchanged before the margin; rotated through *refresh* past
the margin; fallback taken and the counter incremented past full expiry.

### E3 — register and apply a `wallclock` pytest marker

`pytest.ini` already declares `unit / integration / security / slow`. Add `wallclock` and apply
it to the load-sensitive tests, so `-m "not wallclock"` is available under concurrent load.

**Scope widened, 3 → 5.** The docs and memory name three; grep is the authority and finds five:

| file:line | test |
|---|---|
| `tests/unit/test_ai_inference.py:43` | `test_single_latency_under_target` (p99 < 10 ms, > 100 inf/s) |
| `tests/unit/test_ai_response.py:41` | `response_time_ms < 100` |
| `tests/integration/test_e2e.py:314` | `response_time_ms < 100` |
| `tests/integration/test_e2e.py:434` | `response_time_ms < 100` |
| `tests/unit/test_zerotrust_policy.py:160` | `test_pol_eval_speed` |

**Zero assertions and zero bars change.** Marking is metadata only.

### E4 — refresh the promotion flag probe over all **thirteen** flags

Re-run `promotion_flag_probe.py` and `promotion_suite_under_flag.py` **with `--full`** over the
eight in `PROMOTION_DECISION.md` plus `ZT_PKI_CRL`, `GATEWAY_CA` / `GATEWAY_CERT` /
`GATEWAY_KEY`, and `ZT_ALERT_POLICY`.

- **TRAP:** without `--full`, `promotion_suite_under_flag.py` **discards** the other cases when
  it rewrites its tracked report.
- **TRAP:** each probe runs in a **fresh interpreter** — the engines are `lru_cache` singletons,
  so a flag set after first resolution never reaches them.
- Measure only. Promote nothing.

### E5 — the doc and count sweep

Mechanical corrections only; **recompute no committed number**, and where a *claim* looks wrong
rather than a *count*, report it rather than silently rewriting it.

- "twelve flags" → **thirteen** (§7 added `ZT_ALERT_POLICY`).
- Backlog open/done counts, and any stale STATUS box.
- Mark `FP_ACCURACY_NEXT_SESSION_PROMPT.md` **consumed**.
- **~~"the two `test_single_latency_under_target` tests" is factually wrong~~ — RETRACTED, the
  docs are right.** Grep finds one *definition* (`tests/unit/test_ai_inference.py:43`), which is
  what I first reported; but `tests/unit/test_ai_defense.py:20-21` does
  `from tests.unit.test_ai_inference import *` and `from tests.unit.test_ai_response import *`,
  so pytest **collects the same test twice**, under both module names. There genuinely are two
  `test_single_latency_under_target` *items*. No count is corrected here. Record instead that
  **definitions ≠ collected items** in this suite, because that aggregator module silently
  doubles anything added to either of its two sources.
- Record the 3 → 5 wall-clock widening (five definitions; **21 collected items**, the star-import
  duplication included).

### E6 — rule on the untracked ep2 re-graft artefacts

`models/trained/_v6_ep2_regraft.h5` and `_v6_ep2_regraft_auxhead.npz` are both on disk and both
already gitignored (`.gitignore:36` and `:49`). **Default: KEEP**, with one line in
`FUTURE_WORK.md` recording that ep2 is *killed, not deleted*. Do not delete without asking.

---

## The gates — P1 is not done until every one of these holds

1. Full suite run **ALONE**: **≥ 809 passed / 0 failed** (baseline 773/0 plus the new E2 tests).
2. `ep2_guard.py` → **all five md5s unchanged**.
3. `ep2_deployed_guard.py check` → **0 of 6 drifted**.
4. `git status` clean, with **no large binary** swept in by a `git add -A`.
5. **No `setx`. Nothing promoted. No bar re-tuned.**
6. A result document, and **P1 ticked** in both `FUTURE_WORK.md` and `current_state.md`.

## If stuck

Take advice rather than improvising: the failure mode this plan is guarding against is a
"small" mechanical fix that quietly moves a number. If an item cannot be closed without
changing an assertion, a bar or a committed figure — **stop and report it**, do not close it.

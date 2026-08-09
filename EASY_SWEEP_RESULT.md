# P1 — THE EASY SWEEP · RESULT

**Closed 2026-08-09/10.** Plan: `EASY_SWEEP_PLAN.md` (`4c61f32`). Part **P1 of six** — the
tracker is the table at the top of `FUTURE_WORK.md`.

**Nothing was promoted. No `setx` was run. No bar, band or threshold was re-tuned.**
All cohorts touched here are **SYNTHETIC**; no real silicon was captured. The one REAL number
quoted (0.645 % live FP) is cited from `FP_ACCURACY_RESULT.md`, not re-measured.

---

## The six items

| | item | outcome |
|---|---|---|
| ✅ | **E1** — record the re-set order | `d53a521`. Six-part table in `FUTURE_WORK.md`, mirrored in `current_state.md` and in memory with a *read-first* index line |
| ✅ | **E2** — `live_traffic_run` token carry-AND-refresh | `3c03fb8`. **The defect was real and would have silently cost P5 its dashboard payloads again.** 13 new tests |
| ✅ | **E3** — mark the wall-clock tests | `c2e3b2d`. `wallclock` marker registered and applied. **Scope widened 3 → 5** |
| ✅ | **E4** — flag probe over all thirteen flags | `f5167bc`. **The probe covered eight of thirteen; five had no scenario at all.** Two probe defects fixed |
| ✅ | **E5** — doc/count sweep | `f5167bc`. Stale "next" pointers swept. **One claim of my own RETRACTED** |
| ✅ | **E6** — rule on the ep2 re-graft artefacts | `f5167bc`. **KEPT, killed-not-deleted**, untracked and gitignored |

---

## E2 — the defect that mattered

`live_traffic_run.main()` minted a bearer **once** (`:509`) and froze it into a header dict. The
dashboard probe runs at the **end** of the run (`:741`). `TOKEN_TTL_SECONDS = 900`; the last live
run was **2116 s** mint → probe. Every dashboard payload therefore came back **401** — the
operator view was never actually observed, on the one run that was supposed to demonstrate it.

The G1–G5 closure fixed the *standalone probe script* and never touched this one. So P5 was
lined up to reproduce the same hole on the promoted configuration.

**The fix.** `TokenCarrier` holds one token, hands out headers **per request**, and renews
through the real `/api/v1/auth/refresh` route **120 s ahead of expiry** — that route requires a
*still-valid* token, so waiting for the 401 is already too late. `keepalive()` is ticked once per
served capture (~85 s cadence against a 900 s TTL), which is what makes the carry real rather
than nominal: the run's only authenticated request is the final probe, so a carrier that renewed
only on access would find the token long dead.

Deliberately **not** done: `TOKEN_TTL_SECONDS` was **not raised**. The `== 900` pin in
`tests/unit/test_live_gaps_closure.py` stands untouched. Widening the TTL would have "fixed" the
symptom by weakening a security parameter.

A full re-mint survives as a **liveness fallback only**, is counted, and is reported as an
**ANOMALY** (`report["auth_carry"]`). A silent re-mint would paper over exactly the failure this
probe exists to detect — the property being demonstrated is that a token can be *carried*.

Also removed: `score_capture`'s unused `hdrs` parameter. Serving is not authenticated, and a dead
parameter of that name implied it was.

**13 tests, injected clock and injected mint/refresh** — no sleeps, no server. Writing a
wall-clock test in the same sweep that quarantines wall-clock tests would have been
self-defeating. One test pins the real failure directly: a 2116 s run, ticked on the live
cadence, ends on a carried token with **0 re-mints**; the same run *without* the tick takes the
fallback.

---

## E3 — the family is five, not three

The docs and memory name three. Grep is the authority and finds five definitions:

| file:line | bar |
|---|---|
| `tests/unit/test_ai_inference.py:43` | p99 < 10 ms, > 100 inferences/s |
| `tests/unit/test_ai_response.py:41` | `response_time_ms < 100` |
| `tests/integration/test_e2e.py:314` | `response_time_ms < 100` |
| `tests/integration/test_e2e.py:434` | `response_time_ms < 100` |
| `tests/unit/test_zerotrust_policy.py:160` | policy eval speed |

Five definitions collect as **21 items** under the marker. **No assertion and no bar was
changed** — marking is metadata only. The marker's own text records that a deselected latency bar
is **unmeasured, not passing**, so `-m "not wallclock"` cannot be quietly used to make a red
suite green.

---

## E5 — a claim of mine, retracted

While scoping E5 I reported that the repo-wide statement *"the two
`test_single_latency_under_target` tests"* was factually wrong, because grep found one
definition. **That was my error and the docs are right.**
`tests/unit/test_ai_defense.py:20-21` does `from tests.unit.test_ai_inference import *` and
`from tests.unit.test_ai_response import *`, so pytest **collects those tests a second time**
under that module name. There genuinely are two `test_single_latency_under_target` *items*.

**No count was corrected.** What is worth carrying instead is the general fact:
**definitions ≠ collected items in this suite**, and that aggregator module silently doubles
anything added to either of its two sources. Recorded in `vlsi/ENG_NOTES.md`, `RESUME_PROMPT.md`
and `current_state.md` next to each copy of the original note.

The rest of E5 was stale pointers: three documents still said the batched deployment was next,
which the user's 2026-08-09 re-ordering superseded. `FP_ACCURACY_NEXT_SESSION_PROMPT.md` was
already marked consumed. **No committed number was recomputed.**

---

## E6 — ep2 is killed, not deleted

`models/trained/_v6_ep2_regraft.h5` (1.71 MB) and `_v6_ep2_regraft_auxhead.npz` (7.58 MB) stay on
disk, untracked. Both are already gitignored (`.gitignore:36` and `:49`), so `git add -A` cannot
sweep them into a commit. 9.3 MB preserves the option of a second seed without a rebuild; the §7
kill was **one draw on one pre-registered bar**, not a proof. **Not to be deleted without
asking**, and **not** a promotion candidate.

---

## The gates

| gate | result |
|---|---|
| Full suite, run **ALONE** | **PASS — 823 passed / 0 failed** in 135.6 s. Bar was ≥ 809; the true figure is 823 because E2 added 14 items and the star-import aggregator doubles two of them. **Read the flake note below — this went green on the 3rd of 3 full attempts** |
| `ep2_guard.py` — five frozen md5s | **PASS — "RESULT: ALL FIVE UNCHANGED"** (v1.h5, v5.h5, v5.tflite, v6.h5, v6.tflite) |
| Six deployed v5 artefacts undrifted | **PASS — 0 of 6 drifted.** `ep2_deployed_guard.py check` takes a *backup dir* and no screening ran this session, so there was nothing to diff against; verified instead by `git status` over the six `CLOBBERED` paths (`ep2_deployed_guard.py:22-27`), all tracked and all unmodified |
| `git status` clean, no large binary swept in | **PASS** — only `vlsi/reports/promotion_suite_under_flag.json` (the E4 deliverable) and this document. The two ep2 artefacts (9.3 MB) stayed untracked and gitignored |
| No `setx`; nothing promoted; no bar re-tuned | **PASS** — no `setx` was run at any scope. User scope holds exactly the three flags promoted in *earlier* sessions (`ZT_MODEL_VERSION=v6`, `ZT_WINDOW_ALERT=10:3`, `ZT_TRIAGE_UI=1`) and nothing was added. The only threshold touched anywhere is the token *refresh margin*, which is new code, not an existing bar |

### The suite flaked 2 of 3 — and that is the E3 finding, live

Three full-suite attempts on a quiet host: **1 failed / 822 passed**, then **1 failed / 822 passed**, then
**823 passed / 0 failed**. The single failure was the same item every time —
`test_ai_response.py::test_handle_attack_dispatch[AttackType.COMBINED-isolate_device]`, one of the five
now carrying the `wallclock` marker, asserting `response_time_ms < 100`.

It is **not** a regression, and E2 did not cause it. Evidence:

- Run **alone** it passes in **0.08 s** — three orders of magnitude inside the bar.
- All 16 `test_handle_attack_dispatch` items pass together (`-k`, 5.3 s).
- `tests/unit` entire: **647 passed**. `tests/integration` + the file: **102 passed**.
  `tests/security` + the file: **122 passed**. It reproduces **only** in the full 823-item run.
- Every dependency in `_engine()` is a `MagicMock`, so the timed region does no real work at all.

The remaining difference is cumulative host state across 823 items — the TF/TFLite interpreters loaded
by the integration and robustness tests, and the GC pressure that comes with them. **The bar is
measuring the host, not the code**, which is exactly the claim the `wallclock` marker was registered to
record. I did **not** touch the assertion, and did not deselect it to get a green run.

What this costs, stated plainly: the suite is green **ALONE on a quiet host, on some runs**. Treating a
single green run as proof of stability would be overclaiming. A durable fix — warming the path, or
measuring CPU time rather than wall time — is **not** in P1's scope and is written into `FUTURE_WORK.md`
rather than done here.

---

## E4 — what the ten flag cases actually did to the suite

`promotion_suite_under_flag.py --full` ran the whole suite once per case (~2 min each). **This is the
evidence P4 needs, and it is not reassuring**:

| case | suite result |
|---|---|
| `control_live_env` | **822 passed / 0 failed** |
| `mtls_explicit_dev` | **823 passed / 0 failed** |
| `pki_strict` | 1 failed |
| `alerts_websocket` | 1 failed |
| `band` | 2 failed |
| `band_persist` | 3 failed |
| `raw_frontend_calibrated` | 5 failed |
| `alert_policy_consensus` | 6 failed |
| `hsm_pkcs11` | 6 failed, **29 errors** |
| `board_serial` | 11 failed |

**A ±1 run-count delta across the cases, recorded not chased.** Most cases account for **822**
items (e.g. `band` 2 + 820, `pki_strict` 1 + 821, `board_serial` 11 + 811) while
`mtls_explicit_dev` and `raw_frontend_calibrated` account for **823**. It is **not** a collection
difference: `pytest --collect-only` with the three promoted flags present and again with
`ZT_*`/`GATEWAY_*` stripped both collect **823 items with a zero-line diff**. So one item is
skipped-or-not at *run* time depending on environment. Time-boxed to that one diff and left
unexplained deliberately. It matters only as a caveat on the table below: **per-flag failure
counts are diffed against a control that may run one item fewer**, so treat a ±1 as noise and
only read the failures themselves.

**Eight of ten unset flags break tests when turned on.** These are not necessarily product defects —
several are tests that pin default-off behaviour and would need updating alongside a promotion — but
**P4 cannot flip these in a batch and assume green.** Each one needs its failures read first. The
detail is in `vlsi/reports/promotion_suite_under_flag.json`.

Add to this the `ZT_PKI_CRL` landmine recorded in `PROMOTION_DECISION.md`: it is a **path, not a
boolean**, and `ZT_PKI_CRL=1` — the spelling a batch would naturally guess — raises
`CRLUnavailableError` so that **no TLS context can be built at all**.

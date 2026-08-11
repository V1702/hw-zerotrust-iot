# P4.5 PLAN — THE FINAL PRODUCTION DEPLOYMENT CHECK

**Committed BEFORE any check is run.** Inserted by the user 2026-08-11 between P4 and P5, the
same way P2b was inserted between P2 and P3. The tracker rows in `FUTURE_WORK.md` and
`current_state.md` were added first, so the order stays the record.

**THIS SESSION PROMOTES NOTHING, TUNES NOTHING AND BUILDS NOTHING.** It reads, exercises and
reconciles. Its only legitimate code changes are (a) a test-only addition that pins a gap it
finds and (b) a fix for a defect that would break P5 — each reported, never smuggled in, and
(b) only after asking.

---

## 1. THE ONE IDEA

A change in this project can be in three states, and they are not the same thing:

1. **IMPLEMENTED** — the code is written, tested and committed.
2. **PROMOTED** — the host's environment actually selects it (`setx`, user scope).
3. **EXERCISED** — the LIVE serving path actually executes it on real traffic.

**Every serious defect this project has found lives in the gap between 2 and 3**, and every one
looked like a pass until someone counted:

| defect | what it looked like | what it was |
|---|---|---|
| §4.8 `enqueue()` | band armed, 0 quarantines — a clean result | **no producer ever called it** |
| `get_alerter()` | `[websocket] ALERT` log lines | `SecurityAlerter()` built with no args, `_ws is None`, **nobody paged for a whole run** |
| the obvious fix for it | passing the feed in | an **un-awaited coroutine** — a second silent no-op that would have *looked* like the fix |
| `ZT_WARMUP_EXCLUDE` | flag set, `describe()` green | **inert** until a capture boundary is signalled; boundaries = 0 means it did not run |
| `tap_predictions()` | evidence file written | positional-only, so a withheld window would have looked **adjudicated** |

So the deliverable is **not** "the flags are set". It is: for every change we intended to land,
prove it is **landed AND selected AND executed**, each with a number, on the **production**
objects — never a harness-local copy.

---

## 2. THE READINESS LEDGER — the skeleton

One row per intended change across P1, P2, P2b, P3 and P4. Four columns, each proved
independently. **A row whose EXERCISED column cannot be filled is a FINDING, stated as one —
not an empty cell, and never "presumed fine because the test passes."**

| # | change | IMPLEMENTED (commit + test) | PROMOTED (hive value, read fresh) | EXERCISED (a runtime counter or log line from the LIVE path) | EVIDENCE (number + SYNTHETIC/HYBRID/REAL) |
|---|---|---|---|---|---|
| L1 | `ZT_MODEL_VERSION=v6` — the aux-gate model | | | resolved artefact + a 9-wide output actually used | |
| L2 | `ZT_WINDOW_ALERT=10:3` consensus rung | | | `window_alerts` counter on the live pipeline | |
| L3 | `ZT_TRIAGE_UI=1` — the operator route | | | the route answers 200 to an authenticated caller, 401 without | |
| L4 | `ZT_WARMUP_EXCLUDE=2` — the P4 promotion | | | `warmup_captures_seen` / `warmup_blinded` / `warmup_suppressed_detections` | |
| L5 | RAW front-end via the **registry rung** (`ZT_RAW_FRONTEND` stays unset) | | n/a — a different mechanism, must not be conflated | `raw_frontend_active` on the LIVE extractor singleton + gain/mu_dev | |
| L6 | P3's webhook delivery leg (`ZT_ALERT_WEBHOOK_URL`) | | **HELD, deliberately** | the five hops, counted | |
| L7 | P3's dedup / alert-object chain | | n/a — always on | created / past-dedup / dispatched / received | |
| L8 | P2b's six visibility surfaces for the blind window | | rides on L4 | each surface observed firing | |
| L9 | P2b's `adjudicated=false` time-series tag | | rides on L4 | tag present on a withheld window | |
| L10 | P2b's production feeder signalling `begin_capture()` | | rides on L4 | boundaries signalled = 94 | |
| L11 | E2's dashboard-payload fix (P1) | | n/a | 4 payloads at 200 with a 401 control | |
| L12 | G1's carry-**and**-refresh token | | n/a | `auth_carry.remints == 0` over the run | |
| L13 | `ZT_TRIAGE_BAND` / `ZT_TRIAGE_PERSIST` **held unset** | | **null, confirmed** | quarantines 0 — **with a positive control** | |
| L14 | the eleven other held flags | n/a | **null/false, confirmed in the hive** | n/a — held by decision | |

---

## 3. THE CHECK CATEGORIES

**A. ENVIRONMENT & PROMOTION.** All 18 variables in **user, machine and process** scope, read
fresh **from the registry hive** (Machine then User, removing anything absent from the hive) —
which is what a new logon resolves. `setx` does not reach an already-running process: last
session the flag read `user=[2]` and `proc=[]` at the same instant. The four live ones confirmed
ACTIVE in `describe()`; all fourteen held ones confirmed null/false; nothing set that nobody
authorised.

**B. ARTEFACT INTEGRITY.** Five md5s unchanged (`vlsi/sca/ep2_guard.py`); 0 of 6 drifted against
the **committed git blobs**; the resolved model path is what the registry claims; **the v6
tflite is FLOAT32** — verified by reading tensor dtypes from the interpreter, because an md5
proves *unchanged*, not *float32*. fp16 is amplified ~50x by `sigmoid(50·(a−τ))` and silently
flips AM-CPA UNKNOWN → known class.

**C. THE LIVE DECISION PATH.** Every stage exercised and counted, on production objects.

**D. THE ALERT CHAIN.** Hop by hop, with the honest terminal number and the named gaps
(websocket leg unbuilt, §2.11; no retry, queue or escalation, §2.12).

**E. THE OPERATOR SURFACE.** Four dashboard payloads at 200 **with a 401 control**;
`/ui/triage` reachable; the triage queue's emptiness explained by the band being unset, not by a
defect.

**F. READINESS & FAILURE MODES.** `gateway --check` → `ready: true`, and — the real check — that
it **REPORTS** what is emulated or absent rather than hiding it (HSM emulated, PKI anchor,
webhook destination). *A readiness check that says ready while a channel is dead is the defect.*

**G. TESTS.** Full suite **ALONE** under the promoted configuration, **≥ 897/0**. Five tests
carry the `wallclock` marker and flake under concurrent load; deselecting them leaves those bars
**UNMEASURED, not passing**. A single `test_handle_attack_dispatch[COMBINED]` red is **re-run
before it is believed**, and the assertion is **NEVER** relaxed.

**H. LEDGER RECONCILIATION.** Walk P1–P4's result docs; confirm every claimed artefact exists
and every claim still holds. Supersessions are corrected **in place, strike-not-delete**.

**I. REPO HYGIENE.** Git state clean; the untracked files present at session start named as
intentional or not.

---

## 4. THE DRESS REHEARSAL — P5 END TO END, WITHOUT THE BOARD

`models/robustness/live_traffic_run.py` is the P5 entry point. Its `--runs-dir` is a parameter,
and `vlsi/reports/p2_fp_runs/` carries `timing.csv` plus 94 `run<NN>.csv` in **exactly** the
schema it reads. So P5 can be rehearsed at full fidelity, on REAL data, with no board time, no
BTNU press and no ILA arm:

```
python models/robustness/live_traffic_run.py \
    --runs-dir vlsi/reports/p2_fp_runs \
    --out <scratch>/p45_dress_rehearsal.json \
    --queue-db <scratch>/p45_queue.sqlite
```

Without `--follow` it drains every row once and exits. It arms the RAW front-end through the
**registry** (`ZT_BOARD_SERIAL`, process-scoped, never `setx`), asserts the three promoted flags
are actually in effect, builds the pipeline from the **production** resolvers, runs a real
uvicorn on a thread of the same process, and probes the dashboard with a **carried** token.

### 4.1 PRE-REGISTERED EXPECTATIONS — written down before the run, so a diff is attributable

Read from the code, not guessed. `inference_engine.py:204` is
`is_attack = raw_is_attack if adjudicate else False`, and `live_traffic_run.py` computes
`attacks = sum(p["is_attack"])` over the tap sink and divides by `n_windows`.

| quantity | pre-registered value | source of the expectation |
|---|---|---|
| captures served | **94** | P2 / P2b |
| windows served | **2914** | P2 / P2b |
| `benign_false_positives` | **2** | P2b ON arm — the 12 w0 DPA are withheld, `is_attack=False` |
| `benign_fp_rate` | **2 / 2914 = 0.000686** | the harness's own denominator — **NOT** P2b's 2/2726 = 0.000734 |
| `warmup_exclusion.capture_boundaries_signalled` | **94** | P2b runtime counters |
| `warmup_exclusion.windows_blinded` | **188** | P2b |
| `warmup_exclusion.withheld_detections` | **12** | P2b |
| `window_alerts_10_3` | **0** | the 10:3 rung absorbed all REAL benign FPs in every prior run |
| `quarantine_decisions` | **0** | band unset — **needs a positive control** |
| `auth_carry.remints` | **0** | G1's carry-and-refresh |
| dashboard payloads | **4 × 200** | + a separate 401 control |

**THE DENOMINATOR IS PRE-REGISTERED AS A SUSPECTED FINDING.** The harness divides by *all
served* windows while P2b's committed ON-rate is over *adjudicated* windows only. If the run
confirms it, P5's headline FP rate is **not comparable** to the committed one and the gap is
attributable to a denominator, not to the detector. It is reported; **no bar is moved.**

**A BOUNDARY COUNT OF 0 IS THE SINGLE MOST IMPORTANT FAILURE THIS SESSION CAN CATCH.**

### 4.2 Traps in the rehearsal itself

1. **`JSONL` is hardcoded** to `models/robustness/reports/live_traffic_windows.jsonl`, which is
   **tracked**. `--out` defaults to the tracked `live_traffic_run.json`. Both are committed
   artefacts of the standing-goal live run. **Back both up, restore after, verify with
   `git diff`** — an unclean tree fails category I.
2. `--queue-db` must point at scratch. Never the deployed dashboard's queue.
3. The harness sets `ZT_BOARD_SERIAL` **in `os.environ` of its own process**. That is the §4.8
   L3 precedent and is **not** a promotion; the rollback is "the process exited".
4. Never run near `train_model_v5.py --stage clean|calib|adv` — they clobber the deployed v5 and
   six artefacts. Nothing in this session goes near them.
5. The replay compresses time and dedup is time-keyed, so page counts are **bounds**: diff
   against `[1, 2]`, never against a point.

---

## 5. A POSITIVE CONTROL FOR EVERY ZERO

Any check reporting 0 gets either an instrument control proving it *can* produce a non-zero, or
an explicit label. §4.8's inertness looked like a pass for exactly want of one.

| zero | control |
|---|---|
| `quarantine_decisions = 0` | in-process instrument check that the quarantine producer fires when the band is armed — **process-scoped, trivial, never `setx`**; the band's real-silicon inertness is closed territory and is not re-litigated |
| `window_alerts_10_3 = 0` | a synthetic run of ≥ 3-in-10 attack windows through the same rung, showing it *can* fire |
| UNKNOWN classifications = 0 on benign | a control input that routes to UNKNOWN, proving the v6 aux gate is not inert |
| alerts reaching a human = 0 | **ZERO BY DECISION, NOT BY DEFECT** — stated in those words; the P3 SYNTHETIC control (1→1→1→1→1) is cited, and a live in-process receiver leg re-runs it if cheap |
| every held flag null | the four live ones read non-null in the same instrument = the reader works |

---

## 6. THE COLD-START CHECK

Prove the system comes up on a machine that is **not** this one's warm state: a fresh
interpreter, an environment sourced from the hive, and an explicit answer on what a **fresh
checkout** would lack. Known already and to be confirmed and completed:

- `quarantine_queue` sqlite is **gitignored** — the dashboard deploy needed **two** steps for
  exactly this reason (`setx` + `db migrate`).
- **`vlsi/reports/p2_fp_runs/` is UNTRACKED** (`P2_FP_ACCURACY_RESULT.md:271`, "untracked,
  large"). The 94 REAL captures are therefore **not committed**, and a fresh checkout cannot run
  the P2b re-score or this rehearsal. The brief's word "committed" is corrected to
  "on-disk-but-untracked" in the result.
- the four `setx` values themselves are **host state, not repo state** — a fresh machine has
  none of them.

The deliverable is the **complete list of every non-repo artefact the live path depends on**.

---

## 7. GATES

| G | gate |
|---|---|
| G1 | `P45_PLAN.md` committed **before** any check is run |
| G2 | the four-column readiness ledger, every row filled or its gap stated as a FINDING |
| G3 | the dress rehearsal run end to end through the PRODUCTION resolvers, every number diffed against the committed docs |
| G4 | `warmup_exclusion` counters **non-zero** and equal to P2b's 188 / 94 / 12 |
| G5 | a positive control, or an explicit label, for **every** zero |
| G6 | the cold-start answer with the full non-repo dependency list |
| G7 | full suite **ALONE** under the promoted configuration, **≥ 897/0** |
| G8 | five md5s unchanged; 0 of 6 drifted |
| G9 | the four live flags **undisturbed**; **no `setx` issued** |
| G10 | no bar, band or threshold re-tuned; no test relaxed |
| G11 | the GO/NO-GO put to the user as questions, at minimum the webhook pair |
| G12 | `P45_RESULT.md` + ticks in `FUTURE_WORK.md` and `current_state.md` |

---

## 8. TRAPS

- **A test passing is NOT proof a thing runs in production.** Column 3 needs a runtime counter
  or a log line, not a green test.
- **A harness-local object is not the live one.** Resolve through the production resolvers and
  assert against the LIVE alerter / pipeline / registry — P3 had to pin exactly this.
- **An armed flag with no producer reads identically to a working one.** Prove the producer
  fires.
- `setx VAR ""` **blanks rather than deletes**; empty is treated as unset throughout.
- **Do not disturb the four live flags.** Rollbacks are in the deployment ledger.
- **`Get-Content` / `Set-Content` MOJIBAKE this repo's UTF-8 Markdown.** Edit every `.md` with
  the Edit tool only. Grep for mojibake before committing.
- PowerShell 5.1: no `&&`, no ternary; a here-string's closing `'@` sits at column 0; long
  commit messages go through `git commit -F`.
- **Run the full suite ALONE.**
- **Label every number SYNTHETIC / HYBRID / REAL.** Never average across provenance.

---

## 9. STANDING CONSTRAINTS

- **NO BAR, BAND OR THRESHOLD IS RE-TUNED**, and **no test is relaxed to make a check pass.** If
  a check fails, **that is the finding**, and it is reported with the failure in full.
- **No new `setx` without asking**, and only if the check proves a promotion is MISSING.
- **PURE WORK:** no board time, no BTNU press, no ILA arm, no capture campaign, no ESP32.
- No v7, no base retrain, no ep2 revival, no feature building, no tuning.
- The fourteen held flags are **not re-litigated**. A new reason one must move is a **finding** —
  reported and asked about, never flipped.

---

## 10. STUCK PROTOCOL

- **A check fails →** attribute it before believing it. A flag's suite red is **guilty until
  read**: that count fell 8 → 7 → 6 by attribution alone. Then report; do not repair by
  relaxing.
- **A defect is found that would break P5 →** state it, size it, and **ASK** whether to fix it
  here or book it. Do not silently expand this into a build session.
- **An md5 moves or an artefact drifts →** **STOP**, change nothing further, report. Nothing in
  this session should touch a weight.
- **Anything ambiguous about promotion →** ask the user. That decision has always been theirs.

---

**Terminal state: a P4.5 result document, findings reported, nothing promoted, nothing relaxed,
and the GO/NO-GO for P5 put to the user. P5 runs in its own fresh session, and only on a go.**

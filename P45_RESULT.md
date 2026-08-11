# P4.5 RESULT — THE FINAL PRODUCTION DEPLOYMENT CHECK

**Closed 2026-08-11.** Plan `P45_PLAN.md` (`49a393b`), committed **before any check was run**.
Inserted by the user between P4 and P5, the same way P2b was inserted between P2 and P3.

**A VERIFICATION SESSION. NOTHING WAS PROMOTED, NOTHING WAS TUNED, NOTHING WAS BUILT.** No
`setx` was issued. No bar, band or threshold was moved. No test was relaxed. No board time, no
BTNU press, no ILA arm.

**THE HEADLINE: P5 IS GO, WITH TWO DEFECTS TO RULE ON FIRST.** The deployed path is landed,
selected and — for the first time proved rather than assumed — **executed**, with a runtime
counter behind every claim. Eight findings are reported below; **one of them (F2) would have
made P5 report a number that is not comparable to any committed figure**, which is precisely the
failure this session was inserted to prevent.

---

## 1. THE READINESS LEDGER — the centrepiece

Four columns, each proved independently. **IMPLEMENTED** = committed code + a test.
**PROMOTED** = the value read fresh from the registry hive. **EXERCISED** = a runtime counter or
a log line from the LIVE path, never a green test. **EVIDENCE** = the number, with provenance.

| # | change | IMPLEMENTED | PROMOTED (hive, read fresh) | EXERCISED (runtime counter / log line) | EVIDENCE |
|---|---|---|---|---|---|
| L1 | `ZT_MODEL_VERSION=v6` — aux-gate model | `9379447d…h5` / `764bee4e…tflite`, md5-guarded | **USER hive `v6`** | resolved artefact served all 2914 windows; **9-wide output head used** | `models/trained/zerotrust_ai_v6.tflite`, float32, 1.809 MB — **REAL** |
| L2 | `ZT_WINDOW_ALERT=10:3` consensus rung | `test_window_alert.py`, incl. `test_10_3_reproduces_the_offline_campaign_behaviour` | **USER hive `10:3`** | engine after pipeline construction: `_window` deque **maxlen 10, threshold 3**; `window_alerts` counter = **0** on benign, **and the rung fires on the 3rd attack in 10** (control C1) | 0 / 2914 — **REAL**; control **SYNTHETIC** |
| L3 | `ZT_TRIAGE_UI=1` — operator route | dashboard route tests | **USER hive `1`** | `/ui/triage` → **200, 12 431 bytes** text/html | **REAL** (live HTTP) |
| L4 | **`ZT_WARMUP_EXCLUDE=2`** — the P4 promotion | `test_warmup_exclude.py` (39 tests) | **USER hive `2`** | **`warmup_captures_seen` 94 · `warmup_blinded` 188 · `warmup_suppressed_detections` 12** — reproduced **independently in two harnesses** | 188 / 94 / 12 — **REAL**, identical to P2b |
| L5 | RAW front-end via the **registry rung** | `boards.yaml` + D6 resolution | **n/a — a different mechanism**; `ZT_RAW_FRONTEND` **stays null** | live extractor singleton: `raw_frontend_active true`, `source "registry"`, serial `210292B578F2A`, **gain 0.118844, mu_dev 2859.0** | **REAL** |
| L6 | P3's webhook delivery leg | `alert_webhook.py`, 34 tests | **HELD — null, by decision** | armed process-scoped: **dispatched 1 → delivered 1, HTTP 200 receipted** | **REAL** 1, **SYNTHETIC** control 1 |
| L7 | P3's alert-object + dedup chain | `alerter.py`, pinned | n/a — always on | **detections 2 → created 2 → past dedup 1 → dispatched 1 → delivered 1**, 0 delivery failures | **REAL**, 94 captures |
| L8 | P2b's six visibility surfaces | pinned per surface | rides on L4 | **observed firing**: per-capture INFO ×94 (`Capture boundary … withholding … next 2 window(s)`) and the withheld WARNING naming class+confidence (`class=DPA confidence=0.970`) | **REAL** |
| L9 | P2b's `adjudicated=false` store tag | pinned | rides on L4 | **the weakest cell in this table, and labelled so:** the withheld counter is 12 and the tagging branch is on that path, but **no store entry was inspected** — the store is inert today (`influx_client=None`, in-memory fallback). **Counter-level, not store-level** | **REAL**, 12 |
| L10 | production feeder signals `begin_capture()` | `test_the_production_feeder_signals_the_boundary` | rides on L4 | **boundaries signalled = 94**, one per capture — **not 0** | **REAL** |
| L11 | E2's dashboard-payload fix (P1) | route tests | n/a | **4 × 200** in the rehearsal; **5 × 200 / 5 × 401** in the dedicated probe | **REAL** |
| L12 | G1's carry-**and**-refresh token | `TokenCarrier` | n/a | `mints 1, refreshes 0, **remints 0**, carried true`; TTL read back as **900 s** | **REAL** |
| L13 | `ZT_TRIAGE_BAND` / `ZT_TRIAGE_PERSIST` held | provenance assertions | **null, confirmed ×3 scopes** | quarantines **0** — **and the producer fires 19/200 when armed** (control C3) | **REAL** 0; control **SYNTHETIC** |
| L14 | the other eleven held flags | n/a | **absent from machine, user AND process hives** | n/a — held by decision, reasons in `P4_RESULT.md` §2 | — |

**Every EXERCISED cell is filled with a number, and none rests on "the test passes".** One
qualification, stated rather than buried: **L9 is counter-level, not store-level** — the store
was not read, because it is inert today. It is the only row that is not a direct observation of
the thing itself.

---

## 2. THE DRESS REHEARSAL — P5 END TO END, WITHOUT THE BOARD

`models/robustness/live_traffic_run.py` — **the exact P5 entry point** — run over
`vlsi/reports/p2_fp_runs/` (94 REAL captures + `timing.csv`, the schema it already reads),
through the **production resolvers**, with a real uvicorn on a thread of the same process.

### 2.1 Pre-registered vs measured — every number hit

| quantity | pre-registered (`P45_PLAN.md` §4.1) | measured | |
|---|---|---|---|
| captures served | 94 | **94** | ✅ |
| windows served | 2914 | **2914** | ✅ |
| benign false positives | 2 | **2** | ✅ |
| raw class counts | — | **NO_ATTACK 2900 · DPA 12 · FAULT 2** | ✅ = P2's 14 detections, split 12 withheld / 2 surviving |
| `capture_boundaries_signalled` | 94 | **94** | ✅ **not 0** |
| `windows_blinded` | 188 | **188** | ✅ |
| `withheld_detections` | 12 | **12** | ✅ |
| `window_alerts_10_3` | 0 | **0** | ✅ (control: the rung fires) |
| `quarantine_decisions` | 0 | **0** | ✅ (control: the producer fires) |
| `auth_carry.remints` | 0 | **0** | ✅ |
| dashboard payloads | 4 × 200 | **4 × 200** | ✅ |
| inadmissible captures | 0 | **0** | ✅ |
| arm-log collisions | none | **none** | ✅ |
| `benign_fp_rate` | **2/2914 = 0.000686** | **0.000686** | ⚠️ **as pre-registered — and this is finding F2** |

**One field in the rehearsal artefact is meaningless and is NOT diffed:**
`e2e_capture_to_verdict_ms` comes back at ~8 × 10⁷ ms. It is epoch arithmetic between
months-old producer timestamps in the P2 `timing.csv` and today's clock — an artefact of
replaying a historic corpus, not a latency. It is real only at P5, where producer and consumer
run together. Per-window and inference latency (mean **10.4 ms** / **3.70 ms**) are measured
this session and are sound.

Margin minimum came back **0.125333** — P2b's committed survivor `run186` w29 margin, to six
places, reached through a different code path. The capture census reproduced **296 arms / 96
presses / 94 admissible, yield 0.9792 per press**. Provenance **REAL** throughout: Nexys A7-50T,
JTAG `210292B578F2A`, one board, **benign only**.

**THE SINGLE MOST IMPORTANT RESULT: `capture_boundaries_signalled = 94`, NOT 0.**
`ZT_WARMUP_EXCLUDE` is **not inert**. It is promoted *and* running, and the number it produces
is the number P2b committed.

### 2.2 The alert chain, counted at every hop, under the DEPLOYED configuration

`models/robustness/alert_chain_run.py`, warm-up armed at the deployed `2`:

| hop | REAL (94 benign captures) | SYNTHETIC control |
|---|---|---|
| detections | **2** | 1 |
| alert objects created | **2** | 1 |
| past the 60 s dedup | **1** *(1 suppressed)* | 1 |
| dispatched | **1** | 1 |
| **received + 2xx receipted** | **1** | 1 |
| delivery failures | **0** | 0 |

This reproduces P3's committed C1 arm (2 detections → 1 page) exactly, and its `runtime_stats`
**independently** re-report 188 / 94 / 12 — a second, separate instrument agreeing with the
first. The receiver's own record agrees with the pipeline's counters (2 = 1 + 1, counted at both
ends). Gate **PASS**.

**Page counts are a LOWER BOUND and are labelled so.** 2914 windows served in 34.8 s against a
60 s time-keyed dedup, while 94 presses take tens of minutes on the board. Pages ∈ **[1, 2]**
under the deployed configuration. **The dedup window was not touched.**

### 2.3 The number that reaches a human today: **ZERO, BY DECISION**

The `delivered = 1` above required arming `ZT_ALERT_WEBHOOK_URL` **process-scoped** at a
receiver this session started. On the deployed host the webhook pair is **HELD**
(`P4_RESULT.md` §3), so **an unattended deployment today raises alerts into a log line and
reaches nobody.** That is a recorded decision, not a defect — and it is stated here in those
words because a readiness report that omits it would be dishonest. It is GO/NO-GO question **Q1**
below.

---

## 3. A POSITIVE CONTROL FOR EVERY ZERO

§4.8's `enqueue()` reported 0 quarantines and read as a clean result; it had no producer. So
every zero here carries an instrument control.

| zero | control | result |
|---|---|---|
| `window_alerts_10_3 = 0` on 2914 REAL benign windows | drive the **live pipeline's** rung with 3 attacks in a 10-deque | **FIRES** on the 3rd → the 0 is a real zero. **SYNTHETIC** |
| UNKNOWN classifications = 0 on REAL benign | AM-CPA ladder through the deployed v6 | depth 0.00 → **0/24 UNKNOWN** (negative control); depth 0.30 → **24/24**; 0.60 → **24/24**; 1.20 → **14/24**. **The v6 aux gate is not inert.** **SYNTHETIC** |
| `quarantine_decisions = 0` | arm the band process-scoped (`0.0:0.2`) and count what the producer emits | **19 quarantine / 99 block / 82 allow of 200** → the producer is reachable; 0 with the band unset is **configuration**, not §4.8's defect. **SYNTHETIC** |
| `delivery_failures = 0` | every dispatched alert produced a receipt, counted at **both** ends | **1 = 1** REAL, **1 = 1** SYNTHETIC |
| alerts reaching a human = 0 | **ZERO BY DECISION, control not applicable** — the channel is held, not broken; the in-process leg proves it works the moment it is armed | stated, §2.3 |
| eleven held flags = null | the four live flags read non-null in the **same** instrument | the reader works |
| `inadmissible = 0`, collisions = 0 | the unrelaxed 1024/1024 census bar, imported not restated | 94/94 admissible |

**No zero in this document stands unaccompanied.**

---

## 4. THE COLD-START CHECK

A fresh interpreter under an environment **sourced from the registry hive** (Machine then User,
with anything absent from both hives **removed** from the process block — exactly what a new
logon resolves) resolves the deployed configuration correctly: `v6` / `10:3` /
`warmup_exclude 2, active, is_evidenced` / `ZT_TRIAGE_UI 1`, and every held flag null.

### Every non-repo artefact the live path depends on

| artefact | state | what a fresh checkout must do |
|---|---|---|
| `gateway/db/ztiot_dev.sqlite` | **gitignored** (`.gitignore:95`) | `python -m gateway.db.migrate` — this is why the dashboard deploy needed **two** steps |
| `certs/ca-chain.crt`, `gateway.crt`, `gateway.key`, `ca.key` | **ALL gitignored** (`.gitignore:16-28`); only `.gitkeep` is tracked | **regenerate the entire PKI.** A fresh checkout has **no trust material at all** and `check_pki()` cannot pass — see **F5** |
| `vlsi/reports/p2_fp_runs/` — the **94 REAL captures** | **on disk, UNTRACKED** (`P2_FP_ACCURACY_RESULT.md:271`, "untracked, large") | cannot be recovered from the repo; a fresh checkout **cannot** run the P2b re-score or this rehearsal |
| the four `setx` values | **host registry state, not repo state** | four `setx` calls + a new logon |
| board `210292B578F2A` on JTAG | hardware | P5 only |
| `vlsi/reports/frontend_calibration.json`, `config/boards.yaml`, `models/trained/*` | **TRACKED** ✅ | nothing |

**Correction to the brief:** the 94 captures are **not committed**. They are on disk and
untracked. Every claim in this document that rests on them is REAL data with a **host-local**
provenance, and that is stated rather than implied.

---

## 5. FINDINGS — eight, none repaired by relaxing anything

### F2 — **THE ONE THAT WOULD HAVE BROKEN P5.** The FP-rate denominator is wrong, and the harness contradicts itself about it

`live_traffic_run.py` computes `benign_fp_rate = attacks / n_windows` over **all served**
windows. With `ZT_WARMUP_EXCLUDE` promoted, 188 of those windows were **inferred but never
adjudicated** — they cannot be false positives, and P2b's committed ON-rate is explicitly over
**adjudicated** windows only.

| | denominator | rate |
|---|---|---|
| the harness, as it will run at P5 | 2914 (all served) | **0.000686** |
| P2b, committed | 2726 (adjudicated) | **0.000734** |

Worse, the harness's own `HOW_TO_READ_THE_FP_RATE` string — written to the evidence file —
states *"SET: the rate is over ADJUDICATED windows only"*. **That is false of the number it
computes.** So P5 would emit a rate that is understated by the blinded windows **and** a caption
asserting the opposite, and a reader diffing it against P2b would find a discrepancy with no
attribution.

The error is small in magnitude and total in kind: it is a **provenance** defect, not a
detection defect. Nothing about the detector is implicated — 2 false positives is 2 either way.
**Size: one line for the denominator plus one for the caption, and one test pinning
`adjudicated = served − blinded`.** ~~**NOT FIXED — this is Q2 below.**~~ **FIXED 2026-08-11 on the user's ruling — §10.1/§10.2. The rate is now 2/2726 = 0.000734, P2b's committed figure.**

### F1 — `deployed_flags` records 4 of 15 flag states, not 15

The evidence file records `ZT_MODEL_VERSION`, `ZT_WINDOW_ALERT`, `ZT_TRIAGE_UI` and
`ZT_WARMUP_EXCLUDE`. The other eleven are absent, so P5's artefact cannot answer "what else was
set?" without trusting a separate note. **The P5 row's own literal requirement is met** —
`ZT_WARMUP_EXCLUDE` is recorded whether set or unset, test-pinned by
`test_the_live_run_records_the_flag_STATE_either_way` — so this is a gap against the P4.5 check,
not a broken promise. **Size: a dict comprehension over the fifteen names, plus a test.**
~~**NOT FIXED — Q3 below.**~~ **FIXED 2026-08-11 — §10.1. And the count is EIGHTEEN, not fifteen: P4's 15-row table excludes the three flags already live before P4.**

### F3 — `alert_chain_run.py` can no longer run on the deployed host

Line 278 asserts `ZT_WARMUP_EXCLUDE` is unset, "to reproduce the DEPLOYED configuration".
**P4's promotion inverted that**: the deployed configuration now *has* the flag set, so the
guard's stated intent and its literal text point in opposite directions and the harness aborts
on the very host it was written to certify. This session ran it with the variable scrubbed and
`--warmup-exclude 2` passed, which reproduces the deployed behaviour exactly — but the run's own
output then records `"promoted": false`, which is **no longer true**.

**Does not break P5** (P5 uses `live_traffic_run.py`). It breaks *reproduction of P3's committed
evidence* on the deployed host. **Reported, not fixed** — it is P3's artefact and editing an
assertion is the move this project does not make without asking.

### F4 — the 10:3 rung is armed by the PIPELINE, not by the engine

`InferenceEngine.__init__` leaves `_window = None`; only
`MonitoringPipeline._arm_sliding_window` arms it. A bare `get_inference_engine()` therefore runs
**single-trace with `window_alert` permanently `False`**, while `describe()` cheerfully reports
`window_alert_active: true` — the flag is *resolved*, just not *applied* to that object.

**The deployed path is correct** (it always goes through the pipeline). This is recorded because
it caught this session's own first control: it drove a bare engine, read `False`, and looked
exactly like a dead rung. **The control was wrong, not the product — a flag's red is guilty
until read.** Any future harness that skips the pipeline will silently measure a different
product.

### F5 — cold start: a fresh checkout has **no PKI material at all**

`certs/*.key`, `*.crt`, `*.pem` are all gitignored; only `certs/.gitkeep` is tracked. This is
correct for secrets and it means the PKI must be **regenerated**, not restored, on any new host.
`gateway --check`'s `pki` block passes here only because this host's `certs/` predates the
check. Listed in §4; no action proposed — committing keys is the worse option.

### F6 — repo hygiene: `vlsi/reports/p2_fp_runs/` is untracked but **NOT gitignored**

Unlike the ep2 artefacts (deliberately untracked **and** gitignored, so `git add -A` cannot
sweep them), the 94 captures and the six `vlsi/p2_block*.out` Vivado logs (7 555 lines) are
untracked and **unignored**. A `git add -A` would commit 193 CSVs plus the logs. Both are
**intentional session residue** of the P2 campaign — the captures are the corpus every
re-score reads, the `.out` files are Vivado batch logs. **Recommend a `.gitignore` entry;
proposed as Q4, ~~not applied~~ **APPLIED 2026-08-11 — §10.1; `git status` is now fully clean.**

### F7 — readiness **reports** the dead channel but does not **gate** on it

`gateway --check` → `ready: true`, and to its credit it discloses rather than hides: `hsm`
carries `emulated: true` with a bring-up pointer, `pki` carries `is_development_root: true` and
days-to-expiry, and `ai_model` carries `alert_webhook: null, alert_webhook_armed: false`.
**But `ready: true` is unaffected by any of them.** An operator who reads the top-level boolean
and not the fields would field a system whose pager goes nowhere. Stated, not changed —
altering readiness semantics is nobody's authorisation this session.

### F8 — the gateway leaf certificate expires in **86 days** (2026-11-06)

Surfaced by `check_pki()` exactly as §2.7 built it to be. Not a P5 blocker; a fielding fact with
a date on it.

---

## 6. GATES

| G | gate | result |
|---|---|---|
| G1 | `P45_PLAN.md` committed **before** any check | **PASS** — `49a393b` |
| G2 | four-column ledger, every gap stated as a finding | **PASS** — §1, 14 rows, every EXERCISED cell a number |
| G3 | dress rehearsal through the PRODUCTION resolvers, diffed | **PASS** — §2, every pre-registered number hit |
| G4 | warm-up counters **non-zero** = P2b's 188 / 94 / 12 | **PASS** — reproduced in **two** independent harnesses |
| G5 | a positive control, or an explicit label, for every zero | **PASS** — §3, seven zeros, none unaccompanied |
| G6 | cold-start answer + full non-repo dependency list | **PASS** — §4 |
| G7 | full suite **ALONE** under the promoted configuration | **PASS — 897 passed / 0 failed** (277.89 s). No wall-clock red, no re-run needed |
| G8 | five md5s unchanged; 0 of 6 drifted | **PASS** — all five OK; `models/trained/` clean against the committed blobs |
| G9 | four live flags undisturbed; **no `setx`** | **PASS** — verified in machine, user and process scope |
| G10 | no bar/band/threshold re-tuned; no test relaxed | **PASS** — the 60 s dedup, the 10:3 rung and the 0.20 band are untouched; F2 and F3 are **reported, not repaired** |
| G11 | GO/NO-GO put to the user | **PASS** — §7 |
| G12 | ticks in `FUTURE_WORK.md` and `current_state.md` | **PASS** |

**Extra guard:** the rehearsal overwrites two **tracked** artefacts
(`live_traffic_windows.jsonl`, `live_traffic_run.json`). Both were backed up, restored, and
verified byte-identical by md5; `git status` is back to its session-start state.

---

## 7. GO / NO-GO FOR P5 — the decisions are the user's

**RECOMMENDATION: GO, after ruling on Q1–Q2.** ~~*(pending)*~~ **RULED AND EXECUTED 2026-08-11 — the user authorised all four; see §10.** The deployed path is proved landed, selected and
executed. Nothing found here says the system is unsafe to run; two findings say P5's *report*
would be wrong or thin.

**Q1 — the webhook pair. Arm it for P5, or run with alerting reaching nobody?**
Today an unattended deployment raises alerts into a log line. P4 held the pair for one reason:
no durable endpoint. **That reason is now soft** — `tools/alert_receiver.py` exists, is proven,
and could run as a durable process for the duration of P5, which would make P5 the first live
run whose pages provably reach a destination. Against: dispatch is **synchronous and blocks the
serving loop up to 3 s per detection** if the endpoint dies mid-run, validation is **syntactic
only**, and the suite itself POSTs ~2 real alerts to whatever is armed. **Recommendation: arm
it, process-scoped inside the P5 run only — not a `setx`** — so P5 measures a real chain without
a permanent promotion. Both variables or neither.

**Q2 — F2, the FP denominator. Fix before P5, or book it?**
**Recommendation: fix before P5.** It is two lines and one test, it is squarely inside this
session's mandate ("a fix for a defect that would break P5"), and left alone it makes P5's
headline number non-comparable to every committed figure *and* mislabelled by the harness's own
caption. Booking it means P5's result doc needs a correction footnote on its main result.

**Q3 — F1, `deployed_flags` at 4 of 15. Extend before P5, or book it?**
**Recommendation: extend** — a dict comprehension and a test, and it makes P5's artefact
self-describing. Lower stakes than Q2; the P5 row's literal requirement is already met.

**Q4 — F6, add `vlsi/reports/p2_fp_runs/` and `vlsi/p2_block*.out` to `.gitignore`?**
**Recommendation: yes.** It removes a live `git add -A` hazard and matches the ep2 precedent.

**Not on the table, and recorded so they are not re-litigated:** the fourteen held flags
(`P4_RESULT.md` §2), the band's real-silicon inertness, `ZT_RAW_FRONTEND` / `ZT_BOARD_SERIAL` on
this host, and any bar, band or threshold.

---

## 8. THE UNATTENDED READING

- **The fix is on, and it is running.** `ZT_WARMUP_EXCLUDE=2` is promoted *and* exercised:
  94 boundaries, 188 windows blinded, 12 detections withheld. P5 will measure the fixed system,
  and if it reports w0 DPA misfires that will be a real regression rather than an unpromoted fix.
- **The blind window is live and visible.** 45.9 ms per capture is unadjudicated in production.
  The per-capture INFO and the withheld WARNING (`class=DPA confidence=0.970`) were **observed
  firing**, not inferred. The k ≥ 3 hole is unchanged: an attack exactly 3 windows long starting
  at power-up never pages.
- **Alerting still reaches nobody on this host**, by decision. One URL plus one channel value
  closes it; until then a page costs a log line, which is not a smaller cost but an unmeasured
  one.
- **Nothing retries, queues or escalates an undelivered page** (§2.12), and the **websocket leg
  is still unbuilt** (§2.11). Both remain named gaps.
- **The operator surface is real and it is closed**: 5 × 200 authenticated against 5 × 401
  unauthenticated. The triage queue is legitimately empty because the band is unset — proved by
  a producer that fires 19/200 the moment it is armed.

---

## 9. WHAT CHANGED IN THE PROJECT'S CLAIMS

1. **"Promoted" is now separated from "exercised" with evidence**, for every deployed change.
   This is the first document in the project that carries a runtime counter for every row.
2. **F2 — the live harness's FP denominator is wrong** and its own caption contradicts it. No
   committed number is invalidated (P2b's 2/2726 stands; the rehearsal's 2/2914 is the harness's
   figure and is labelled as such).
3. **F3 — `alert_chain_run.py` is now unrunnable on the deployed host**, because P4's promotion
   inverted a guard written when the flag was unset.
4. **F4 — the 10:3 rung lives on the pipeline, not the engine**, and `describe()` reporting
   `window_alert_active: true` says nothing about any particular engine object.
5. **The 94 REAL captures are UNTRACKED, not committed** — corrected against the brief.

---

~~**Terminal state: P4.5 CLOSED. Suite 897/0 ALONE under the promoted configuration. Five md5s
unchanged. 0 of 6 drifted. Four live flags undisturbed. Nothing promoted, nothing relaxed,
nothing tuned. Eight findings reported; Q1–Q4 await the user. P5 runs in its own fresh session,
and only on a go.**~~ Struck, not deleted — **Q1–Q4 were RULED YES by the user the same day and
EXECUTED. See §10.**

---

## 10. ADDENDUM — Q1–Q4 RULED AND EXECUTED, 2026-08-11

**The user authorised all four ("proceed with all the ones before P5"). All four are done, and
executing them found a NINTH defect that none of the four checks would have caught.**

Still true and re-verified after every edit: **no `setx`, nothing promoted, no bar/band/threshold
moved, no test relaxed, five md5s unchanged, 0 of 6 drifted, the four live flags undisturbed.**

### 10.1 What was done

| Q | change | pinned by |
|---|---|---|
| **Q1** | `live_traffic_run.py --alert-webhook` — arms the webhook pair **process-scoped** at an `AlertReceiver` started **in-process**, so the endpoint cannot be dead because the run owns it. **P4's hold is discharged for the run's duration without a promotion.** Default OFF, OFF byte-identical. Carries P3's three mitigations verbatim: channels read back through the **production** resolver, the **live** alerter asserted to carry the URL (`get_alerter` cache dropped first), and the chain **counted at both ends** | 6 tests |
| **Q2** | the FP rate now divides by **ADJUDICATED** windows (`served − blinded`), and so does the Clopper–Pearson `n`. `windows_adjudicated` / `windows_blinded` are recorded so the rate is auditable from the artefact alone. `benign_fp_rate_all_served` kept for continuity and **labelled as understating**. The caption that asserted the opposite of the computation is corrected | 4 tests |
| **Q3** | `core.config.settings.ALL_DEPLOYMENT_FLAGS` — a **new** constant (the narrow, test-pinned `DEPLOYMENT_FLAGS` was deliberately **not** widened). **The count is 18, not 15**: P4's table has 15 rows because it excludes the three flags already live before P4; the self-describing artefact needs the union, 4 live + 14 held | 3 tests |
| **Q4** | `vlsi/reports/p2_fp_runs/` and `vlsi/p2_block*.out` added to `.gitignore`. **`git status` is now fully clean** for the first time this session | 2 tests |

### 10.2 Proved end to end, not just tested

The rehearsal was re-run through the same P5 entry point, `--alert-webhook` armed:

| | before | after |
|---|---|---|
| benign FP rate | 2 / 2914 = **0.000686** | **2 / 2726 = 0.000734** — P2b's committed figure, exactly |
| CI95 | over 2914 | **[8.9e-05, 0.002648]** over 2726 |
| alert chain | dispatched 1, **delivered 0** | detections 2 → created 2 → past dedup 1 → dispatched 1 → **delivered 1, receipted 2xx** |
| received by the endpoint | 0 | **1**, and `counted_at_both_ends_agree` |
| `deployed_flags` | 4 states | **18 states** |

Everything else reproduced unchanged: 94 captures / 2914 windows / 2 FP / 188 blinded / 94
boundaries / 12 withheld / 0 window alerts / 0 quarantines / margin min 0.125333. **REAL**.

### 10.3 F9 — THE NINTH DEFECT, found by executing Q1 and not by any check that preceded it

The first armed run reported **`dispatched: 1, delivered: 0, delivery_failed: 0`** — an alert
that went nowhere with **nothing recording a failure**.

`build_pipeline()`'s docstring said *"The LIVE objects, wired as `gateway/startup.py` wires
them."* **That was false for the alert path.** Production passes four arguments
(`gateway/startup.py:368`): engine, extractor, **`alerter=get_alerter_or_none()`** and
**`alert_channels=default_alert_channels()`**. The harness passed the first two. So
`MonitoringPipeline` fell back to `self._channels = ["websocket"]` and **built its own**
`SecurityAlerter` — which *does* pick the URL up from the environment and therefore **looks
armed** — while `send_alert(alert, ["websocket"])` never reaches the webhook branch.

Three separate safety nets failed to catch it, and that is the finding:

1. **Both arming assertions passed.** They check `default_alert_channels()` and the **gateway's
   shared alerter** — neither is the object the pipeline actually used.
2. **The unroutable warning could not fire.** `monitoring_pipeline.py:61` warns only for an
   **INJECTED** alerter; this one was self-built.
3. **`dispatched` was incremented.** The websocket branch returns success, so the counter that
   exists to prove delivery reported progress.

**This is P3's break C resurrected through a different door**, and it is the strongest available
evidence for this session's premise: *a harness-local object is not the live one*, and the gap
between PROMOTED and EXERCISED is where the defects live. Fixed by making `build_pipeline()`
actually mirror production, pinned by
`test_build_pipeline_wires_the_alert_path_as_production_does`.

### 10.4 Suite

**913 passed / 0 failed ALONE** (897 + **16 added**), 149.74 s.

**Disclosed rather than smoothed over:** the *first* full run showed **912 passed / 1 failed** —
`test_handle_attack_dispatch[AttackType.FAULT-emergency_key_wipe]`. It was **attributed before
being believed**, per the standing rule: it carries the `wallclock` marker, it passes **8/8 alone
in 0.09 s**, and its assertion was **not touched**. It is §2.9's documented flake — and note it
landed on a **different parametrisation** than the previously recorded `[COMBINED]`, which
**strengthens** §2.9's diagnosis that this is cumulative host state rather than one bad case.
The clean re-run is the reported result; the red is reported too.

### 10.5 What this changes for P5

- **P5 should run with `--alert-webhook`.** The chain is then counted end to end and
  "reached a human" is a number, not a log line. Unarmed, the artefact now says so in those
  words (`ZERO, BY DECISION`) rather than leaving a 0 to be misread as a delivery failure.
- **P5's FP rate is now directly comparable** to P2b's committed 0.000734.
- ~~**F3 remains OPEN and deliberately untouched** — `alert_chain_run.py:278` still aborts on the
  deployed host. It was not in Q1–Q4, and editing another session's assertion is not a thing to
  do unasked. **F5, F7 and F8 also remain open**, as recorded.~~ **SUPERSEDED — ALL FOUR WERE
  CLOSED AT P4.6 (2026-08-11), `P46_RESULT.md`.** The user inserted P4.6 for exactly this, and
  it also raised **F10** (the three device leaves expire 2026-11-06 and `check_pki()` is blind to
  them), which is **open and awaiting a ruling**.

**Terminal state: P4.5 CLOSED, Q1–Q4 executed. Suite 913/0 ALONE. Five md5s unchanged. 0 of 6
drifted. Four live flags undisturbed. Nothing promoted, nothing relaxed, nothing tuned. Nine
findings;** ~~F3, F5, F7 and F8 open and booked.~~ **F3, F5, F7 and F8 were CLOSED at P4.6 —
`P46_RESULT.md`, suite 950/0 — which also raised F10, still open.** **P5 runs in its own fresh
session, on a go.**

> **DO NOT READ THIS DOCUMENT AS THE CURRENT STATE.** It is P4.5's record, superseded on its four
> open findings by `P46_RESULT.md` the same day. Strike-not-delete, per §6 — the P4 row was
> misread as an undone P4 once already, and four closed findings would be rediscovered the same
> way.

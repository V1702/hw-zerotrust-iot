# TRIAGE + OVERSIGHT DASHBOARD — handoff (FUTURE_WORK §4)

> **Status: T0–T6 COMPLETE 2026-08-01. ✅ THE DASHBOARD IS DEPLOYED** — the user
> instructed "promote and deploy the web dashboard" on 2026-08-01, so
> `ZT_TRIAGE_UI=1` was promoted out of the batch. **`ZT_TRIAGE_BAND` was NOT** —
> see §9.
> Plan of record: `TRIAGE_DASHBOARD_PLAN.md`. Step-0 evidence:
> `vlsi/reports/triage_queue_rate_probe.json`. T2 evidence:
> `vlsi/reports/triage_band_verify.json`. Deployment evidence: §9 below.

---

## 1. What shipped

| task | what | flag |
|---|---|---|
| **T0** | `/api/v1/dashboard/system_health` resolves model metadata from `active_version()` and publishes `describe()`'s configuration + armed guardrails | none (bug fix) |
| **T1** | `core/ai_defense/triage_band.py` — allow / quarantine / block, keyed on **margin** | `ZT_TRIAGE_BAND` (unset) |
| **T2** | window-level quarantine consensus, reusing `enable_sliding_window`'s deque | `ZT_WINDOW_ALERT` (already 10:3) |
| **T3** | `quarantine_queue` table + `gateway/db/quarantine_queue.py` repository | none (empty unless T1 armed) |
| **T4** | `/dashboard/triage`, `/triage/queue`, `/triage/queue/{id}`, `…/adjudicate`, `/dashboard/metrics` | none (authenticated, additive) |
| **T5** | `gateway/api/static/triage_dashboard.html` served at `/ui/triage` | `ZT_TRIAGE_UI` (unset) |
| **T6** | this document + gates below | — |

**Flags added, both default OFF:** `ZT_TRIAGE_BAND="<conf_lo>:<margin_lo>"`
(recommended `"0.0:0.20"`), `ZT_TRIAGE_UI=1`. Rollback for each is unsetting it.
Neither is set anywhere on this host, and no `setx` was run.

---

## 2. Gates

| gate | result |
|---|---|
| `pytest` | **609 passed / 0 failed** (baseline 525; +8 T0, +31 T1/T2, +17 T3, +18 T4, +10 T5) |
| `verify_v5_gates.py` | **10/10 PASS** |
| `verify_g10_pjdl_closure.py` | **12/12 PASS** |
| `verify_workstream_d.py` | **PASS 4/4** incl. the `describe()` baseline |
| `python -m gateway --check` | `ready: true` |
| five frozen artefacts | **md5-identical** before and after every step |
| T2 band gate | `triage_band_verify.py` **PASS** — the deployed `decide()` reproduces every Step-0 rate inside its Clopper–Pearson CI |

No training, no weights touched, no eval generator edited, no test deleted,
skipped or xfailed, no bar amended.

---

## 3. The design, and why it is what it is

**Margin, not confidence.** Step 0 measured both. `c<0.90` quarantines **41.3%**
of benign VRIPPLE-s1.0 traffic — on traces the model classifies *correctly* —
which fails §4.3's own "a few percent ⇒ unmanageable" test by an order of
magnitude. `m<0.20` costs **0.0000** of plain benign, **0.0433** of the family
mixture and **0.0776** of worst-case VRIPPLE per trace, **0.0067** at the
deployed 10:3 consensus, and still recovers ~72% of what the binary rule
discards. The flag carries both bounds; the recommended point sets `conf_lo=0`.

**`is_attack` did not move.** `PolicyEngine`, `MicroSegmentation`, the alerter
and the phase-12 verifier all key off it. `decision` is a new field beside it. A
`block` is never downgraded to `quarantine` — the band is carved out of what is
currently **allowed**, so no existing detection weakens.

**Quarantine ≠ block.** Observe + log + flag while still serving. Fail-closed
stays a per-policy, per-device-class opt-in through `PolicyEngine`. Adjudication
is asynchronous always.

**The features are persisted, and that is the point** (§4.4). Six real captures
on one board are the binding constraint on both §3 research goals; a queue that
stores the trace alongside the human verdict is a labelled real-silicon data
source. Verdicts are constrained to `benign | attack | unclear` — `unclear` is
deliberate, because forcing a binary call on an ambiguous trace is how a
labelled set acquires wrong labels.

---

## 4. What this does NOT do — stated in the UI, not just here

**The band catches 0.000 of AM-CPA.** Detection of that family is entirely via
the open-set UNKNOWN head at ~0.999 confidence, where no uncertainty band
reaches. `GET /dashboard/triage` returns this as a `not_covered` field and the
dashboard renders it as a standing banner, because an operator who reads an
empty queue as "no attack activity" draws exactly the wrong conclusion.

§4 closes **neither** the AM-CPA low-depth floor (d50 0.042/window) **nor** the
0.8567 `stochastic_markov_glitch` recall. Both remain §3 work.

---

## 5. The open input: queue VOLUME

**Rate is measured. Volume is not, because windows-per-board-per-day is not
known.** The user's plan is to pin it by Cadence simulation and a run on the
Nexys A7-50T. It was not invented here.

`models/robustness/triage_queue_volume.py` computes items/board/day from any
cadence; run it with `--windows-per-day N` once a real one exists.

| cadence | windows/day | mixture @ m<0.20 | VRIPPLE s1.0 |
|---|---|---|---|
| 1 / minute | 1,440 | **9.6** | 66.9 |
| 1 / 10 s | 8,640 | 57.6 | 401.3 |
| 1 / second | 86,400 | 576.3 | 4,013.3 |
| `interval_s=0.05` (code default) | 1,728,000 | 11,525.8 | 80,265.6 |

The last row is **a code default, not a deployment rate**:
`MonitoringPipeline.start(device_id, interval_s=0.05)`. It is listed because it
is the only cadence figure that exists in the repo today, and because at that
cadence the queue is emphatically not adjudicable by a human. **The band must
not be re-tuned to make a cadence look acceptable** (I5) — if the real cadence
puts volume out of reach, the finding is that adjudication has to be sampled or
batched, and that call is the user's.

What the repo does **not** contain: any time-stamped capture cadence. The six
real captures record ~2048 per-encryption RO samples each and
`v5rs_bridge.py` slices them at `WIN_LEN=128 / WIN_STRIDE=64` → 91 windows.
That is a **count**, not a rate; nothing records how long the captures took, and
a window is a workload unit whose wall-clock duration depends on how fast the
device encrypts.

---

## 6. Two things that drifted from the plan, and one measurement that corrected me

1. **Metadata schema is not uniform (T0).** The plan implies resolving the
   metadata path is enough. It is not: v1 has top-level `test_accuracy`, v6
   nests `metrics.single_trace_accuracy`, and **v2/v4/v5 publish no accuracy at
   all**. Those now report `null` with a `model_accuracy_source` of `null` —
   never a borrowed number, never a fabricated `0.0`.

2. **`describe()` could not stay byte-identical AND surface the flag.** T1's
   gate asks for both. Precedent decided it: C2.1 added `window_alert_*` keys
   for exactly this reason — a deployment flag an operator cannot see is one
   that can be half-applied. `describe()` gained three **inert** triage keys
   (`null`/`false`/`null` when unset), `verify_workstream_d`'s
   `DESCRIBE_BASELINE` was extended with them, and `ZT_TRIAGE_BAND` was added to
   `D_FLAGS` so the baseline check keeps testing the unset state. **No
   pre-existing key changed.** The behavioural invariant — unset ⇒ today's
   behaviour — is pinned by `tests/unit/test_triage_band.py`.

3. **Sliding vs tumbling windows: I predicted the wrong sign.** I wrote that the
   deployed sliding deque could not be lower than Step 0's tumbling blocks
   ("a burst of 3 keeps the deque hot"). Measured, it is slightly **lower** —
   0.0047 vs 0.0067 on the mixture, 0.4629 vs 0.4804 on markov. The burst
   argument only holds when quarantine events **cluster**; these cohorts are
   i.i.d. draws and the deque cannot fire in its first 9 inferences. On
   temporally clustered real traffic the ordering can invert. Both columns are
   reported in the evidence JSON and neither was adjusted to match the other.

---

## 7. Still open / honest limits

- **Volume unpinned** (§5) — the one input §4.3 requires before the band is an
  operating point rather than a candidate.
- **All band rates are SYNTHETIC.** No quarantine rate has been measured on real
  silicon; the six real captures are benign-dominated and were never scored
  through the band.
- **Nothing serves traffic.** The queue has never been populated by a live
  device — every row in every test is seeded.
- **`ZT_TRIAGE_UI` widens the public surface when set**, to serve a data-free
  shell (a browser cannot set an `Authorization` header on a navigation). Unset,
  `PUBLIC_PREFIXES` is byte-identical and the route does not exist.
- **The websocket feed counts allowed traffic optimistically** — it increments
  from live events only while the page is open, so `allowed` is a session
  counter, not a persisted total. The queue counts are authoritative.
- **AM-CPA and markov are untouched** (§4).

---

## 8. Rollback

| change | rollback |
|---|---|
| `ZT_TRIAGE_BAND` | unset it — decision reverts to `block iff is_attack`, nothing quarantined |
| `ZT_TRIAGE_UI` | unset it — route gone, public surface unchanged |
| `quarantine_queue` table | `0002_quarantine_queue.py` `downgrade()` drops it; unused while the band is unset |
| triage endpoints | additive and authenticated; no existing route changed |
| T0 `system_health` | not flagged — it is a bug fix; reverting restores a wrong number |

---

## 9. DEPLOYMENT — 2026-08-01, on user instruction

### What was promoted

| step | action | rollback |
|---|---|---|
| flag | `setx ZT_TRIAGE_UI 1` — **user scope, never `.env`**, matching the `ZT_MODEL_VERSION` precedent | `setx ZT_TRIAGE_UI ""` — the route ceases to exist and `PUBLIC_PREFIXES` reverts byte-identically |
| schema | `python -m gateway.db.migrate` applied `quarantine_queue` to `gateway/db/ztiot_dev.sqlite` | `0002_quarantine_queue.py` `downgrade()` |

The dev SQLite was backed up before migrating. All DDL is `IF NOT EXISTS`; the five
pre-existing tables were empty and are unchanged. **`gateway/db/*.sqlite` is gitignored**
(`.gitignore:86`), so the migration is a per-host action, not something a checkout carries —
on any other machine `python -m gateway.db.migrate` must be run before the queue works, and
the deploy is therefore **two** steps, not one. **`ZT_TRIAGE_BAND` was deliberately NOT
promoted** — see the bottom of this section.

### Live verification — 24/24 PASS

Driven over a **real TCP socket** against a running uvicorn, not a `TestClient`.

| what | result |
|---|---|
| `GET /ui/triage` with **no** token | **200**, `text/html`, 12,383 bytes, no embedded device ids or feature vectors |
| AM-CPA exclusion banner present in the shell | yes |
| `401` without a token on `/dashboard/system_health`, `/triage`, `/triage/queue`, `/dashboard/metrics`, `/metrics` | all **401** |
| device auth over HTTP | **200**, RS256 bearer issued |
| `/system_health` model tracking (T0) | `model_version=v6`, `model_accuracy=**0.9969**` from `metrics.single_trace_accuracy`, `model_metadata_file=model_metadata_v6.json`, `backend=tflite`, `feature_dim=88`, `n_classes=9`, `open_set=true` — **not** v1's hardcoded `0.9981` |
| armed guardrails surfaced | `window_alert_active=true` (`10:3`), `raw_frontend_active=false` |
| `/dashboard/metrics` | **200** — absorbs D5, no second copy |
| deployed queue depth | **0 rows** — correct; nothing has served live traffic |

**One environment constraint discovered while verifying.** The gateway's `IdentityManager` is
an in-process `lru_cache` singleton whose root CA is generated in memory on first use, and
`POST /devices/enroll` is itself token-protected — so there is no bootstrap path for a
*separate* client process to obtain a valid token. A cross-process check can only ever
exercise the public surface. The authenticated half is therefore driven from the same process
with uvicorn on a background thread: still a real socket, real middleware chain and real
routing table, one shared CA. Script: scratchpad `verify_deploy.py`.

### End-to-end loop, demonstrated on a THROWAWAY DB

Run with `ZT_QUEUE_DB` pointed at the scratchpad and the band armed **for that process only**,
so the deployed queue stays genuinely empty. Cohort: Step 0's `benign_mixture`. **SYNTHETIC.**

- **65 / 1500 quarantined = 0.0433** — exactly the rate published in §1.1 of the plan.
- rows carry `model_version=v6`, `triage_band=0.0:0.20`, per-row confidence + margin.
- the list view omits `features`; the **detail** view returns **88 floats** (§4.4's point).
- `POST …/adjudicate` recorded `benign` and the queue moved 65 pending → 64 pending / 1 adjudicated.
- an invalid verdict (`definitely_bad`) was **rejected 422**, not stored.
- a representative row: `pred=class_8 conf=0.3775 margin=0.0446` — a sub-threshold attack
  prediction on benign-family traffic, which is precisely the mass the binary rule at
  `inference_engine.py:177` silently discards today.

### Why `ZT_TRIAGE_BAND` was NOT armed

Serving the UI is inert: it renders. Arming the band **changes inference behaviour** and
starts writing rows, and its admissibility gate — §4.3's "how many items per board per day?"
— is still unanswered, because windows-per-board-per-day is unknown (§5). Promoting the
mechanism whose one open gate is unmet, in the same breath as the UI, would be exactly the
"re-tune until the cadence looks acceptable" failure I5 forbids. It is one `setx` away when
the Cadence simulation and the A7-50T run produce a real number.

**Consequence, stated plainly: the live dashboard currently shows an empty queue.** That is
the honest state of a system serving no traffic, not a defect.

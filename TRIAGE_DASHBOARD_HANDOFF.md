# TRIAGE + OVERSIGHT DASHBOARD — handoff (FUTURE_WORK §4)

> **Status: T0–T6 COMPLETE 2026-08-01. NOTHING PROMOTED.**
> Plan of record: `TRIAGE_DASHBOARD_PLAN.md`. Step-0 evidence:
> `vlsi/reports/triage_queue_rate_probe.json`. T2 evidence:
> `vlsi/reports/triage_band_verify.json`.
> Per the batched-deployment policy this closes at "done, not promoted", which
> is the intended terminal state.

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

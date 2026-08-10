# P3 PLAN — the web dashboard + the alert system

**Pre-registered 2026-08-10, BEFORE any code.** Binding order: `FUTURE_WORK.md` §"THE ORDER OF
THE REMAINING WORK". P1 (`EASY_SWEEP_RESULT.md`), P2 (`P2_FP_ACCURACY_RESULT.md`) and P2b
(`P2B_WARMUP_EXCLUSION_RESULT.md`) are ticked. **This session does P3 and nothing else** — no
P4, no P5, no ESP32, no v7, no base retrain, no ep2 revival.

**THE GATE, in the tracker's own words:** *an alert that provably reaches a human, end to end.*
Not "a channel exists". Not "the code would dispatch". A page that arrives, demonstrated, with
the hops counted.

---

## 0. WHAT IS ALREADY ESTABLISHED — inputs, not to be re-derived

| # | fact | source |
|---|---|---|
| 1 | The live chain was **5 detections → 5 alert objects → 3 past dedup → 0 delivered to a human** | `LIVE_TRAFFIC_RESULT.md` P3 |
| 2 | The four dashboard payloads are **CLOSED** — 4×200 in three configurations with a 4×401 no-token control | `LIVE_GAPS_CLOSURE_RESULT.md` §1 |
| 3 | Dedup keys on `(device_id, attack_type)` over **60 s**; the two suppressed live alerts being the two lowest confidences is a **coincidence — there is no confidence gate on dispatch** | `alerter.py:155-165`, called `monitoring_pipeline.py:293` |
| 4 | **Two alarm paths.** The per-window alerter fired on all five FPs; the 10:3 consensus never tripped. `window_alerts_10_3 = 0` is not "quiet" | `LIVE_TRAFFIC_RESULT.md` |
| 5 | Auth is **carry AND refresh** (`TOKEN_TTL_SECONDS = 900`) | `auth_engine.py:32` |
| 6 | `ZT_TRIAGE_UI=1` is **promoted and live** — the one authorised batching exception. `ZT_TRIAGE_BAND` unset ⇒ the live queue is legitimately empty; the band is **inert on real silicon** (0/183 offline, 0/123 live), a closed finding | `s48_band_inert_on_real`, §4.8 |

---

## 1. THE DIAGNOSIS — read in full before any code was written

The brief says: *read why the two never meet before you write anything.* Done. It is **three
independent breaks, not one**, and **no channel in this codebase can reach a human today**.

**Break A — the alerter is never given the feed.**
`gateway/api/dependencies.py:63-65` constructs `SecurityAlerter()` with **no arguments**, so
`self._ws is None`. `gateway/startup.py:371` hands that same singleton to the pipeline. The
feed exists and is memoised two functions away (`get_realtime_feed()`,
`dependencies.py:164-167`) and **nothing ever passes one to the other.** So
`alerter.py:146` (`elif channel == "websocket" and self._ws is not None`) falls through to
`alerter.py:152`, the dev fallback `logger.info(f"[{channel}] ALERT {payload}")`. That is what
the `[websocket] ALERT` lines in the live log are: **log lines**.

**Break B — even wired, the call would not deliver.**
`RealtimeFeed.broadcast` (`gateway/websocket/realtime.py:25`) is **`async def`**. `_dispatch`
calls `self._ws.broadcast(payload)` **synchronously**, from `process_trace`, which is a **sync**
method called from `score_capture`'s plain loop. The call would build a coroutine, never await
it, and return — no send, no exception, a `RuntimeWarning` at most. **Wiring Break A alone
would have produced a second silent no-op**, which is exactly the failure this project keeps
repeating.

**Break C — the `webhook` channel is a stub.**
`alerter.py:148-149` does `logger.info(f"[webhook->{self._webhook_url}] {payload}")`. It
**never performs an HTTP request.** `webhook` is in `VALID_CHANNELS`, parses cleanly, appends
itself to `channels_sent`, and returns `True` from `send_alert` — a channel that reports
success while sending nothing.

**Break D (bookkeeping) — `channels_sent` records intent, not delivery.**
`send_alert` appends the channel name after `_dispatch` returns without raising — including
when `_dispatch` took the dev-fallback log branch. And `monitoring_pipeline.py:295`
**discards `send_alert`'s return value entirely.** That is precisely where "dispatched" and
"received" got lost in the live run, and why it could only report the first three hops.

### What `ZT_ALERT_CHANNELS` and `ZT_ALERT_POLICY` already do (read before adding a third knob)

- **`ZT_ALERT_CHANNELS`** (`alerter.py:27`, `startup.py:400`) selects the **sink list**. It does
  not create a sink. Unset → `None` → the pipeline's own `["websocket"]` default
  (`monitoring_pipeline.py:54`). Given Break A this is a **measured no-op**, corroborated twice.
- **`ZT_ALERT_POLICY`** (`alert_policy.py`) selects **whether a detection is paged at all**
  (`any` vs `consensus`). It is a gate in front of dispatch, not a transport.

**Neither is a home for a delivery channel** — one names sinks, the other gates paging.
The missing thing is a *destination*, so the new flag carries a **URL**, following the
`ZT_PKI_CRL` precedent (P1: "a path, not a boolean").

### CORRECTION carried into P4 — `ZT_ALERT_CHANNELS` is NOT a suite-breaker

`FUTURE_WORK.md` 2.10 lists `alerts_websocket` as one of the 8-of-10 flags that break the
suite. Read from the evidence file (`vlsi/reports/promotion_suite_under_flag.json`), its single
failure is
`tests/unit/test_ai_response.py::test_handle_attack_dispatch[AttackType.COMBINED-isolate_device]`
— **the known wall-clock flake** (`FUTURE_WORK.md` 2.9, `suite_third_wallclock_test`), and the
same file's *targeted* run under that flag is **283 passed / 0 failed**. So the honest count is
**7 of 10**, with `alerts_websocket` clean. Recorded here, corrected in `FUTURE_WORK.md` at
close. **No bar was moved to obtain this** — it is a re-read of a committed artefact.

---

## 2. THE DESIGN

### 2.1 The channel: webhook, and why it and not the websocket

**Judged by what an UNATTENDED deployment could tolerate.** A websocket delivers only into an
**open browser tab**. That is the "it only works because someone is watching a console" case
the brief demands be named — it is a *console*, not a pager. A webhook POST leaves the process
and reaches an endpoint that persists it (chat relay, e-mail gateway, on-call router) whether or
not anyone is looking. **The webhook is the primary and the one the gate is claimed on.**

### 2.2 The flag: `ZT_ALERT_WEBHOOK_URL` — a URL, DEFAULT OFF

```
ZT_ALERT_WEBHOOK_URL=http://127.0.0.1:PORT/alert   # armed
ZT_ALERT_WEBHOOK_URL=                              # <-- UNSET IS THE DEFAULT AND THE ROLLBACK
```

- Resolution contract copied from the four flags already in `monitoring_pipeline.py`:
  `webhook_url=None` → resolve from the env; an explicit `""`/`False` → opt out even when the
  env is set; a string → used as given.
- **Validated at construction, not at first dispatch** — scheme must be `http`/`https` and a
  host must be present, else a named `AlertWebhookError`. Same rationale D5 already wrote for
  `UnknownAlertChannelError`: a typo'd destination must not be discovered at the moment a real
  attack needs reporting, with every earlier alert already lost.
- **Unset ⇒ `_webhook_url is None` ⇒ the existing dev-fallback log line, byte-identical.**

**TRAP (named because it would silently defeat the whole flag):** arming the URL is **not
sufficient**. `webhook` must also be in the channel list, and the pipeline default is
`["websocket"]`. The ON configuration is therefore **two** variables:
`ZT_ALERT_WEBHOOK_URL=<url>` **and** `ZT_ALERT_CHANNELS=webhook`. This is pinned by a test, and
an armed-URL-with-no-webhook-channel emits an **armed-but-unroutable WARNING** at startup —
P2b's `warmup_captures_seen == 0` mitigation, applied to this flag.

### 2.3 The POST

stdlib `urllib.request` only (no new dependency), JSON body = `alert.to_dict()`, **3.0 s
timeout**, `2xx` = receipt. Wrapped so a delivery failure costs **the alert, never the serving
loop** — the `alert_callback` / `_persist_quarantine` contract already in force.

**Stated, not discovered in production:** dispatch is **synchronous and blocks the serving loop
for up to the timeout on a detection**. At 0.48 % window FP and a 60 s dedup this is bounded and
small, but it is a real cost and it is written down here rather than found later.

### 2.4 Break B: made VISIBLE, not silently fixed

Fixing the sync/async bridge properly (`run_coroutine_threadsafe` against a loop that does not
exist in offline replay) is its own change with its own failure mode. **The gate needs ONE
provable channel, not two.** So the websocket leg gets the honest minimum: if
`self._ws.broadcast(...)` returns a **coroutine**, `_dispatch` closes it and raises a named
`AlertChannelAsyncError` — turning a silent, un-awaited no-op into a **counted delivery
failure** an operator can see. `_ws` is `None` by default, so this branch is unreachable on the
default path. **The websocket remains a NAMED GAP, reported as unproven** — a named gap is a
result, an implied one is the defect.

### 2.5 The hop counters — the actual deliverable of §1 of the brief

Five hops, counted in code, reported as numbers in `P3_RESULT.md`:

| hop | counter | where |
|---|---|---|
| detections | `attacks` | exists |
| alert objects | new `alerts_created` | `process_trace` |
| past dedup | `alerts` | exists |
| **dispatched** | new `alerts_dispatched` | from `send_alert`'s **now-consumed** return |
| **received** | new `alerts_delivered` (+ `alerts_delivery_failed`) | 2xx receipt only |

`Alert` gains `delivered: list` + `receipts: dict`, distinct from `channels_sent` (which keeps
its meaning: *attempted*). **`to_dict()` emits `delivered` only when non-empty**, so the
default-path payload is byte-identical — the same precedent P2b set for the `adjudicated` tag.

### 2.6 The demonstration — `models/robustness/alert_chain_run.py`

Three parts, one process, one report:

1. **The receiver** (`tools/alert_receiver.py`): a stdlib `http.server` on `127.0.0.1`, standing
   in for the human's endpoint, appending every POST to JSONL. **The receipt proof is
   transport-level** and will be stated as such — a real Slack/e-mail relay is a P4 config
   choice, not something a pure-work session can honestly claim.
2. **REAL replay.** The 94 committed benign captures in `vlsi/reports/p2_fp_runs/` through the
   live pipeline with the webhook armed. These produce the **14 REAL benign FP windows** → real
   alert traffic through detection → dedup → POST → receipt. **`ZT_WARMUP_EXCLUDE` stays unset**
   (nothing is promoted), so the w0 DPA misfires C1 removes are **still in today's alert
   volume** — that is the fix being unpromoted, not the fix failing (P5's rule, applied early).
3. **The POSITIVE CONTROL.** A **SYNTHETIC** injected attack window driven through the *same*
   `process_trace` path with a forced attack verdict, on a distinct `device_id` so it cannot be
   dedup-masked. **§4.8 was inert and looked like a pass**; if any count above comes back 0, the
   control is what makes that 0 interpretable.

**Every number labelled SYNTHETIC / HYBRID / REAL. Never averaged across provenance.**

### 2.7 The dashboard half — scoped, deliberately

The dashboard payloads are **CLOSED** (§0.2), `/ui/triage` is **live and promoted**, and
`GET /api/v1/monitoring/alerts` already serves active alerts. **No UI is rebuilt.** The only
dashboard work in scope: show that the alerts raised during the replay are visible on that
existing route. Anything more is P4/§4 work this session is not authorised to do.

---

## 3. GATES — all must pass to tick P3

| G | gate |
|---|---|
| G1 | `P3_PLAN.md` committed **before any code** |
| G2 | `P3_RESULT.md` with the **five hops counted**, numbers not prose |
| G3 | A **REAL** replay showing ≥1 alert **delivered** (2xx receipt at the receiver) |
| G4 | The **positive control** fires end to end and is shown, labelled SYNTHETIC |
| G5 | Flag **default OFF**; a test pins that OFF is **byte-identical** |
| G6 | Tests for the flag **ON and OFF** |
| G7 | Full suite **ALONE**, flag OFF: **≥ 862/0** (P2b's baseline; the brief's 863 is the same bar ±1 and will be reported as measured, never rounded up) |
| G8 | Full suite **ALONE, flag ON**: **0 failed**. My flag must not become the ninth breaker |
| G9 | `python vlsi/sca/ep2_guard.py` → five md5s **unchanged** |
| G10 | Deployed v5 artefacts → **0 of 6 drifted** |
| G11 | **NOTHING PROMOTED.** No `setx`. `ZT_TRIAGE_UI` untouched |
| G12 | The **unattended reading** stated explicitly, including that the websocket only works with a human at a console, and that `ZT_WARMUP_EXCLUDE` is unpromoted so today's volume includes the w0 DPA misfires |
| G13 | The tick + closure summary added to the P3 row of **`FUTURE_WORK.md`** and **`current_state.md`** |

---

## 4. TRAPS

1. **THE SIGNATURE DEFECT: a guardrail armed with no producer.** §4.8 lost a run to
   `enqueue()` having no caller; P2b needed three mitigations. A channel that is configured,
   unit-tested in isolation, and never fed by the live decision path would be **the same defect
   in a third costume**, and it would pass any test written against the channel alone.
   *Mitigation:* the proof obligation is **end-to-end from `MonitoringPipeline.process_trace`**,
   the replay uses the **production feeder**, and an armed-but-unroutable configuration
   **warns** rather than being left to be inferred.
2. **A zero without a positive control means nothing** (§4.8 again). Mitigated by §2.6.3.
3. **Do NOT relax the 60 s dedup to make the demo fire.** Dedup will suppress most of the 12
   same-key w0 DPAs. **Report the suppressed count; do not touch the window.** No bar, band or
   threshold is re-tuned in this session — if a result needs a bar moved, *that is the finding*.
4. **`ZT_ALERT_CHANNELS` alone does nothing** — see the §2.2 trap. Two variables, or silence.
5. **Wall-clock suite tests.** Five carry the marker; `test_handle_attack_dispatch[COMBINED]`
   flakes under concurrent load. **Run the suite ALONE**, re-run before believing a single red,
   and **never relax the assertion**. Deselecting leaves those bars UNMEASURED, not passing.
6. **Windows/UTF-8:** `Get-Content`/`Set-Content` mojibake this repo's Markdown (em-dashes, §,
   →). `FUTURE_WORK.md`, `current_state.md` and result docs are edited with the **Edit tool
   only**.
7. **Never blame C1 for what C1 was not switched on for** (the P5 rule, `eb03b6c`).
8. **The 94 captures are BENIGN ONLY.** Any attack alert demonstrated is **SYNTHETIC** and is
   labelled so, every time it appears.
9. **PURE WORK.** No board time, no BTNU press, no capture campaign.

---

## 5. STUCK PROTOCOL

- **The replay produces 0 delivered.** Run the positive control first — it separates "the chain
  is broken" from "the traffic was quiet". Do not lower a threshold to manufacture traffic.
- **The ON path turns the suite red.** Read each failure per flag; if it is a test *pinning
  default-off behaviour* rather than a product defect, that has to be **read and said**, not
  assumed. If it is a real defect, fix the defect, not the test.
- **The websocket bridge resists.** It is already scoped as a named gap (§2.4). Do not spend
  the session on it; the gate needs one provable channel.
- **Anything genuinely hard, or any critical design call: ask the advisor** before committing.

**Terminal state: done, NOT promoted.** Deployment is batched at P4. Then stop — P4 is its own
session.

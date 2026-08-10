# P3 RESULT — the web dashboard + the alert system

**CLOSED 2026-08-10.** Plan of record: `P3_PLAN.md` (`4e8eec9`, committed before any code).
Code: `a60f319`. Evidence: `models/robustness/reports/alert_chain_run.json`,
`alert_chain_run_c1.json`, `alert_receipts.jsonl`.

**THE GATE — "an alert that provably reaches a human, end to end" — IS MET.** An alert raised
by the live decision path on REAL silicon traffic left the process over HTTP, was **receipted
2xx by a separate endpoint**, was written to that endpoint's file, and is simultaneously
visible on the authenticated operator route. The proof is **transport-level** and is claimed as
nothing more (§7).

---

## 1. THE CHAIN, COUNTED AT EVERY HOP

The live run could report three hops and stopped, because nothing counted the last two. All
five are now counted **in code**, at both ends of the wire.

### REAL — 94 benign captures, 2914 windows (`alert_chain_run.json`)

| hop | count |
|---|---|
| detections | **14** |
| alert objects created | **14** |
| past the 60 s dedup | **2** *(12 suppressed)* |
| dispatched | **2** |
| **received by the endpoint** | **2** |
| delivery failures | 0 |
| withheld by dispatch policy | 0 *(`ZT_ALERT_POLICY` unset)* |

**Provenance: REAL silicon, Nexys A7-50T, JTAG `210292B578F2A`, one board, BENIGN ONLY.**
The 14 detections reproduce P2's committed 14/2914 exactly. **Every alert delivered here is a
FALSE POSITIVE** — which is precisely what makes it the right traffic for an unattended
question. The two that reached the endpoint:

| | class | level | confidence |
|---|---|---|---|
| 1 | **DPA** | HIGH | 0.986 |
| 2 | **FAULT** | CRITICAL | 0.553 |

### SYNTHETIC — the positive control

| hop | count |
|---|---|
| detections → created → past dedup → dispatched → **received** | **1 → 1 → 1 → 1 → 1** |

Receipt `{"webhook": 200}`, on device `SYNTHETIC_positive_control`. **Labelled SYNTHETIC
everywhere: it is evidence about DELIVERY, never about detection.**

### Gate: PASS, 6 of 6

Including two that exist to stop this run proving itself: **the receiver's own record agrees
with the pipeline's counters** (3 = 2 + 1, counted independently at both ends — a counter that
only agrees with itself is the defect this run exists to rule out), and **every dispatched
alert produced a receipt**, so there is no silent non-delivery hiding inside a success.

---

## 2. WHY IT DELIVERED NOTHING BEFORE — THREE BREAKS, NOT ONE

The committed diagnosis named one. Reading the code found **three**, and **no channel in this
codebase could reach a human**. Every one of them fails silently, which is why no test caught
any of them.

| | break | evidence |
|---|---|---|
| **A** | `get_alerter()` builds `SecurityAlerter()` with **no arguments**, so `_ws is None` and dispatch falls through to the dev-fallback log line. The feed is memoised two functions away and **nothing ever connects them** | `dependencies.py:63-65` vs `:164-167` |
| **B** | `RealtimeFeed.broadcast` is **`async def`**; `_dispatch` calls it **synchronously** from a sync `process_trace`. Wiring A alone would have produced an **un-awaited coroutine — a SECOND silent no-op** | `realtime.py:25` vs `alerter.py:146` |
| **C** | the `webhook` branch **only logged**. It never performed an HTTP request, while still appending to `channels_sent` and returning `True` | `alerter.py:148-149` (pre-P3) |
| **D** | `send_alert`'s return value was **discarded** by the pipeline — which is exactly where "dispatched" and "received" were lost | `monitoring_pipeline.py:295` (pre-P3) |

**Break B is the one worth carrying.** Had P3 done the obvious thing — pass the feed into the
alerter — the chain would still have delivered nothing, and the fix would have *looked* right.

---

## 3. WHAT WAS BUILT

**`ZT_ALERT_WEBHOOK_URL` — a URL, not a boolean** (the `ZT_PKI_CRL` precedent). **DEFAULT OFF;
unset is the rollback.** `core/ai_defense/alert_webhook.py`.

- Webhook over websocket **because of §6**: a websocket delivers only into an open browser tab.
- **Validated at construction, not at first dispatch** (`AlertWebhookError`) — D5's own rule:
  a typo found when the first real attack needs reporting has already lost every earlier alert.
- **Only a 2xx is a receipt.** A 4xx/5xx, a refusal, a timeout → `AlertDeliveryError` → counted
  as `alerts_delivery_failed`. Dispatch is stdlib-only, 3 s timeout, and **never fatal to the
  serving loop** (the `alert_callback` contract).
- **Stated rather than discovered later:** dispatch is synchronous and blocks the serving loop
  for up to the timeout on a detection.
- `Alert` gains `delivered` / `receipts`, distinct from `channels_sent` — which recorded
  *intent* and was being read as delivery. **`to_dict()` emits `delivered` only when non-empty**,
  so the default-path payload is byte-identical (P2b's `adjudicated` precedent).
- `describe()` now reports the destination, so an operator can **see** whether alerts have
  anywhere to go. Without it a page and a dropped page produce the same log line.

**Break B made VISIBLE, not silently fixed.** An async broadcast from a sync path now raises
`AlertChannelAsyncError` and is **counted as a delivery failure** instead of vanishing. **The
websocket leg remains a NAMED GAP — see §7.**

**The trap that governs this session, mitigated three ways.** Arming the URL is **not
sufficient**: `webhook` must also be in the channel list, and the pipeline default is
`["websocket"]`. So (a) an armed URL that no channel routes to **WARNS at construction**, (b) a
test pins that the default channel list does **not** route the webhook, and (c) the harness
resolves its channel list through the **production** resolver (`gateway.startup`) and asserts
the live alerter — not a harness-local object — carries the URL.

---

## 4. THE FINDING P4 SHOULD READ FIRST: DEDUP, NOT C1, IS WHAT AN OPERATOR FEELS

Two arms, each in its own process (dedup state is per-process):

| | detections | pages a human receives |
|---|---|---|
| as deployed (`ZT_WARMUP_EXCLUDE` unset) | 14 | **2** |
| C1 armed (`ZT_WARMUP_EXCLUDE=2`, process-scoped) | 2 | **1** |

C1 reproduces P2b exactly on the runtime counters — **188 windows blinded, 94 boundaries
signalled, 12 withheld detections** — so the arm is real, not inert.

**Read it in pages, not windows.** The 60 s dedup collapses 14 detections to 2 pages *before*
C1 does anything; C1 then takes 2 → 1. At this volume **dedup does more page-suppression than
the warm-up exclusion does**, and C1's headline window-level win (0.480 % → 0.073 %) is largely
already absorbed by a mechanism that has been deployed all along. That does not make C1 wrong —
it means the P4 decision should be taken on **pages**, where its purchase is 2 → 1, against a
cost of 45.9 ms of blind time per capture and the k ≥ 3 hole.

**COINCIDENCE, flagged so it is not read as a correspondence:** dedup suppressed **12** alerts
and C1's `b` is also **12**. They are unrelated. Dedup collapses 12 DPA to 1 and 2 FAULT to 1
by *key*; C1 removes the 12 w0 DPA by *position*. The equality is arithmetic accident.

**The page that survives is a warm-up misfire.** All 12 DPA false positives sit at `w = 0`
(P2), so the delivered DPA (conf 0.986) is exactly one of the windows C1 removes; the surviving
FAULT (conf 0.553) is one of the two mid-capture survivors no warm-up rule reaches. Under C1
the human gets the FAULT and not the DPA — which is the composition P2 predicted, now observed
at the *page* level.

### The one number in this document that is a BOUND, not a measurement

**The replay compresses time, and dedup is time-keyed.** 2914 windows are served in **16.7 s**
against a **60 s** dedup window, while the same 94 presses take tens of minutes on the board
(the live run: 25 captures over 25.6 min). So essentially every detection lands in one dedup
window here. **The page counts are a LOWER BOUND:**

- as deployed, pages ∈ **[2, 14]** — 2 if all 14 fall in one window, 14 if all are > 60 s apart;
- under C1, pages ∈ **[1, 2]**.

The live run's own gaps (27.4 s and 35.3 s inside, 546 s outside) show real traffic sits
**between** the bounds. **The dedup window was NOT relaxed to make anything fire** — the
suppressed count is reported as a result, per `P3_PLAN.md` §4.3.

---

## 5. THE DASHBOARD HALF — SCOPED, NOT REBUILT

The four dashboard payloads are **CLOSED** (`LIVE_GAPS_CLOSURE_RESULT.md` §1) and were not
re-retrieved; `/ui/triage` is promoted and live and was **not disturbed**; `ZT_TRIAGE_BAND`
stays unset, so the live queue is legitimately empty and §4.8's inertness finding stands
untouched. **No UI was written.** What P3 adds is the missing link between the two halves,
pinned by an integration test: an alert raised by `MonitoringPipeline` on the gateway's
**shared** alerter is (a) delivered over the wire **and** (b) visible on
`GET /api/v1/monitoring/alerts` to an authenticated operator — with a **401 control** proving
that surface is not open, and an **OFF control** proving the identical trace reaches nobody
with no destination armed.

---

## 6. THE UNATTENDED READING — stated in those words

- **There is no human to absorb a false alarm.** Every REAL alert delivered in this run is a
  **false positive**. As deployed, a benign 94-press session pages a human **at least twice**,
  and up to 14 times if the presses are spread beyond the dedup window. That is the cost of the
  alert system now that it actually delivers — before P3 it cost a log line, which is not a
  smaller cost, it is an unmeasured one.
- **The websocket channel only works because someone is watching a console.** It delivers into
  an open browser tab and nowhere else; with no tab open there is no page, no queue and no
  retry. It is an oversight surface, not a pager. **The webhook is the channel the gate is
  claimed on**, and it is the only one of the four that survives an empty office.
- **`ZT_WARMUP_EXCLUDE` is UNPROMOTED**, so today's alert volume **still contains** the w0 DPA
  misfires C1 removes — one of the two REAL pages delivered is exactly such a misfire. **That
  is the fix being unpromoted, not the fix failing** (the P5 rule, applied early; the flag's
  state is recorded in the run JSON whether set or unset).
- **There is no human to notice a blind spot either.** Delivery failure is now *counted*
  (`alerts_delivery_failed`) rather than silent — but nothing yet **retries**, **queues** or
  **escalates** an undelivered page. An endpoint that is down loses the alert, visibly. That is
  a real limit of what P3 built and it is named here rather than left to be discovered.

---

## 7. WHAT IS **NOT** PROVEN — named gaps, because an implied gap is the defect

1. **The last metre to a person is transport-level.** What is proven is that a *separate
   endpoint* accepted the POST, answered 2xx and persisted it. Whether that endpoint is a chat
   relay, an e-mail gateway or an on-call router is a **P4 configuration choice**; no such
   integration was configured or claimed here.
2. **The websocket leg is UNPROVEN and remains broken by design decision.** Breaks A and B are
   diagnosed and B is now loud, but the feed is still not wired to the alerter and the
   sync/async bridge is not built. **The gate needs one provable channel, not two** — and
   fixing the bridge properly (a running loop that does not exist in offline replay) is its own
   change. Carried to `FUTURE_WORK.md`.
3. **No retry, queue or escalation on delivery failure** (§6).
4. **This is a REPLAY, not a live board session.** Pure-work session: no board time, no BTNU
   press, no new capture. The 94 captures are committed REAL data; the timing is not real (§4).

---

## 8. A COMMITTED CLAIM CORRECTED — `ZT_ALERT_CHANNELS` is NOT a suite-breaker

`FUTURE_WORK.md` §2.10 counts `alerts_websocket` among the "8 of 10 unset flags [that] break
the suite when turned on". Read back from that item's own evidence file
(`vlsi/reports/promotion_suite_under_flag.json`), its single failure is
`test_handle_attack_dispatch[AttackType.COMBINED-isolate_device]` — **the known wall-clock
flake** (§2.9) — and the *targeted* run under the same flag is **283 passed / 0 failed**.
**The honest count is 7 of 10.** No bar was moved to obtain this; it is a re-read of a
committed artefact. Corrected in `FUTURE_WORK.md`.

---

## 9. GATES

| G | gate | result |
|---|---|---|
| G1 | `P3_PLAN.md` committed before any code | **PASS** — `4e8eec9` |
| G2 | five hops counted, as numbers | **PASS** — §1 |
| G3 | REAL replay delivers ≥ 1 alert end to end | **PASS** — 2 delivered, 2xx receipted |
| G4 | positive control fires end to end | **PASS** — SYNTHETIC, 1/1/1/1/1 |
| G5 | flag default OFF; OFF byte-identical | **PASS** — pinned, incl. "no HTTP request is attempted" and the unchanged payload key set |
| G6 | tests ON and OFF | **PASS** — **34 added** (31 unit + 3 integration) |
| G7 | full suite ALONE, flag OFF | **PASS — 897 passed / 0 failed** (241 s) = the **863** P2b baseline + 34 added |
| G8 | full suite ALONE, flag ON | **PASS — 897 passed / 0 failed** (175 s), armed at a live receiver with `ZT_ALERT_CHANNELS=webhook`. **Not the ninth breaker.** *Disclosed: the receiver process was alive on port 8971 during this run — the one deviation from strictly ALONE. Negligible load, and all five wall-clock bars were green; it received 2 alerts from the suite's own dispatch tests* |
| G9 | five md5s unchanged | **PASS** — ALL FIVE UNCHANGED |
| G10 | deployed v5 artefacts | **PASS — 0 of 6 drifted** |
| G11 | nothing promoted | **PASS** — no `setx`; the flag is armed **in-process only**; `ZT_TRIAGE_UI` untouched |
| G12 | unattended reading stated | **PASS** — §6 |
| G13 | tick + summary in `FUTURE_WORK.md` and `current_state.md` | **PASS** |

**NOTHING IS PROMOTED. No bar, band or threshold was tuned. The 60 s dedup window was not
touched.** Terminal state: **done, not promoted** — the batch is P4's, in its own session.

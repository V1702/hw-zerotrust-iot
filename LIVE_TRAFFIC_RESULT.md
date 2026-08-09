# LIVE TRAFFIC RESULT — the board served through the deployed gateway

**Date:** 2026-08-09 · **Board:** Nexys A7-50T `xc7a50t-1csg324`, JTAG serial `210292B578F2A`
**Standing goal:** run the real board against the live gateway, on live traffic, in real time.
**Status:** ACHIEVED, with two honest qualifications — the traffic was **bursty, not continuous**
(the hardware cannot stream; see §2), and the **capture harness degraded** over the session while
the decision path did not (§6).

This is a DEMONSTRATION and MEASUREMENT result. No model was trained or fine-tuned, no RTL was
re-synthesised, no deployed artefact was touched, no bar/gate/metric definition was changed, and
no `setx` was issued. New captures live in `vlsi/reports/live_traffic_runs/` and are **ADDITIONAL**
— `CANONICAL_SIX` is untouched and no committed number is recomputed here.

Batches were executed by the operator at the board, from commands prepared in-session; every good
capture required a **human BTNU press** (`CPU_RESETN` was never substituted — see §7).

---

## 1. P0 — does the LIVE gateway path apply the RAW front-end? YES, via the registry

Answered by reading the resolution order and then **measuring `describe()` in the live process**,
not by assuming.

`ZT_RAW_FRONTEND` was **UNSET for the entire session and remains unset.** No promotion was
performed. The front-end is nevertheless ACTIVE on the live path because D6's strict resolution
order has a second rung: `ZT_BOARD_SERIAL` → `config/boards.yaml` registry.

Measured in-process by the consumer at start-up, and asserted (the run refuses to serve otherwise):

```
front-end ARMED via registry: gain 0.118844 mu_dev 2859.0
source "registry"      raw_frontend_active True
model models/trained/zerotrust_ai_v6.tflite   feature_version 2
```

So the live path applies the affine front-end `x' = (x − mu_dev)/sd_eff × REF_STD + REF_MEAN`
with `mu_dev = 2859.0`, `gain = 0.118844`. This matters exactly as much as expected: on real
silicon the front-end is the difference between benign FP **1.0** and **0.011**.

**The arming was process-scoped** (`ZT_BOARD_SERIAL` set inside the consumer process only, per the
operator's decision), so nothing about the machine's persistent environment changed. A permanent
arming — whether by `setx ZT_BOARD_SERIAL` or by promoting `ZT_RAW_FRONTEND` — is a **promotion,
is batched, and is the operator's to authorise.** It was not done and is not recommended here
either way; it is recorded as the open decision in `FUTURE_WORK.md`.

Trap re-confirmed: `get_inference_engine` / `get_feature_extractor` are `@lru_cache(maxsize=1)`
singletons (`gateway/api/dependencies.py:179,187`). Setting the env var without `cache_clear()`
silently serves an unarmed front-end.

---

## 2. P1 — the loop, designed honestly

**The board cannot stream.** `v84_fpga_top.sv` runs a campaign FSM that terminates in
`S_DONE: ;` (line 317): one BTNU press = 2048 encryptions ≈ 711.6 ms, then the design is inert
until the next press. No continuous mode exists and re-synthesis is forbidden. "Live" therefore
means a repeated **arm → human press → capture → JTAG readback → score** cycle, and the write-up
says so rather than implying a wire.

Where the time actually goes, measured end to end (n = 25 captures):

| stage | measured | note |
|---|---|---|
| arm → trigger (`arm_to_trig`) | median **9 787 ms** (5 339 – 22 290) | **HUMAN press latency.** Never quotable as rig throughput. |
| trigger → buffer FULL (`trig_to_full`) | mean **690.0 ms** (664 – 715, n = 24) | vs **711.6 ms** derived from cadence — **agrees** |
| arm → FULL (`arm_to_full`) | median **10 465 ms** (5 571 – 22 988) | dominated by the human |
| JTAG readback + CSV write | included above | 1 MHz JTAG, 2048 samples |
| serving 31 windows | **139 ms** mean per capture | whole capture, all windows |
| inference per window | **1.84 ms** mean | committed figure 1.80 ms |

**Prediction confirmed:** inference is nowhere near the bottleneck. It is **1.84 ms** against a
~10 s cycle — about **0.02 %** of wall clock. The cost is the human press and the JTAG readback,
in that order.

`trig_to_full` is a **polled estimate**, not a hardware timestamp (poll loop at
`CORE_REFRESH_RATE_MS = 10`). **run10 is excluded** from the campaign-duration claim with the
reason stated: it reports `trig_to_full = 232 ms` — below the arithmetic floor — because with
`arm_to_trig = 5339 ms` over only 865 polls the loop noticed the trigger transition late, so
`trig_to_full` undercounts and `arm_to_trig` overcounts by the same amount. Its census is clean
(2048 rows, 2048 strobes, 1024/1024) and its windows are included in the FP result; only the
duration figure is affected.

---

## 3. P2 — what was served

**Gateway up as a real service** (`ztiot-gateway` 1.0.0, `/health` → ok, HTTP on 127.0.0.1:8933),
serving through the deployed decision path with the **three promoted flags exactly as deployed** —
`ZT_MODEL_VERSION=v6`, `ZT_WINDOW_ALERT=10:3`, `ZT_TRIAGE_UI=1` — and `ZT_TRIAGE_BAND` /
`ZT_TRIAGE_PERSIST` asserted UNSET. The run refuses to start if any of that is untrue.

| quantity | measured live |
|---|---|
| captures served | **25** (100 arms, 25 human presses) |
| windows served | **775** (31 per capture, exactly) |
| census admissibility | **25 / 25** — 2048 rows, 2048 strobes, split 1024/1024 |
| classes | NO_ATTACK **770**, FAULT **4**, DPA **1** |
| decisions | allow **770**, block **5** |
| benign FP rate | **5 / 775 = 0.645 %** |
| Clopper–Pearson 95 % CI | **[0.210 %, 1.499 %]** |
| window alerts (10:3) | **0** |
| calib-drift windows | **0** |
| quarantines | **0** (band unset — expected) |
| inference / window | mean **1.84 ms** |
| per-window wall clock | mean **4.47 ms** (3.95 – 6.01) |
| e2e capture→verdict, first window | median **615.5 ms** (73.5 – 6233.5) |
| e2e capture→verdict, last window | median **740.6 ms** (209.3 – 6359.7) |
| throughput while serving | 775 windows in **3.47 s** of serving time |

### Which live numbers agree with the offline numbers, and which do not

**AGREE:**

- **Benign FP.** Live 0.645 %, CP95 [0.210 %, 1.499 %]. The committed offline **0.94 %**
  (v6, 213 windows) and §4.8's real-silicon **1.09 %** (2/183) both fall **inside** the interval.
  The live point estimate is lower, but the interval is wide and this is not a claim of improvement.
- **Campaign duration.** 690.0 ms measured vs 711.6 ms derived from
  `QUEUE_VOLUME_RESULT.md §cadence` — the cadence model holds on live silicon.
- **Window geometry.** 2048 strobes → **31 windows** at `WIN_LEN=128 / WIN_STRIDE=64`, on every
  one of 25 captures, matching the bridge's arithmetic exactly.
- **Band inertness (queue depth).** 0 quarantines, consistent with `ZT_TRIAGE_BAND` unset;
  extends §4.8's 0/183 + 0/123 rather than repeating it.

**DO NOT AGREE / new:**

- **Inference latency is slightly above the committed figure.** 1.84 ms mean live vs the
  committed **1.80 ms**, with a visible within-session creep (§6). Small, but it is not the
  committed number and is reported as measured.
- **The five FPs are hard `block`s, not quarantines.** `decide()` short-circuits on `is_attack`
  **before** the triage band, so on live benign silicon 5 of 775 windows were **blocked**. This is
  the deployed behaviour, not a defect, but an operator should know that the band cannot soften an
  `is_attack` verdict.
- **`window alerts (10:3) = 0` does NOT mean the run was quiet.** The 10:3 consensus never
  tripped — correctly, since the 5 FPs are scattered across 5 different captures and no capture
  ever had 3 attack windows in 10. But the **per-window** alerter fired on all five, as 4 CRITICAL
  and 1 HIGH; 3 survived the 60 s dedup (§5.2). Two independent alarm paths exist and only one of
  them is governed by `ZT_WINDOW_ALERT`; reading the 0 alone understates what the system did.
  **Neither path reached a human in this run** — no alert channel was attached (§5.2).
- **Margins are NOT uniformly pinned at ~1.0 on real silicon** — see §4.

---

## 4. New finding — the FP windows are the low-margin windows

§4.8 recorded margins "pinned ~1.0" and the band INERT. Live, `margin_median` is indeed
0.999996–0.999999 on every capture, but `margin_min` is not:

| capture | margin_min | FP |
|---|---|---|
| run17 | **0.099563** | FAULT |
| run34 | 0.411204 | FAULT |
| run15 | 0.816687 | FAULT |
| run38 | 0.895640 | DPA |
| run27 | 0.903112 | FAULT |
| run36 | 0.936870 | — |
| run01 | 0.937585 | — |
| run24 | 0.985821 | — |

**All five false positives occur in captures with depressed `margin_min`, including the two lowest
in the entire run.** That is the first live signal that an armed triage band would *not* be inert
on the windows that actually matter.

Stated with its limits, deliberately:

1. The JSONL retains per-capture `margin_min` only, **not per-window margins**, so this does not
   prove the low margin belongs to the FP window itself. It is a capture-granularity correlation.
2. **Three low-margin captures had no FP at all** (run36, run01, run24), so low margin does not
   imply FP.
3. This is **ADDITIONAL** evidence. It does not recompute or supersede §4.8's committed 0/183 +
   0/123, and no bar or band threshold is changed here.

Pairing margin to window requires an offline re-score of the 25 captures with per-window margins
retained. Recorded as future work; **not** done in this session.

---

## 5. P3 — what an operator actually sees

### 5.1 What the HTTP probe returned — and why it is a partial result

`dashboard_live` in `models/robustness/reports/live_traffic_run.json`, taken at **13:55:31** — the
gateway still up and holding the front-end, roughly 2 minutes after the last capture, so during
**idle**, not mid-serve:

| endpoint | HTTP | body |
|---|---|---|
| `/api/v1/dashboard/system_health` | **401** | `missing or invalid bearer token` |
| `/api/v1/dashboard/triage` | **401** | `missing or invalid bearer token` |
| `/api/v1/dashboard/triage/queue` | **401** | `missing or invalid bearer token` |
| `/api/v1/dashboard/metrics` | **401** | `missing or invalid bearer token` |

**This is a partial result and it is recorded as one.** The intent was to read the four dashboard
payloads live; what was actually obtained is 4/4 rejections. Two things follow, and only the first
is a finding.

**Finding: authentication is enforced on every dashboard endpoint, verified live.** None of
`/api/v1/dashboard/*` is in `PUBLIC_PREFIXES`. Of the four HTTP requests the live gateway logged
in this window, only `GET /health` was served unauthenticated (200, 0.87 ms). That is the intended
posture and it now has live evidence rather than a code reading.

**Not a finding: the payloads themselves were never retrieved, because the probe's own auth was
broken.** The mechanism is now known and it is not the out-of-process ephemeral-CA story recorded
earlier — the probe ran **in-process** and still failed. The gateway logged
`AUTH cert_invalid: device=dev_live_p3_probe success=False` at 13:55:31, while the *same process*
had authenticated `device=nexys_a7_50t_real` successfully at 13:20:15 (`POST /api/v1/auth/device`
→ **200**). So the gateway's auth path works; the P3 helper minted a **fresh** device cert instead
of reusing the token the run already held, and that cert was not signed by the root the gateway
trusts. **Re-probing correctly would require re-running the campaign, which costs human presses
and is not authorised.** The operator payloads are therefore owed, and listed as future work.

### 5.2 What an operator did see — the alert stream

The dashboard payloads were not retrieved, but the run was not silent. The live alerter fired on
**every one of the five** windows the deployed path called an attack:

| time | level | class | conf | dispatched | why |
|---|---|---|---|---|---|
| 13:33:37.517 | CRITICAL | FAULT | 0.89 | yes | first of key `(dev, FAULT)` |
| 13:34:04.886 | CRITICAL | FAULT | 0.55 | **no** | Δ**27.4 s** < 60 s ⇒ deduplicated |
| 13:43:11.106 | CRITICAL | FAULT | 0.94 | yes | Δ**546 s** > 60 s ⇒ key expired |
| 13:43:46.373 | CRITICAL | FAULT | 0.66 | **no** | Δ**35.3 s** < 60 s ⇒ deduplicated |
| 13:44:30.909 | HIGH | DPA | 0.93 | yes | first of key `(dev, DPA)` |

**5 alerts created, 3 dispatched, 2 suppressed — and the suppression mechanism is named, not
guessed.** `Alerter.deduplicate()` keys on `(device_id, attack_type)` with a **60 s** window
(`core/ai_defense/alerter.py:155-165`, called at `core/ai_defense/monitoring_pipeline.py:170`), and
the four inter-arrival gaps above account for all four outcomes exactly. Note what this implies:
**the suppressed pair happen also to be the two lowest confidences (0.55, 0.66), and that is a
coincidence, not a filter** — there is no confidence gate on dispatch. Anyone re-reading these five
rows should not infer one.

**A second, more consequential fact: nothing was actually delivered anywhere.** The
`[websocket] ALERT {...}` lines are the **dev fallback**, not a socket write —
`alerter.py:146-152` dispatches to the websocket only `if self._ws is not None`, and otherwise
writes a structured log. `self._ws` was `None` for this entire run, so the three "dispatched"
alerts became **log lines**. This independently corroborates the committed finding that
`ZT_ALERT_CHANNELS=websocket` is a **measured no-op** without a manager attached
(`PROMOTION_DECISION.md`).

So the honest statement of what a false positive costs an operator *on this deployment as
configured*: a **CRITICAL-level alert object** is created every time (4 CRITICAL, 1 HIGH), 3 of 5
survive dedup, and **0 of 5 reach a human**, because no alert channel is wired up. That is not a
quiet queue entry and it is not a page either — it is a log line. Wiring a real channel is part of
the batched promotion, not something this run changed.

### 5.3 The queue is EMPTY, and that is the CORRECT outcome

Read directly from the run's own database, `models/robustness/reports/live_traffic_queue.sqlite`,
after exit — not inferred:

```
quarantine_queue    0 rows
attack_incidents    0 rows
policy_violations   0 rows
devices / certificates / auth_events   0 rows
```

`ZT_TRIAGE_BAND` is unset, so `enqueue()` has no producer, and `decide()` short-circuits on
`is_attack` before the band is consulted. The band is additionally INERT on real benign silicon
(§4.8: 0/183 offline + 0/123 live) — now extended by **0 quarantines across 775 more windows**.
An empty queue here is the specified behaviour of an unarmed band, not a defect.

The zero rows in `devices`/`certificates`/`auth_events` are the same story: this run's DB is a
scratch database created for the run, and the successful 13:20 authentication was served from the
gateway's own identity manager, not persisted here.

### 5.4 What the UI would have told the operator (read from source, not from the live probe)

Labelled as a **code reading**, because §5.1 means it was not observed live. `gateway/api/routes/dashboard.py:143-148`
and `gateway/api/static/triage_dashboard.html:218` state the **AM-CPA exclusion in the frame
itself** rather than behind a fetch — *"The queue is not a safety net for AM-CPA"*, and that an
empty queue "is NOT evidence of no AM-CPA activity". That is the one guardrail that stops an
operator misreading §5.3. The shell likewise states that **quarantine is not block**, and `/triage`
labels the band's provenance as **SYNTHETIC** (`vlsi/reports/triage_band_verify.json`).

---

## 6. P4 — sustain: the decision path held, the capture harness did not

**Run length achieved: 25.6 minutes** of wall clock (13:28:00 → 13:53:38), 100 arms, 25 human
presses, 25 captures, 775 windows, one long-lived gateway process throughout.

**It was bursty, not continuous — and a single burst is not live traffic, so here are the bursts:**

| burst | window | captures | span |
|---|---|---|---|
| 1 | 13:28:00 – 13:29:00 | 4 | 1.0 min |
| 2 | 13:32:01 – 13:33:58 | 7 | 2.0 min |
| 3 | 13:42:45 – 13:44:46 | 8 | 2.0 min |
| 4 | 13:48:44 – 13:49:09 | 2 | 0.4 min |
| 5 | 13:52:44 – 13:53:38 | 4 | 0.9 min |

Median inter-capture gap 18.3 s, max 526.8 s. The gaps are batch boundaries and human rest, not
stalls in the service.

### The serving path: stable, no leak, no wedge, no drift

- **0 window alerts** and **0 calib-drift windows** across all 775 windows.
- **25/25 captures admissible**; nothing dropped; the `seen` set never mis-keyed.
- Consumer RSS **409 MB**, CPU 14 s over ~25 min uptime — no leak signature.
- Inference **1.773 ms** (first half of captures) → **1.902 ms** (second half).

That last line is a **+7 % creep**, and it is reported rather than averaged. It is small, monotone
across the split, and not attributable from this data alone (thermal, host scheduling, and TFLite
arena reuse are all consistent with it). It did not affect a single verdict. It is *not* dismissed:
if it were linear in run length it would matter over hours, and this run is 25 minutes.

### The capture harness: measurably degraded

Good-capture rate **per arm**, by block:

| arms | rows | good | CAPTURED | RECOVERED | PRE-TRIGGERED | WEDGED |
|---|---|---|---|---|---|---|
| 1–20 (two passes) | 40 | 11 | 5 | 6 | 13 | 16 |
| 21–40 | 20 | 8 | 6 | 2 | 6 | 6 |
| 41–60 | 20 | **2** | 2 | **0** | 10 | 8 |
| 61–80 | 20 | **4** | 4 | **0** | 8 | 8 |
| **total** | **100** | **25** | 17 | 8 | 37 | 38 |

Overall **4.0 arms per good capture** — worse than the ~3 the 31 %-yield trap budgets.

Two things are true and neither is smoothed:

1. **Yield per *press* stayed 1.00** — 25 presses → 25 admissible captures, all 25 with a perfect
   1024/1024 census. Both failure modes (`sample_count > 0` at arming; FULL persisting after a
   settled re-read) are detected **before** the press and cost no press. The human was never asked
   to press for a capture that then failed.
2. **The fraction of arms that reach a press collapsed** — 8/20 in block 3, then 2/20, then 4/20.
   `RECOVERED` fell to **zero** in both late blocks: the S1–S4 salvage ladder stopped rescuing
   anything.

**Mechanism: not established, and deliberately not asserted.** Every batch is a separate
`vivado -mode batch` process, so accumulated *Vivado session* state cannot be the whole story —
block 5 was a fresh process and recovered only to 4/20, roughly half of block 3. Two readings fit
the data equally well: persistent board/hw_server state that survives process teardown, or block
3's 8/20 was simply the favourable tail of a noisy ~25 % process. 16–20 arms per block cannot
separate them. Recorded as an open harness question, not as a finding about the detector.

**The degradation is in the JTAG/ILA arming leg, not in the decision path.** Both late-block
captures that did land (42, 49, 71, 72, 77, 78) were clean direct `CAPTURED` readbacks with 0 FP,
0 alerts and perfect censuses.

### Why the run stopped

The operator's press budget was ~50+; **25 presses** were spent. Stopping was a judgement, not
exhaustion: the FP interval was already tight enough to state a result, both agreement checks had
resolved, the arming degradation had been characterised across four blocks, and further blocks buy
a longer stability window rather than a materially better rate — at ~4 arms and one human press per
capture.

### A correlation that was checked and does NOT hold

An earlier reading of blocks 1–2 suggested the FPs came from `RECOVERED` (salvaged) readbacks
rather than direct ones. **It does not survive the full data:** run27 and run34 are both FPs from
direct `CAPTURED` readbacks. Final tally **2/8 salvaged vs 3/17 direct** — no support for a
salvage-induced FP. Recorded explicitly as unsupported so it is not re-derived later.

---

## 7. Compliance and hazards

**Hard rules honoured:** nothing trained or fine-tuned · bitstream not re-synthesised · deployed
models and existing `vlsi/reports/` evidence untouched · no bar, gate or metric definition changed
· nothing from §5 re-run · **no `setx`** · ep2 re-graft not opened · §2.6/§2.8/§2.9 (second board)
untouched · `models/train_model_v5.py` never invoked (its `--stage clean` overwrites the deployed
`zerotrust_ai_v5.h5`).

The aux-head limitation is a **head-class limit**, not a feature-space collision. Unchanged here.

**Traps re-confirmed live:**

- **BTNU is a human press.** `CPU_RESETN` was never substituted; it aborts the campaign and still
  reads back "clean" with zero encryptions (0/8 vs 4/8). Every capture was validated by strobe
  count (2048) before use.
- **`SAMPLE_COUNT > 0` at arming is arithmetically doomed** to 1024/1023 — caught before the press
  on all 37 PRE-TRIGGERED arms, costing no presses.
- **A first-poll FULL must be re-read after a settle** — the 38 WEDGED arms are those where FULL
  persisted through the settled re-read.
- **Never reprogram to recover a capture** (`program_hw_devices` destroys the data). No arm was
  recovered by reprogramming.
- **Vivado `-log`/`-journal` must precede `-tclargs`** — the producer script refuses the run
  otherwise (`v84_ila_livetraffic.tcl:146-155`).
- **`STATUS.` prefix** on ILA probes.

**New hazard recorded — duplicate run indices.** Blocks 1 and 2 both started at index 1, so
`timing.csv` holds **40 rows across run numbers 1–20** with duplicated run numbers, and the
consumer's `seen` set is keyed on run number. **Audited and clean:** 25 good arms, all 25 run
numbers distinct, 25 CSVs on disk, 25 JSONL rows — no capture was overwritten and none was
silently skipped. That outcome was luck, not design. Always start a new block at a disjoint index
(blocks 3–5 did: 21, 41, 61).

---

## 8. Artefacts

| path | what |
|---|---|
| `vlsi/syn/vivado/v84_ila_livetraffic.tcl` | producer: arm → poll → press → readback, `timing.csv` |
| `models/robustness/live_traffic_run.py` | consumer: live gateway + front-end arming + scoring |
| `vlsi/reports/live_traffic_runs/` | 25 `runXX.csv` captures + `timing.csv` (100 arms) — ADDITIONAL |
| `models/robustness/reports/live_traffic_windows.jsonl` | 25 per-capture rows, written as they landed |
| `models/robustness/reports/live_traffic_run.json` | aggregate + timing breakdown + `dashboard_live` (4×401, §5.1) |
| `vlsi/reports/live_traffic_census.json` | census of the 25 new captures |

The cross-process handshake is the epoch pair in `timing.csv`
(`t_full_epoch_ms`, `t_csv_epoch_ms`): a row appears only after `write_hw_ila_data` has closed the
CSV, so the consumer never reads a partial file.

`models/robustness/reports/live_traffic_queue.sqlite` is a **throwaway** queue DB — never the
deployed dashboard's — and is not committed.

---

## 9. Bottom line

The board ran against the live gateway, in real time, through the deployed v6 + 10:3 decision path
with the RAW front-end active via the registry, and served **775 windows from 25 live captures at
0.645 % benign FP (CP95 [0.210 %, 1.499 %])** — an interval containing both committed offline
figures. Inference at 1.84 ms is ~0.02 % of the cycle; the human press and JTAG readback are the
cost. The serving path sustained 25.6 minutes with **zero 10:3 window alerts**, zero calib-drift
windows and no leak — though the per-window alerter did raise 5 alerts, one per false positive, of
which 3 survived dedup and **0 reached a human, because no alert channel was attached** (§5.2). The
demonstration rig did not sustain equally well: arming yield fell from 8/20 to 2–4/20
for reasons this run cannot pin down.

**One objective was not met.** P3 asked for what an operator actually sees, and the four dashboard
payloads were **not** retrieved — the probe's own auth was broken (§5.1). What P3 did establish is
that auth is enforced live on all four endpoints, that the queue is genuinely empty and correctly
so, and that a false positive raises a **CRITICAL-level alert** (4 CRITICAL, 1 HIGH) which **no
human receives**, because no alert channel is attached — the delivered artefact is a log line. The
payloads themselves are owed.

Three things a reader should not take from this document: it is **not** continuous traffic (the
hardware cannot stream); the low-margin/FP correlation in §4 is **not** a per-window proof; and
§5.4's UI guarantees are a **code reading**, not a live observation.

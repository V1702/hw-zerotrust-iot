# P5 — the live traffic run, and the close of this project

**Status: EXECUTED 2026-09-10. P5 is the finish line (user decision 2026-09-10);
P6/ESP32 was not started; it is next, on the user's go.** Plan of record: `P5_LIVE_RUN_PLAN.md` (`10dfcbf`).

## 0. The verdict, in the words the plan asked for

The deployed decision path served **real benign traces from one real Nexys
A7-50T, in real time as they landed, with a real pager armed** — and paged
nobody, because nothing in the cohort warranted it.

- **6 admissible REAL captures, 186 windows served, 174 adjudicated, 12 blinded
  by the warm-up exclusion. 0 false positives. 0 consensus alerts. 0 pages from
  the benign campaign.**
- **The cohort is BENIGN ONLY, by construction.** `v84_fpga_top` has three
  inputs, so no attack stimulus can enter without a re-synthesis. **Any page
  from it would have been a FALSE POSITIVE, not a detection. This run measures
  no attack recall on real silicon.**
- **The zero is not the §4.8 zero.** A positive control ran first, through the
  same deployed chain and the same real pager, and **delivered one page, HTTP
  200**. So the chain is known to work and the benign zero is a reading.
- **That positive-control page is the first page in this project to leave for
  a person's phone.** It was SYNTHETIC (`window_alert` forged on a real benign
  window), and **key custody was the software-emulated HSM and the trust anchor
  was the development root** — both still degraded, unchanged by this run.
  Delivery is counted at ONE end (the pipeline's 2xx). **The operator confirmed
  the notification arrived on the phone** (2026-09-10, reported in session) —
  an eyewitness receipt, not one this artefact can reproduce.

## 1. The configuration, read live — no disagreement with the plan

Read from `HKCU:\Environment` at session start, never from a process block or
from `P5_LIVE_RUN_PLAN.md` §1:

- **22 flags / 15 live / 7 unset** — exactly §1's list. Unset: `ZT_RAW_FRONTEND`,
  `ZT_HSM_BACKEND`, `ZT_HSM_PKCS11_LIB`, `ZT_PKI_STRICT`, `ZT_BOARD_SERIAL`,
  `ZT_READY_STRICT`, `ZT_DESPECKLE`. (`ZT_BOARD_SERIAL` is then set IN-PROCESS by
  the harness, by design, so the front-end resolves through the registry.)
- `python -m gateway --check` (hive-seeded): exit 0, `ready: true`,
  `ready_strict: false`, `alert_webhook_armed: true`, band / consensus / warm-up
  / long window all `*_active: true`.
- **Degraded list: exactly 2** — `root of trust` (emulated HSM) and `PKI trust
  anchor` (development root). **Both are blocked by circumstance — a purchase
  and a CA — not by unfinished engineering** (`FUTURE_WORK.md`, recorded at close).
- md5s unmoved: v6.tflite `764bee4e…b5b2`, v6.h5 `9379447d…89df`, v5.h5
  `ed267812…759e` — checked at start **and at close, unmoved (§7)**.
- Board: `v84_program_and_probe.tcl` → `PROG_RESULT=OK`, `hw_ila_1` depth 2048,
  JTAG serial `210292B578F2A`. It was still configured from the pre-flight, so
  it was NOT reprogrammed.

## 2. Gate 4 — the positive control, before the benign campaign

`models/robustness/p5_positive_control.py` → `reports/p5_positive_control.json`,
**gate PASS 4/4**.

- Flags seeded from the hive; the LIVE alerter asserted to carry the hive's URL
  (compared, never printed).
- Source: committed August real capture `run01.csv` (admissible, read-only),
  through the RAW front-end via the registry.
- **POSITIVE**, device `SYNTHETIC_P5_positive_control`: windows 0–1 served
  unforged (warm-up, blinded); window 2 — the first ADJUDICATED one — had
  **`window_alert=True` forged and nothing else**. The engine's own verdict under
  the forgery was NO_ATTACK, confidence 0.965, margin 0.938, `is_attack=False`.
  **`is_attack` was never forced** — consensus keys on `window_alert` alone, so
  an `is_attack` control is inert on this host (P4.12). Hops
  **1 detection → 1 created → 1 past dedup → 1 dispatched → 1 delivered (2xx)**,
  0 failed. alert_id `f860e76f6e4d4fb9adf9a854e1b7eedf`.
- **BENIGN CONTROL ON THE SAME VECTOR**, device `SYNTHETIC_P5_negative_control`:
  all 31 windows with `window_alert`/`long_window_alert` forged FALSE →
  **0 dispatched, 0 delivered**. So the one page is attributable to the forged
  field.
- **Cost of the delivered page: 2127.7 ms** of synchronous serving-loop time
  (the whole `process_trace` call, inference included). That is **above** the
  1281–1335 ms measured when the pager was armed; n = 1, public-internet round
  trip, 3.0 s ceiling. Reported as measured, not reconciled.
- Its windows are on their own devices in their own process and **never enter
  the benign denominator below**.

## 3. The benign campaign

Two processes: the consumer (`live_traffic_run.py --follow`, hive-seeded, output
redacted as it streamed) and the producer (`v84_ila_livetraffic.tcl -tclargs 20
1 1 10 20 reports/p5_live_runs`). **`--alert-webhook` was NOT passed**, so the
host's real pager stayed the destination.

### 3.1 The arms

| outcome | arms | notes |
|---|---|---|
| CAPTURED | 3 (01, 06, 18) | direct readback |
| RECOVERED | 3 (08, 10, 13) | JTAG readback corrupted (`Xicom 50-41`), salvaged by S1 retry — no reprogram |
| PRE-TRIGGERED | 10 | `SAMPLE_COUNT=1` at arming → can only reach 1024/1023; skipped, **no press asked** |
| WEDGED | 4 (09, 14, 15, 16) | FULL persisted after a settled re-read; skipped, no press |

**20 arms → 6 presses → 6 admissible captures** (all 2048 rows, `dbg_phase`
1024/1024 — the unrelaxed census). Yield **0.30 per arm, 1.00 per press** —
the ~31 % the plan budgeted. BTNU only; CPU-RESET never touched.
`trig_to_full` 682–704 ms on the five polled arms, against the derived 711.6 ms.

### 3.2 Per capture (live JSONL + the per-window re-score, which agree exactly)

| capture | windows | raw classes | decisions | adjudicated attacks | 10:3 alerts | margin min | e2e first window |
|---|---|---|---|---|---|---|---|
| run01 | 31 | NO_ATTACK 31 | allow 31 | 0 | 0 | 0.999925 | **re-served**, not live (§5.2) |
| run06 | 31 | NO_ATTACK 30 · **FAULT 1** | allow 31 | 0 | 0 | **0.347988** | **not measurable** (§5.3) |
| run08 | 31 | NO_ATTACK 31 | allow 31 | 0 | 0 | 0.999983 | 1644 ms |
| run10 | 31 | NO_ATTACK 31 | allow 31 | 0 | 0 | 0.999968 | 2479 ms |
| run13 | 31 | NO_ATTACK 31 | allow 31 | 0 | 0 | 0.999971 | 3076 ms |
| run18 | 31 | NO_ATTACK 31 | allow 31 | 0 | 0 | 0.998178 | 432 ms |

### 3.3 The numbers the plan asked for, side by side

- **Per trace (adjudicated): 0 FP / 174**, Clopper-Pearson 95 % **[0, 2.10 %]**.
  `benign_fp_rate_all_served` = 0/186 is kept alongside and **UNDERSTATES** the
  rate whenever the warm-up exclusion is armed (a blinded window cannot be an
  FP). At n = 174 this is consistent with the committed 2/2726 (0.0734 %) and
  **no claim is made that the rate moved**.
- **10:3 consensus: 0 window alerts.** Long window (100:8): 0.
- **`alerts` 0 beside `alerts_withheld` 0.** Nothing was detected, so nothing
  was withheld by policy. **Fewer pages than P4.6** (which delivered 1 page over
  94 captures, before consensus was promoted) **is the deliberate, expected
  consequence of consensus, not a regression** — and at 6 captures it is not a
  rate comparison at all.
- **The one non-benign raw verdict:** run06 **w0 FAULT, confidence 0.672, margin
  0.348** — inside the warm-up, so its verdict was **WITHHELD, not adjudicated**
  (`withheld_is_attack: true`). It is the lowest margin of the run and the only
  window below 0.998. It did not page: `ZT_WARMUP_ALERT=3` needs three withheld
  detections and this run had one. That is the P2b mechanism (a w0 misfire)
  caught by the fix that was promoted for it — the fix working, not failing.
- **Queue depth 0, and it is a REAL reading.** The band was LIVE
  (`ZT_TRIAGE_BAND=0.0:0.20`, `ZT_TRIAGE_PERSIST=1`, read from the environment
  into the artefact), and P4.8 §5 proved the producer can enqueue. No window
  entered it: the lowest margin of the run was 0.348, above the 0.20 bound, and
  every other window sat at ≥ 0.998. That repeats §4.8's "margins pinned at the
  ceiling" on fresh silicon.
- **Per-window arrays, not reductions:** `reports/p5_per_window.json` — every
  window's class, confidence, margin, `is_attack`, decision, `window_alert`,
  `long_window_alert`, `withheld_is_attack` (§5.4 for why a separate file).

### 3.4 The alert chain (ONE end) and the live gateway

Benign campaign, the real pager live and routed from the hive:

| hop | count |
|---|---|
| detections | 0 |
| alert objects created | 0 |
| past dedup | 0 |
| dispatched | 0 |
| delivered (2xx receipted) | 0 |
| delivery failed | 0 |
| withheld by policy | 0 |

**0 benign pages** — the correct answer for a benign-only run, and not a vacuous
one only because Gate 4 (§2) showed the same pager DOES fire when a
`window_alert` reaches it. The harness's `armed: false` refers to its own
`--alert-webhook` test receiver, which was deliberately NOT used (it silences
the real pager — `p5_preflight_traps`); the canned `reached_a_human` string in
the artefact describes what a delivered page *would* mean and, at 0 hops, claims
nothing. Both-ends check: not available (external endpoint).

Live gateway, read in-process with the carried token: `/system_health`,
`/triage/overview`, `/triage/queue`, `/metrics` all **HTTP 200**; model `v6`
tflite, 88 features, `window_alert 10:3` active, RAW front-end active, triage
band `0.0:0.20` **active with queue total 0**. Auth: **1 mint, 5 refreshes,
0 re-mints** — the token was carried for the whole run.

### 3.5 Where the time went

| stage | p50 | range | reading |
|---|---|---|---|
| arm → first strobe | 12.0 s | 7.5–94.8 s | the operator's press — human time |
| first strobe → ILA full | 695 ms | 682–704 ms | the campaign itself; derived 711.6 ms |
| ILA full → CSV on disk (JTAG) | 436.5 ms | 0–2207 ms | readback dominates the machine side |
| scoring, 31 windows / capture | 132 ms | — | |
| per-window latency | 4.07 ms (p95 11.7) | max 14.2 ms | |
| inference | 1.16 ms (p95 3.9) | — | |
| ILA full → verdict | **2.12 s** | 0.43 s – 17.1 min | tail = captures that waited across the consumer restart (§5.2) |
| full → next full (cadence) | 23.8 s (n = 5) | 13.3 s – 21.8 min | human-paced |

Arms: 20 → 3 CAPTURED + 3 RECOVERED = **6 admissible** on 6 presses (yield
1.0 per press); 10 pre-triggered and 4 wedged were skipped before a press. No
run-number collision (`arm_log_audit`). **Inference is ~1.2 ms of a
multi-second, human-paced cycle; no throughput figure here is a property of the
detector.**

## 4. What this run establishes, and what it does not

**Establishes:**
- The frozen, promoted configuration serves real benign silicon live without a
  false positive or a page over 6 captures / 174 adjudicated windows.
- The pager chain works end to end at the transport level on the deployed host:
  one forged `window_alert` → one 2xx from the real external endpoint, with a
  zero-expected control beside it — and **a person saw it on the phone**
  (operator-confirmed, n = 1, synthetic trigger).
- The band is live and genuinely empty on real benign silicon.

**Does not establish:**
- **Any attack recall on real silicon** — benign-only cohort, by construction.
- **Any throughput property of the detector** — the loop is `arm → human press
  → 711.6 ms campaign → JTAG readback → score`; inference is ~1–4 ms/window.
- **Production custody** — keys were in the emulated HSM, the anchor was the dev
  root.
- **A machine-checked receipt** — the pipeline counts its own 2xx; the phone
  receipt is the operator's word, and there is no both-ends counter against a
  third-party endpoint.
- **A real detection reaching a person** — the one page that did was forged.
- **A rate change** — 0/174 is inside the committed interval.

## 5. Defects found during the run — fixed, recovered, or reported

1. **The per-window file was hard-coded to COMMITTED evidence.**
   `live_traffic_run.py` wrote `JSONL` to the committed
   `live_traffic_windows.jsonl` (read by `margin_window_pairing.py`,
   `p2_fp_campaign.py`, `alert_policy_replay.py`) and opened it `"w"`;
   `--runs-dir`/`--out` did not move it. **I added a `--jsonl` flag before the
   run but did not wire it into `open()` until after the consumer had started**,
   so the first consumer truncated the committed file (25 → 1 line). Recovered
   by `git checkout` once the consumer exited (25 lines, diff clean); the P5
   content was preserved first as `p5_live_windows_attempt1.jsonl`. The flag is
   now wired; its default is unchanged, so the default path is byte-identical.
2. **The consumer only writes its aggregate on idle timeout (900 s).** Arm 06's
   press did not come within its 300 s window, the consumer idled out after
   serving run01, and wrote `p5_live_run_attempt1.json` (1 capture, 0 FP,
   dashboard 4×200, token carried). A fresh consumer was started with
   `--idle-timeout 3600`; the producer was still blocked in `wait_on_hw_ila` on
   arm 06, so the campaign continued without loss. The fresh consumer re-scored
   run01 at start-up (it reads every row of this P5-only directory) and
   **reproduced attempt 1 exactly** (31/31 NO_ATTACK, margin_min 0.999925) —
   a determinism check. run01's end-to-end latency in the final artefact
   (~1 026 s) is therefore a RE-SERVE and is excluded from any latency claim.
3. **run06's end-to-end figure is not comparable.** It was captured after its
   fill-poll timed out, so the producer logged `t_full_epoch_ms == t_csv_epoch_ms`;
   its 588 ms is readback → verdict, not ILA-full → verdict. Excluded.
4. **Neither artefact keeps per-window arrays** — `main()` strips every `_` key
   from the JSONL as well as the JSON, contrary to the plan's premise. Closed by
   `models/robustness/p5_per_window.py`: the 6 captures re-served in live order
   through the identical deployed path, pager CLEARED in that process, with a
   **faithfulness gate — PASS, 6/6 captures, 0 diffs** on n_windows, classes,
   decisions, attacks, window_alerts, margin_min, margin_median.
5. **The run log.** The first consumer's redaction pipe (`Add-Content` per line)
   dropped lines under file-lock contention; nothing dropped reached disk, so
   nothing leaked. The second consumer streamed through one handle and its log
   is complete. The JSON/JSONL artefacts are authoritative either way.
6. **FIXED AT CLOSE (user go) — the pager topic was exposed by readiness.**
   `webhook_status()` put the FULL resolved URL in `alert_webhook`,
   `readiness_report()` carried it, and **`/ready` is in `PUBLIC_PREFIXES`
   (unauthenticated)**. Possession of an ntfy topic IS the authorisation to
   publish (and subscribe) to it. The same URL was printed by
   `python -m gateway --check`, in the ARMED warning, in every delivery error and
   at INFO on every delivered page. During P5 the gateway bound 127.0.0.1 only.
   **Fix:** `redact_webhook_url()` (`core/ai_defense/alert_webhook.py`) shows
   `scheme://host[:port]/<redacted>` on every one of those surfaces; dispatch
   still posts to the real URL; `alert_webhook_armed` is still computed from the
   real value, so the readiness disclosure is unchanged. No existing test pinned
   the full URL, so none was edited; pinned by `tests/unit/test_webhook_redaction.py`
   (with positive controls: host visible, page still receipted 2xx).
   **Still owed, and the operator's alone: rotate the topic** — earlier
   `--check` runs printed it, and rotation needs the phone re-subscribed.
7. A stale console caption (`quarantines … (band unset — expected 0)`) now reads
   the band from the environment.

## 6. Artefacts

| file | what |
|---|---|
| `models/robustness/reports/p5_live_run.json` | the live consumer's report — all 22 flags self-recorded. **The pre-fix harness DID record the full pager URL** (`deployed_flags` and `dashboard_live…config.alert_webhook`); the committed copy is scrubbed to `scheme://host/<redacted>`, and both surfaces now redact at source (§5.6) |
| `models/robustness/reports/p5_live_windows.jsonl` | per-capture lines, as served |
| `models/robustness/reports/p5_per_window.json` | per-window arrays + faithfulness gate |
| `models/robustness/reports/p5_positive_control.json` | Gate 4 |
| `models/robustness/reports/p5_live_run_attempt1.json`, `p5_live_windows_attempt1.jsonl` | the first consumer (§5.2) |
| `vlsi/reports/p5_live_runs/` | the captures + producer log — **gitignored, not committed** |

## 7. Close

- **Suite: 1125 passed / 0 failed, ALONE**, `ZT_ALERT_WEBHOOK_URL` cleared in the
  test process, no consumer, producer or monitor running (191 s). The three
  wall-clock tests passed in the full run.
- **The delta over the 1083 baseline is +42, and all of it is attributed:**
  +24 `test_audit_g6_reproduction.py` (P4.13, `61d276a` — added after 1083 was
  recorded and never re-baselined), +4 `test_p5_harness.py`, +14
  `test_webhook_redaction.py`. **No existing test was edited, relaxed or
  removed.**
- **md5s at close, unmoved:** v6.tflite `764bee4e271d76384965df242c65b5b2`,
  v6.h5 `9379447d2f3aad9d366f64db994389df`, v5.h5
  `ed267812f9e67ba38bb8923175a4759e`.
- **Secret hygiene:** the pager topic appears in **0** tracked or untracked
  files after the §5.6 scrub, and in **0** commits (`git log --all -S`). It
  lives in the HKCU hive only. **Rotation is owed by the operator.**
- Nothing tuned, no threshold, band or rung moved, no flag promoted or
  un-promoted. `train_model_v5.py` not run. P6/ESP32 not started.

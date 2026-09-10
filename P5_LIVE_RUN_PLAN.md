# P5 — the live traffic run, and the close-out of this project

**Status: pre-flight DONE, run NOT started.** Written 2026-09-10, at the end of
the session that armed the pager (Gate 1) and cleared the board (Gate 2
pre-flight). The next session executes §A, then §B, then §C, and stops.

**Scope decision, taken by the user 2026-09-10: P5 is the finish line. P6/ESP32
is explicitly OUT and stays parked in `FUTURE_WORK.md`.** Do not start it, do
not "just bring the board up to see", do not add an ESP32 entry to
`config/boards.yaml`.

---

## §0 Read this before touching anything

Three files carry the state this plan assumes. Read them, do not re-derive
their numbers from here:

- `NEXT_SESSION_WEBHOOK_LIVE_PLAN.md` §R — the twelve reviewer findings. Four
  were verified blockers; all four are now discharged (see §3).
- `PRODUCTION_READINESS_INPUTS.md` — **§1 is WRONG and is not yet corrected in
  the file.** It says a Slack/Teams/Discord incoming webhook is enough. It is
  not: `post_alert` and `probe_payload` POST this project's own dict as raw
  JSON with no `text` (Slack) and no `content` (Discord) key, so those
  providers answer HTTP 400. Fixing that sentence is a §C task.
- `models/robustness/live_traffic_run.py` — the consumer. Its docstring is
  authoritative about what "live" honestly means here.

**The one hard rule about the pager:** `ZT_ALERT_WEBHOOK_URL` holds an ntfy.sh
topic. Possession of the topic string IS the authorisation to publish to it. It
lives in `HKCU:\Environment` and nowhere else. **Never write it to a repo file,
a report, a log excerpt, a commit message or a chat transcript.** Read it from
the hive when you need it; print `<redacted>` when you must show it.

---

## §1 The frozen configuration (Phase 1, closed 2026-09-10)

Read every value from the hive, never from this table. The table is here so a
DISAGREEMENT is visible, not so it can be trusted.

Inventory **22 total / 15 live / 7 held** (`core.config.settings.ALL_DEPLOYMENT_FLAGS`).

Live: `GATEWAY_CA`, `GATEWAY_CERT`, `GATEWAY_KEY`, `ZT_ALERT_CHANNELS=webhook`,
`ZT_ALERT_POLICY=consensus`, `ZT_ALERT_WEBHOOK_URL=<secret>`,
`ZT_MODEL_VERSION=v6`, `ZT_PKI_CRL=certs/crl.pem`, `ZT_TRIAGE_BAND=0.0:0.20`,
`ZT_TRIAGE_PERSIST=1`, `ZT_TRIAGE_UI=1`, `ZT_WARMUP_ALERT=3`,
`ZT_WARMUP_EXCLUDE=2`, `ZT_WINDOW_ALERT=10:3`, `ZT_WINDOW_ALERT_LONG=100:8`.

Held, each with a read reason:

| Flag | Held because |
|---|---|
| `ZT_RAW_FRONTEND` | `arm_front_end()` hard-asserts it stays unset; an explicit path beats the registry (D6) and would remove the source under test. Arming it CRASHES P5. Permanently held. |
| `ZT_HSM_BACKEND`, `ZT_HSM_PKCS11_LIB` | no physical token. Fail-closed: arming gives 1 failed / 25 errors, and those errors are CORRECT. |
| `ZT_PKI_STRICT` | refuses the dev root by marker. Promotes with a real CA or not at all. |
| `ZT_BOARD_SERIAL` | set in-process by the harness by design, so `boards.yaml` and D6 resolution stay under test. A `setx` would remove the thing being tested. |
| `ZT_READY_STRICT` | would report `ready:false` for degradations that are deliberate here (F13). |
| `ZT_DESPECKLE` | train/serve skew — a repair on the streaming extractor that `batch_power_features` lacks. |

**Degraded list: 2.** `root of trust` (software-emulated HSM — blocked on a
purchase) and `PKI trust anchor` (development root from `gen_pki.sh` — blocked
on a CA whose key this repo has never held). Both are blocked by CIRCUMSTANCE,
not by work. `alert delivery` is CLOSED.

`python -m gateway --check` → exit 0, `ready:true`, `ready_strict:false`,
`alert_webhook_armed:true`. `deployment/scripts/pki_lifecycle.py --check` →
exit 0 (**note the path — it is NOT `tools/`**). Exit 3 is unreachable under
`--check`: `report["renewals"]` is only populated under `--renew`, so 0 means
"nothing inside threshold", not "renewal succeeded".

md5s that must not move: v6.tflite `764bee4e271d76384965df242c65b5b2`,
v6.h5 `9379447d2f3aad9d366f64db994389df`, v5.h5 `ed267812f9e67ba38bb8923175a4759e`.

---

## §2 What P5 is, and what it is not

**It is:** the deployed decision path (v6, RAW front-end via the D6 registry,
10:3 consensus, band live) served real benign traces from one real Nexys A7-50T,
in real time as they land, with a real pager armed.

**It is not a wire.** `v84_fpga_top`'s campaign FSM ends in `S_DONE: ;` — a
terminal state. One BTNU press buys exactly 2048 encryptions = 711.6 ms of AES
traffic, then the design is inert. The loop is
`arm → human press → 711.6 ms campaign → JTAG readback → score`. The cadence is
bounded by a finger and a JTAG link; inference is 1.80 ms/window, so **no
throughput number from this run is a property of the detector.**
`windows_per_second` measured inside a capture is serving throughput of an
already-acquired buffer (the §4.8 L4 trap) and is never reported as a cadence.

**The cohort is BENIGN ONLY.** The design has three inputs, so no attack
stimulus can enter without a re-synthesis. **Therefore any page is a FALSE
POSITIVE, not a detection.** Say so in the write-up, in those words.

**Expected result: few or zero pages.** Committed benign FP is 2/2726 adjudicated
(0.0734%), and `ZT_ALERT_POLICY=consensus` keys on **`window_alert`** — 3 within
10 — not on `is_attack`. Fewer pages than P4.6 is the deliberate, expected
consequence of consensus, not a regression.

---

## §3 What the 2026-09-10 pre-flight already did

All four §R blockers are discharged. Do not re-litigate them; DO re-verify the
two that can decay (marked ↻).

1. **↻ The board was BLANK and is now programmed.** The producer contains no
   `program_hw_devices` by design, and says nothing when the fabric is empty —
   it would have armed against dead silicon. Programmed to `v84_ila.bit`:
   `hw_ila_1`, `CONTROL.DATA_DEPTH 2048`, which is exactly the admissibility
   bar. **A power cycle blanks it again**, so re-check every session with the
   new script committed alongside this plan:

   ```
   cd vlsi
   vivado -mode batch -log prog.log -source syn/vivado/v84_program_and_probe.tcl
   ```
   `PROG_RESULT=OK` (or `CONFIGURED` under `-tclargs probe`) is the gate.
   **The probe trap:** `get_hw_ilas` returns empty on a *configured* board too
   when `PROBES.FILE` is unset — so an empty list without the `.ltx` associated
   is NOT evidence of a blank part. The script associates it first.

2. **`--runs-dir` must be FRESH.** The consumer's `seen` set starts EMPTY and it
   reads every `outcome in (CAPTURED, RECOVERED)` row of `timing.csv`. Pointed
   at the default `vlsi/reports/live_traffic_runs` it would instantly serve 25
   month-old August captures and label them live. That directory is also globbed
   by `margin_window_pairing.py` and `dashboard_payload_probe.py`, and pinned at
   `n_windows == 775` by `tests/unit/test_live_gaps_closure.py` — new CSVs there
   would move committed evidence. **Use `vlsi/reports/p5_live_runs` on BOTH
   halves** (consumer `--runs-dir`, producer 6th `-tclargs`).

3. **Do NOT pass `--alert-webhook`.** `arm_alert_webhook()` OVERWRITES
   `ZT_ALERT_WEBHOOK_URL` with an in-process receiver. It buys a both-ends count
   and costs the phone. With a real pager armed, run WITHOUT it and accept
   one-end (pipeline 2xx) counting — the harness now labels that honestly.

4. **Three stale premises in the harness were fixed** (committed with this plan):
   - `main()` asserted `ZT_TRIAGE_BAND`/`ZT_TRIAGE_PERSIST` were UNSET "(nothing
     promoted)". Both went live in the P4.7/P4.8 batch, so **P5 crashed before
     serving a window.** Re-anchored to the promoted values — the same demand
     ("refuse a reconfigured path") aimed at the current ledger, not relaxed.
     No threshold, band or rung was chosen.
   - The docstring and `report["band"]` claimed the band was unset. With the
     band live, a queue depth of 0 stops being vacuous and becomes a REAL
     reading. Both now read the environment.
   - The alert block hard-coded `"reaches NOBODY — a page costs a log line"`.
     Without `--alert-webhook` that caption would have been written into the
     artefact **while pages landed on a real phone** — the exact "a run that
     doesn't know which config it measured" defect. Now branches on the live
     config and never records the URL.

   101 targeted tests pass (`test_p45_preflight`, `test_token_carrier`,
   `test_warmup_exclude`, `test_live_gaps_closure`, `test_board_registry`), run
   with the pager cleared in-process.

---

## §A — FIRST, explain it to the user. Do not run anything yet.

The user asked, in these words, to have this explained clearly in a fresh
session **before** the run. Open by covering, in plain language and without
dumping the whole file:

1. Where the project stands: Phase 1 froze the config and armed a real pager;
   this is the last measurement before close-out.
2. What P5 measures and what it cannot (§2) — especially that the cohort is
   benign-only, so **a page means a false positive, not an attack**.
3. What will physically happen: two terminals, repeated BTNU presses, ~31% ILA
   yield so roughly 6 good captures out of 20 arms.
4. **What will happen on their phone** — most likely nothing; if a notification
   arrives it is raw JSON (`device_id: nexys_a7_50t_real`, a confidence, a
   class, a timestamp), and each delivered page **blocks the serving loop
   ~1.3 s** (measured 1281–1335 ms, 3.0 s ceiling, dispatch is synchronous).
5. The privacy caveat: alert bodies carry detection metadata and transit
   ntfy.sh, a public third-party service. Fine for one synthetic board, not a
   fleet posture.
6. What the run will and will not establish (§B gate 5).

Then wait for the user's go.

---

## §B — the run

**Gate 0 — the user is physically present and willing to press BTNU ~20 times.**
Never proceed without this; the producer blocks on a human.

**Gate 1 — re-verify, from the hive, never a process read.** A child process
spawned from a shell that predates a `setx` inherits a stale environment block
and reports the flag unset. Seed the checking process FROM the hive:

```powershell
$k = Get-Item HKCU:\Environment
foreach ($p in ($k.Property | Where-Object { $_ -like 'ZT_*' -or $_ -like 'GATEWAY_*' })) {
    Set-Item -Path ("Env:" + $p) -Value $k.GetValue($p, $null, 'DoNotExpandEnvironmentNames')
}
python -m gateway --check
```
Require: exit 0, `alert_webhook_armed: true`, degraded list of exactly 2, and
the 15 live flags of §1. **If any deployed md5 has moved, STOP and report.**

**Gate 2 — the board.** `v84_program_and_probe.tcl` → `PROG_RESULT=OK`,
ILA depth 2048.

**Gate 3 — run it. Two BRAND-NEW terminals** (an older shell will not see the
pager URL).

Terminal A, consumer first so no capture lands unwatched:
```
cd "C:\Users\rajan\Documents\PROJECTS\VLSI\Hardware Zero-Trust IoT with Side-Channel AI Defense"
python models/robustness/live_traffic_run.py --follow --runs-dir vlsi/reports/p5_live_runs
```
Wait for `=== LIVE traffic run — consumer up ===`.

Terminal B, producer:
```
cd "C:\Users\rajan\Documents\PROJECTS\VLSI\Hardware Zero-Trust IoT with Side-Channel AI Defense\vlsi"
vivado -mode batch -log lt.log -journal lt.jou -source syn/vivado/v84_ila_livetraffic.tcl -tclargs 20 1 1 10 20 reports/p5_live_runs
```
(Vivado is not on PATH: `F:\2025.2\Vivado\bin\vivado.bat`.)

**BTNU (M18) only. NEVER CPU-RESET (C12)** — reset aborts the campaign and still
reads back "clean" with zero encryptions (0/8 vs 4/8). Validate by strobe count.
Admissible ONLY at 2048 rows with `dbg_phase` splitting exactly 1024/1024. The
bar is never relaxed for a capture; an inadmissible arm is reported, not served.

**Gate 4 — a positive control, or the zero means nothing.** A zero-expected
result with no positive control is the §4.8 mistake this project has now made
twice. If a synthetic positive control is used, **force `window_alert`, never
`is_attack`** — `ZT_ALERT_POLICY=consensus` keys on `window_alert` alone, so an
`is_attack`-forced control is INERT here (measured: 1 detection, 0 alerts).
Run any such control **before** the benign campaign, note it separately, and
never mix its windows into the benign denominator.

**Gate 5 — report.** Carry the exact recorded config into the artefact (the
harness self-records all 22 flags from `ALL_DEPLOYMENT_FLAGS`; do not hand-write
a subset). Report:
- `alerts` **beside** `alerts_withheld` — never one without the other.
- **Per-window arrays, not reductions** (the JSONL keeps them; the JSON strips
  them by design).
- Per-trace **and** 10:3-consensus numbers.
- A benign control on every vector.
- FP over the **adjudicated** denominator (`served − blinded`), with
  `benign_fp_rate_all_served` kept alongside and named as UNDERSTATING it.
- Queue depth — and state that the band was LIVE, so a 0 is a real reading.
- The alert chain hop counters, labelled as ONE end (no both-ends check is
  possible against an external endpoint).

Label the result with what it does and does not establish. **If a page reached
the phone, that is the first run in this project where a detection reached a
person — say so plainly, and say in the same breath that key custody was the
software-emulated HSM and the trust anchor was the development root.**

---

## §C — close the project

1. Write `P5_RESULT.md` — the §B gate 5 content, plus the honest negative
   framing (benign-only cohort ⇒ any page is an FP; no attack recall is
   measured on real silicon by this run).
2. `FUTURE_WORK.md`: tick P5. **Leave P6/ESP32 parked** — user decision
   2026-09-10. Record the two remaining degraded entries as blocked by a
   purchase and a CA respectively, not by work, so a reader does not mistake
   them for unfinished engineering.
3. Correct `PRODUCTION_READINESS_INPUTS.md` §1 (the Slack/Discord error, §0).
4. Update `current_state.md` — **terse**; verbose notes go to `ENG_NOTES.md` /
   `BUGS_FIXED.md`.
5. Suite: run it **ALONE**, and **DISARM the pager first** (clear
   `ZT_ALERT_WEBHOOK_URL` in the test process — the suite POSTs ~2 real alerts).
   Three tests are wall-clock and flake under concurrent load
   (`test_single_latency_under_target` ×2, `test_handle_attack_dispatch`);
   passing alone is the bar. Baseline to beat: **1083/0**.
6. Commit. Consider a tag. **Commit no key, certificate, capture, or the ntfy
   topic.**
7. Update memory: close out `p5_preflight_traps`, write the P5 result entry,
   and fix the ordering tracker.

---

## §D standing constraints (verbatim, from the user)

> never run `train_model_v5.py`; never fp16 the v6 aux gate; retune no
> threshold, band or rung and relax no test; STOP and report if any deployed
> md5 moves; commit no key, certificate or capture. Run the suite ALONE — and
> not while a real pager is armed, it POSTs ~2 real alerts. Then report and
> stop; don't start P6/ESP32.

---

## §E stuck protocol

- **An assertion fires in the harness.** Read WHY before changing anything. The
  P4.7/P4.8 case was a stale premise and the fix was to RE-ANCHOR the pin to the
  current ledger, not to delete it. If discharging an assertion would require
  relaxing a test or retuning a band, **that is the answer: hold it, and record
  why.**
- **Captures come back inadmissible in a streak.** Expected — ILA yield is ~31%,
  budget ~3 arms per good capture. Check `PROG_RESULT` and the strobe count
  first. **Never reprogram to recover a capture** (it destroys the data).
  Never CPU-RESET.
- **No pages at all, and you wanted to know the chain works.** That is the
  expected benign result. Do NOT lower a threshold to produce one. Use the
  Gate 4 positive control, `window_alert`-forced, run separately.
- **The phone gets a page you did not expect.** It is an FP on benign silicon —
  a result, not an incident. Record it; do not retune anything to suppress it.
- **Anything disagrees with §1.** The hive wins over this document. Report the
  disagreement rather than reconciling it silently.

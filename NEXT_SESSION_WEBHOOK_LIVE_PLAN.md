# NEXT SESSION — arm the deployment, reconcile the harness, then run P5

**Written 2026-09-05 at the close of P4.13 (`61d276a`), then REVISED after an
independent review that found four blockers. Sections B0–B10 are the executable
plan. Section R is the review that produced them and is worth reading for the
reasoning. The kickoff prompt is at the very end.**

**Read section B0 first. It says whether this session can finish at all.**

---

## 1. Why this order

The user's instruction, verbatim: *"we first do these two the webhook URL and any
other things left, before the live traffic run so that this test will be like an
actual test when it is deployed."*

So P5 must run against the real deployed configuration. Two honest
qualifications, both established by measurement rather than assumed:

**The webhook is the only one of the three inputs that changes what P5
measures.** P5 measures detection → alert → dedup → dispatch → **delivery**. A
PKCS#11 token changes key custody and is verified to be nowhere on that path.
The PKI anchor is a weaker claim than the first draft of this plan made:
`GATEWAY_CA/CERT/KEY` are live and are consumed by the API that P5's
dashboard-payload arm posts to, so **the anchor IS in that transport path** — a
real CA changes which anchor is presented, not the detection mechanism. The
conclusion (do not delay P5 for the CA) stands; the reason "neither is on that
path" was too strong and is corrected here.

**`ZT_PKI_STRICT` cannot be sequenced ahead of P5 at all.** It refuses the dev
root by marker, so arming it without a real CA fails the gateway closed against
its own anchor.

---

## 2. State as of `61d276a` — VERIFY, do not trust these lines

Read flags from **`HKCU:\Environment`**, never from a process, never from this
file. Counts in documents go stale; the hive does not. Drive the list off
`ALL_DEPLOYMENT_FLAGS` (22 entries, `core/config/settings.py:78-99`) so the
record matches what P5 itself captures at `live_traffic_run.py:768`.

**14 live:**

```
ZT_MODEL_VERSION = v6           ZT_TRIAGE_UI = 1
ZT_WARMUP_EXCLUDE = 2           ZT_PKI_CRL = certs/crl.pem
ZT_ALERT_POLICY = consensus     GATEWAY_CA = certs/ca-chain.crt
ZT_ALERT_CHANNELS = webhook     GATEWAY_CERT = certs/gateway.crt
ZT_TRIAGE_BAND = 0.0:0.20       GATEWAY_KEY = certs/gateway.key
ZT_TRIAGE_PERSIST = 1           ZT_WINDOW_ALERT = 10:3
ZT_WINDOW_ALERT_LONG = 100:8    ZT_WARMUP_ALERT = 3
```

`ready: True`, degraded exactly **3** (root of trust, alert delivery, PKI trust
anchor). v6 md5 `9379447d` (h5) / `764bee4e` (tflite), v5 `ed267812`. Suite
**1106 passed + 1 known wall-clock red that passes alone** — state it that way,
never as a bare "1107/0", or the next reader will mistake the red for a
regression.

The 8 unset flags have a decision table of their own: **section B4.**

---

## 3. What P4.13 established that bears on this session

* **`ZT_DESPECKLE` stays held, for a measured reason** — no help at any k (k=3
  94.33%, k=5 93.67%, k=7 92.33%, off 92.33%). Do not arm it "for robustness".
* **`FUTURE_WORK.md` §4.9 is OPEN and RETRAIN-GATED** — a benign training family
  (`ben_bursts` at the device clock period, duty 0.50) is false-alarmed at
  **92.33%**, dominant UNKNOWN, against a 0.75% control. **If P5's FP rate lands
  far above the 0.645% precedent, this is the first hypothesis** — but it is only
  diagnosable if Gate 1.5 adds the per-window persistence in B6. Diagnose it; do
  not attempt to fix it.
* The external audit's other findings are refuted or already closed
  (`AUDIT_G6_RESPONSE.md`). **Do not re-open them.** The v7 NO-GO stands.

---

## B0. READ THIS FIRST — Gate 2 cannot run without hardware

**P5 (`live_traffic_run.py`) is the CONSUMER half of a two-process loop. It
cannot run alone.** It requires, concurrently:

* the **Nexys A7-50T attached over JTAG**, serial `210292B578F2A`;
* **Vivado** running `vlsi/syn/vivado/v84_ila_livetraffic.tcl` in batch (Vivado
  verified present at `F:\2025.2\Vivado\bin\vivado`);
* **a human pressing BTNU once per arm.** One press = 2048 encryptions =
  711.6 ms, then the FSM is terminal (`S_DONE`,
  `vlsi/rtl/top/v84_fpga_top.sv:317`). There is no wire.

**Board attachment right now is UNVERIFIED.** If the board is not attached,
**STOP after Gate 1.5 and report.** Do not synthesise a substitute cohort and
call it live traffic — that is a category error this project has already refused
once. The fallback is B7.

**Never use CPU-RESET to start a campaign — BTNU only.** A reset aborts the
campaign and still reads back "clean" with zero encryptions (0/8 vs 4/8).
Validate every capture by **strobe count**, never by a status string.

---

## B1. Pre-flight — run BEFORE touching anything

Record every output. **If any disagrees with the expected value, STOP and report
before arming anything.**

```bash
# 1. Deployed artefact integrity. Expect exactly these three.
md5sum models/trained/zerotrust_ai_v6.h5      # 9379447d2f3aad9d366f64db994389df
md5sum models/trained/zerotrust_ai_v6.tflite  # 764bee4e271d76384965df242c65b5b2
md5sum models/trained/zerotrust_ai_v5.h5      # ed267812f9e67ba38bb8923175a4759e

# 2. Working tree must be clean where it matters.
git status --porcelain models/trained certs    # expect NO output
git log --oneline -1                           # expect 61d276a or later
```

```powershell
# 3. The flag inventory, driven off the code's own tuple — never a hand-typed list.
$F = python -c "from core.config.settings import ALL_DEPLOYMENT_FLAGS as F; print('\n'.join(F))"
$hive = Get-ItemProperty -Path 'HKCU:\Environment'
$live = 0
foreach ($n in $F) {
  $v = $hive.$n
  if ($null -ne $v -and "$v" -ne "") { $live++; "LIVE   $n = $v" } else { "unset  $n" }
}
"LIVE COUNT FROM HIVE: $live of $($F.Count)"
```

**Expected: 14 of 22 live.** A different count means something changed outside
this plan — STOP and reconcile first.

```bash
# 4. Canonical readiness read — the one CI uses. Record the EXIT CODE, not just text.
python -m gateway --check; echo "exit=$?"
```

Expected: `ready: True`, `degraded` exactly **3**, exit 0. It exits non-zero on
`ready: false` (`gateway/startup.py:140`).

```bash
# 5. PKI horizon. NOTE THE PATH — deployment/scripts, NOT models/robustness.
python deployment/scripts/pki_lifecycle.py --check; echo "exit=$?"
```

Reachable exit codes under `--check` are **0, 1, 2 only** — exit 3 requires
`--renew`, because `report["renewals"]` is unpopulated under `--check`
(`deployment/scripts/pki_lifecycle.py:260-266`). `0` = nothing inside its
threshold · `1` = a human is needed (unparseable, expired, or a CA inside the
window — renewing a CA is a fleet event with no safe automated tool) · `2` =
renewable work is due.

As of 2026-09-05: leaves to 2026-12-03, CRL to **2026-10-04**. The CRL is the
near one; if exit is 2 because of it, that is expected and `reissue_crl.sh` is
the safe tool. **Only `reissue_crl.sh` and `reissue_leaf.sh` are safe —
`gen_pki.sh` regenerates the ROOT and is pinned unreachable.**

---

## B2. Gate 1 — inputs from the user

Ask for all three at once. Do not guess any; a missing one closes its item as
documented, which is a valid outcome.

```
Webhook URL      : [paste, or "none yet"]
PKCS#11 dll path : [paste, or "no token"]
CA chain + leaf  : [paste, or "no CA"]
```

| Input | Cost | Closes | Changes what P5 measures? |
|---|---|---|---|
| **Webhook URL** | free, ~5 min | `alert delivery` | **YES — the only one** |
| PKCS#11 token | ~EUR 79 | `root of trust` | no |
| Real CA | account/subscription | `PKI trust anchor` + unlocks `ZT_PKI_STRICT` | no (transport-path caveat in §1) |

**If the user supplies nothing:** Gate 1 still runs. Record all three as
deliberately-unarmed with their reasons, complete Gate 1.5, and stop.

---

## B3. Gate 1 — arming, step by step

### Step 1 — probe the webhook BEFORE `setx`, never after

```bash
python tools/preflight.py --probe-webhook "https://hooks.example/YOUR/URL"; echo "exit=$?"
```

Exit **0 = 2xx receipted** (`tools/preflight.py:242`). `parse_webhook_url`
checks scheme and host only, so a well-formed URL that has never answered
anything passes syntax and fails this. The payload is marked `_ztiot_probe` so a
relay can tell it from a page.

**STOP CONDITIONS:**

* **Exit 1** → do **not** `setx`. Report `status`, `error` and `latency_ms`
  verbatim and ask for a working URL. An armed dead endpoint costs the serving
  loop **2234 ms per detection** *and* removes the readiness entry — quieter
  without being better.
* **A latency warning above 1000 ms** → report and ask before arming. Dispatch
  is **synchronous**; a slow pager throttles the serving loop up to
  `WEBHOOK_TIMEOUT_S = 3.0` per detection.
* **A `127.0.0.1`/`localhost` URL** → refuse to promote it whatever the probe
  says. It is dead whenever the receiver is not running. Settled, not a
  judgement call.

### Step 2 — arm it

```powershell
setx ZT_ALERT_WEBHOOK_URL "https://hooks.example/YOUR/URL"
```

`ZT_ALERT_CHANNELS=webhook` is **already live — do not touch it.** ON is two
variables; one is already done. Either alone delivers nothing while looking
armed (P3 break A).

### Step 3 — new shell, verify from the hive

`setx` does not touch the current process. **Open a new shell**, then:

```powershell
(Get-ItemProperty -Path 'HKCU:\Environment').ZT_ALERT_WEBHOOK_URL
```

Never verify from `$env:` in the shell that ran `setx`.

### Step 4 — the positive control the first draft lacked

Both must hold **in the new shell**. Either alone is insufficient.

```bash
python tools/preflight.py --probe-webhook "<the armed URL>"; echo "probe_exit=$?"   # must be 0
python -m gateway --check; echo "exit=$?"                                          # entry must be GONE
```

**Why both:** `alert_webhook_armed` is computed **from the URL alone**
(`gateway/startup.py:352,364`), so the `alert delivery` entry disappears whether
or not the destination works. **Entry gone + probe exit 1 is the F12 failure
mode, not a success.** Roll back with `setx ZT_ALERT_WEBHOOK_URL ""` and report.

Expected on success: 15 flags live, degraded 3 → **2**.

### Step 5 — HSM, only if a token arrived

```bash
pip install -r requirements-hsm.txt
python tools/preflight.py --probe-hsm; echo "exit=$?"
```

Read the verdict **before** arming. The probe names which of five stages blocked
(`package`, `lib_path`, `lib_load`, `slots`, `token_label`) and **never logs
in**, so it cannot decrement the token's PIN retry counter. Only on USABLE:

```powershell
setx ZT_HSM_PKCS11_LIB "<the vendor .dll>"
setx ZT_HSM_BACKEND pkcs11
```

**STOP CONDITION:** arming before USABLE gives a fail-closed gateway,
`ready: false`, and 1 failed + 25 errors in the targeted suite. **Those 25 are
correct — do not relax them.** Also not automatable: keys must be generated **on
the token**, and every certificate issued against a `sim`-era key must be
revoked. Migration is re-keying, not copying.

### Step 6 — PKI, only if a real CA arrived

All four in one act, or none:

```powershell
setx GATEWAY_CA   "<chain from the real CA>"
setx GATEWAY_CERT "<leaf signed by it>"
setx GATEWAY_KEY  "<its key>"
setx ZT_PKI_STRICT 1
```

Strict mode **refuses the dev root by marker**, so there is no valid arm with one
set and not the other. Then prove it with the existing positive control: a
revoked leaf must be rejected, an unrevoked one must connect, and it must connect
again with checking off.

---

## B4. Decision table — every currently-unset flag

| Flag | Decision | Trigger that would change it |
|---|---|---|
| `ZT_ALERT_WEBHOOK_URL` | **ARM** on a 2xx probe | user supplies a URL; probe exit 0 |
| `ZT_HSM_PKCS11_LIB` | BLOCKED | token purchased **and** `--probe-hsm` says USABLE |
| `ZT_HSM_BACKEND` | BLOCKED | same act as above, never alone |
| `ZT_PKI_STRICT` | BLOCKED | a real CA chain exists; promotes with `GATEWAY_*` or not at all |
| `ZT_READY_STRICT` | **HOLD** | only once the degraded list is empty; today it forces `ready: false` |
| `ZT_BOARD_SERIAL` | **DO NOT `setx`** | P5 arms it **in-process** (`live_traffic_run.py:183`); a global arm takes the D6 registry resolution out from under test |
| `ZT_RAW_FRONTEND` | **DO NOT ARM — it BREAKS P5** | `arm_front_end()` asserts it is unset (`live_traffic_run.py:180`): an explicit path beats the registry and removes the source under test. The correct configuration is `ZT_BOARD_SERIAL` via `config/boards.yaml` |
| `ZT_DESPECKLE` | **HOLD** | held on a P4.13 measurement (no help at any k). Do not arm "for robustness" |

**Do not arm everything.** ALL_ON is a measured-broken configuration
(`ready: false`, benign 0/24). A flag held with a read reason stays held.

---

## B5. Gate 1 sign-off — then STOP for the user

- [ ] Every flag and value **read from the hive**, driven off
      `ALL_DEPLOYMENT_FLAGS` (22), so the record matches `live_traffic_run.py:768`.
- [ ] `python -m gateway --check` output **and exit code**; the `degraded` list
      with a reason for each survivor.
- [ ] Webhook: probe exit code **after** arming, in the new shell, alongside the
      entry state. **Both, or it is not evidence.**
- [ ] `python deployment/scripts/pki_lifecycle.py --check` exit code (0/1/2).
- [ ] The three md5s re-checked. **If any moved, STOP and report.**
- [ ] `git status --porcelain models/trained certs` still empty.
- [ ] Explicit list of what stayed unarmed **and why**, so P5's artefact can say
      it is as-deployed *modulo* exactly those.

**Artefact:** `models/robustness/reports/gate1_frozen_config.json`.
**Never commit:** the webhook URL, any key, any certificate, any capture. The
URL lives in the registry hive and nowhere else.

---

## B6. Gate 1.5 — reconcile the P5 harness with the promoted configuration

**Mandatory, and not optional cleanup. P5 cannot run until it is done.** Two
assertions encode a premise — "nothing promoted" — that the P4 batch made false.
Both were verified in the tree on 2026-09-05:

1. **`live_traffic_run.py:719-720`** — `assert not os.environ.get(k)` for
   `ZT_TRIAGE_BAND` and `ZT_TRIAGE_PERSIST`. Both are live (`0.0:0.20`, `1`), so
   any new shell inherits them and **P5 raises `AssertionError` before serving
   one window.**
2. **`live_traffic_run.py:262-263`** — `--alert-webhook` sets
   `os.environ["ZT_ALERT_WEBHOOK_URL"] = rx.url` (an in-process
   `AlertReceiver`) and then asserts the live alerter carries *that* URL
   (line 281). **A real pager armed in Gate 1 would never be contacted** — which
   defeats the entire purpose of this session.

**What to do, and what NOT to do:**

* **Do not delete the assertions.** They caught real silent failures. Update them
  to assert the **deployed** values, and re-derive every docstring conclusion
  that rested on the old premise — specifically `live_traffic_run.py:58-64`,
  which concludes `decision` is "block iff `is_attack`" and the triage queue is
  "EXPECTED TO BE EMPTY". With the band and persist now live, **both claims must
  be re-established or withdrawn.** An empty queue confirms nothing unless the
  band was actually carried in; otherwise it is the `enqueue()`-with-no-producer
  defect again.
* **Add a third alert mode**, e.g. `--alert-webhook-from-hive`: keep the hive
  URL, assert the **live** alerter carries **it** (not a harness-local copy), and
  count receipts at the destination end only. Keep all three P3 mitigations
  intact — both variables or nothing, the live alerter asserted, counted at both
  ends.
* **Add per-window persistence for §4.9.** No raw arrays are persisted today, so
  a high FP rate could not be diagnosed without 25 more BTNU presses. Persist the
  raw windows plus, per window, `(period_estimate, duty_estimate,
  even_odd_harmonic_ratio)`. That makes the §4.9 hypothesis falsifiable from the
  artefact alone.
* **Retune no threshold, band or rung, and relax no test** while doing any of it.

**Sign-off:** run the suite **ALONE** (`python -m pytest tests/ -q`). Baseline is
**1106 passed + 1 known wall-clock red** (`test_handle_attack_dispatch`; the
other two wall-clock tests are `test_single_latency_under_target`). **A red is
guilty until READ** — re-run it alone before calling it a flake; it passed in
0.08 s alone on 2026-09-05. Do not relax any of the three.

**This is where the session should end if scope is tight.** Gate 1 + Gate 1.5 is
already a full item under the one-item-per-session rule; P5 belongs in its own.

---

## B7. Gate 2 — P5, and its fallback

**Prerequisite: B0 satisfied — board attached, Vivado producer running, operator
available for BTNU.** If not, stop and report. The fallback is not a substitute
run; it is this statement:

> Gate 1 and Gate 1.5 are closed, the configuration is frozen and recorded, and
> P5 is **blocked on hardware availability** — not on work. Here is the frozen
> config, and here is what P5 will measure the moment the board is attached.

When the board is available:

```bash
python models/robustness/live_traffic_run.py --follow --alert-webhook-from-hive \
    --alert-receipts models/robustness/reports/live_traffic_receipts.jsonl
```

Carry **the exact frozen flag set** into the run. A run that does not know which
configuration it measured is the defect.

**Arms this run needs — name each in the artefact:**

| Arm | Expectation | Why it exists |
|---|---|---|
| **REAL benign captures** | FP near the 0.645% precedent | the measurement |
| **Positive control** | pages | **force `window_alert`, NEVER `is_attack`** |
| **Negative control** | 0 dispatched, 0 delivered | proves a zero is possible |
| **Control FOR the negative control** | pages | same traces unforged; without it a zero may just mean an inert input |
| **Dead-endpoint arm** | reported, not raised | the arm whose absence made §4.8's 0/183 look like a pass |

**Why `window_alert` and not `is_attack`:** `ZT_ALERT_POLICY=consensus` is
promoted and `should_dispatch` returns `bool(window_alert)` **alone**. P3's
positive control forces `is_attack` and is **inert on this host** — measured 1
detection, 0 alerts.

**Reporting rules:** `alerts` beside `alerts_withheld`; **per-window arrays,
never reductions**; per-trace **and** 10:3-consensus numbers; a benign control on
every vector; **label SYNTHETIC vs REAL** on every number; report what failed
too. Fewer pages than P4.6 is the **expected, deliberate** result of consensus,
not a regression.

**If the FP rate lands far above 0.645%:** test `FUTURE_WORK.md` §4.9 first, from
the per-window triples added in B6 — near-clock-period benign activity at duty
≈ 0.5 measured **92.33% flagged, dominant UNKNOWN** against a 0.75% control. A
known mechanism with a measured signature, not a new mystery. **It is
retrain-gated: diagnose it, do not attempt to fix it.**

**What to say about the result.** If the destination is a real pager, this is the
first run in this project where a detection reaches a **person** — say so, and
say plainly that key custody and the trust anchor were still the emulated and dev
ones.

---

## B8. Standing constraints — non-negotiable

* **Never run `train_model_v5.py` in any form.** `--stage calib|adv` clobbers 6
  deployed artefacts; `--stage clean` clobbers the deployed v5. Guard any
  driver-script contact with a backup and an `EXIT` trap, and **never pair a
  trailing `&` with `run_in_background`** — it kills the trap silently.
* **Never fp16 the v6 aux gate.**
* **Retune no threshold, band or rung. Relax no test.** No eval-generator edits,
  no metric redefinition. Amendments only with the user's explicit acceptance,
  labelled as such.
* Modify nothing under `models/trained/` outside a deliberate, reported
  promotion. **If any deployed md5 moves, STOP and report.**
* **Never delete `zerotrust_ai_v1.h5`** — it is the rollback and
  `verify_phase12_FINAL.py:68` hardcodes it.
* **A zero needs a positive control. A red is guilty until READ.**
* **Run the suite ALONE.** Three documented wall-clock tests flake under
  concurrent load and pass alone.
* **Do not run the full suite with a production pager armed** — it POSTs about 2
  real alerts to whatever is armed.
* **Commit no key, no certificate, no capture.**
* **`ZT_PKI_CRL` is a PATH, not a boolean.** `=1` kills TLS entirely.
* **Deployment is BATCHED** — "done, not promoted" is the intended terminal
  state. The webhook is the one explicit, user-requested exception.
* **One backlog item per session.** Split rather than spill.
* Prose files: use the Write/Edit tools, not bash heredocs (they break on
  apostrophes here), and `git commit -F <file>` for long messages.
  **`Set-Content` mojibakes the repo Markdown** — pass UTF-8 explicitly.

---

## B9. Do NOT re-open

* The external audit's Issues **1, 4, 5, 6** (refuted by measurement), **7**
  (this project's own NV-4, measured without the live `ZT_WARMUP_ALERT`
  mitigation), **8** and **9** (already closed). See `AUDIT_G6_RESPONSE.md`.
* **The v7 programme.** NO-GO 2026-08-08, reconfirmed by P4.13 — the audit's two
  loudest gates (Issue 2's ≤0.5% benign FP and Issue 3's ≥90% recall) are the
  **same waveform** and cannot both be satisfied.
* **`ZT_DESPECKLE`.** Held on a measurement.
* **`ZT_WARMUP_EXCLUDE=2`.** A promoted flag; removing it on an audit's say-so
  would be a retune against measured evidence.
* Anything ticked in the live order in `current_state.md`.

---

## B10. After P5

P6 (ESP32) is next in the live order. **Do not start it in the same session.**

---

## R. THE REVIEW THAT PRODUCED THIS PLAN

An independent reviewer read the first draft against the harness. **Four
blockers; all four verified in the tree before this rewrite.** Kept in full
because the reasoning matters more than the fix.

1. **[BLOCKER] P5 crashes immediately — two promoted flags violate its own
   assertions.** `live_traffic_run.py:719-720` hard-asserts `ZT_TRIAGE_BAND` and
   `ZT_TRIAGE_PERSIST` are unset; both are live since the P4 batch. The assertion
   encodes a stale premise, and the docstring conclusions resting on it
   (`:58-64`) must be re-derived, not carried forward. → B6.
2. **[BLOCKER] `--alert-webhook` silently replaces the real pager with a
   localhost receiver.** `:262-263` overwrites `ZT_ALERT_WEBHOOK_URL` with an
   in-process receiver, then `:281` asserts the live alerter carries *that* URL.
   Running it after Gate 1 means the real destination is never contacted. Running
   without it leaves `alert_arm` reporting `armed: False, reaches: "NOBODY"`
   (`:731-734`), which is now false. → the third mode in B6.
3. **[BLOCKER] Gate 2 is not executable without the board and a human.**
   `live_traffic_run.py` is only the consumer; the producer is
   `v84_ila_livetraffic.tcl`, which asks for a BTNU press per arm. The first
   draft presented Gate 2 as runnable on demand. → B0 and B7.
4. **[BLOCKER] The first draft's "one real decision" was actively harmful.**
   `arm_front_end()` (`:180`) asserts `ZT_RAW_FRONTEND` stays unset; arming it
   crashes P5. The harness arms `ZT_BOARD_SERIAL` in-process instead, precisely
   so `config/boards.yaml` and the D6 resolution order stay under test. That
   third option is the correct one and the draft missed it. → B4.
5. **[IMPORTANT] Wrong `pki_lifecycle` path**, and **exit 3 is unreachable under
   `--check`** (`report["renewals"]` is only populated under `--renew`). → B1.
6. **[IMPORTANT] Gate 1 had no positive control — the F12 failure mode by
   construction.** "The entry disappeared" is not evidence of delivery, because
   `alert_webhook_armed` is URL-only. → B3 step 4.
7. **[IMPORTANT] §4.9 was not diagnosable from the P5 artefact.** No raw
   per-window persistence exists, so a high FP rate would need 25 more BTNU
   presses to investigate. → B6.
8. **[IMPORTANT] The freeze list must be driven off `ALL_DEPLOYMENT_FLAGS`**, or
   Gate 1 and P5 produce two records that disagree and F1 re-opens on any flag
   left out. → B1, B5.
9. **[MINOR] `python -m gateway --check` is the canonical readiness read** — real
   (`gateway/__main__.py:39`, default action `:171`), used by CI, exits non-zero
   on `ready: false`. Use it and record the exit code. → B1.
10. **[MINOR] "1107/0" compresses two facts** and invites a future reader to
    mistake the known red for a regression. → §2.
11. **[MINOR] Scope creep: this is three items, not one.** Gate 1 + the forced
    harness reconciliation + P5. → split at B6.
12. **[MINOR] F9's "all four `MonitoringPipeline` arguments" were never named** —
    unactionable as written. Name them or point at the `build_pipeline()` call
    site.

**Reviewer's bottom line, kept verbatim in substance:** the plan was *not* safe
to execute as written and Gate 2 would have failed in the first second. Gate 1's
arming logic and traps were sound, but four blockers sat between it and a working
P5 — and none of them is discoverable by reading the plan alone; all four needed
the harness read alongside it.

**Two judgements the reviewer returned:**

* **HSM:** verified nowhere on P5's path. **CA:** the first draft was overstated
  — the anchor *is* in the transport path the dashboard arm posts to. Conclusion
  unchanged, reason corrected (§1). **Unverified:** whether P5's in-process
  server negotiates TLS or plain HTTP. Resolve that before repeating the claim.
* **`ZT_RAW_FRONTEND`:** framed wrongly as arm-vs-leave-off; both branches are
  wrong. The third option is the harness's own — `ZT_BOARD_SERIAL` via the
  registry.

---

## THE KICKOFF PROMPT

> Execute `NEXT_SESSION_WEBHOOK_LIVE_PLAN.md` (committed). Read section R first
> and tell me which findings you are adopting and which you are not, with
> reasons. Then: B1 pre-flight, B2 ask me for the three inputs, B3 arm what is
> armable probing before every `setx`, and stop at the B5 sign-off with the
> frozen configuration reported. Then B6 — reconcile the P5 harness, because two
> promoted flags currently make P5 crash on an assertion. **Stop there and show
> me B5 and B6 before you touch Gate 2**, and tell me plainly whether the board
> is attached, because P5 cannot run without it and a human on BTNU.

# P4.6 PLAN — CLOSE THE FOUR OPEN FINDINGS, AND RE-VERIFY P4.5 IN FULL

**Committed BEFORE any code is written.** Inserted by the user 2026-08-11 between P4.5 and P5,
exactly as P4.5 was inserted between P4 and P5 and P2b between P2 and P3. The tracker rows in
`FUTURE_WORK.md` and `current_state.md` were added first, so the order stays the record.

**P5 — the final live-traffic run — happens in its own fresh session, and only after this
session reports every finding CLOSED or explicitly, deliberately ACCEPTED by the user.**

---

## 1. THE ONE IDEA

P4.5 raised nine findings. Five are fixed (F1, F2, F4, F6, F9) — **they are not re-opened and
not "improved".** Four are open, and every one of them is the same shape:

> **a place where the system SAYS something that is not true of itself.**

- **F3** — a guard says it reproduces the deployed configuration, and asserts the opposite of it.
- **F5** — the repo says nothing about the four classes of artefact without which it cannot run.
- **F7** — a readiness check says `ready: true` while naming, in its own output, a dead channel.
- **F8** — a certificate says it is valid, and will stop saying so on a date nobody has booked.

That is the axis every serious defect in this project has lived on — §4.8's `enqueue()`, P3's
break C, F9's self-built alerter, the inert `ZT_WARMUP_EXCLUDE`. **So the deliverable is fixed
honesty, not fixed appearance.** A fix that makes the output *look* right without making the
system *know* the truth is the defect wearing a different coat.

---

## 2. PART A — THE FOUR FIXES, EACH WITH ITS DESIGN DECIDED HERE

### 2.1 F3 — `alert_chain_run.py` aborts on the host it certifies

**The defect.** Line 278 asserts `ZT_WARMUP_EXCLUDE` (and three other flags) are unset "to
reproduce the DEPLOYED configuration". P4 promoted `ZT_WARMUP_EXCLUDE=2`, so the assertion now
encodes the **opposite** of the deployed state and the script raises on the deployed host. The
workaround used at P4.5 — scrub the env, pass `--warmup-exclude 2` — makes the run's own output
record `"promoted": false`, which is **false**.

**The fix, decided:** READ and RECORD, never assert a hardcoded expectation.

- `promoted` comes from a **fresh registry-hive read** (User then Machine, via `winreg`) — not
  from `os.environ`. The `setx`/process trap has already fired once: last session the flag read
  `user=[2]` and `proc=[]` at the same instant.
- A **separate** `in_effect` field comes from `os.environ` — what actually governs *this* run.
  **Two labelled values, not one ambiguous read.** The original defect was a hardcoded `false`;
  replacing it with a single reading would be the same class of error.
- The arm stays an **explicit `--warmup-exclude` argument**, and the output is labelled with the
  arm it ran under. The `is_evidenced()` refusal is **untouched** — scoring a variant on the
  corpus that selected it is still forbidden.
- The other three flags (`ZT_TRIAGE_BAND`, `ZT_TRIAGE_PERSIST`, `ZT_ALERT_POLICY`) become
  read-and-record on the same pattern, so the script never aborts on a **future** promotion
  either. Their held state is recorded as evidence rather than assumed as a precondition.

**The guard's intent is preserved, not deleted:** a run that does not know which arm it measured
is the defect, so the arm is now *reported* rather than *presumed*.

**Pre-registered closure:** the fixed script runs on the deployed host **un-scrubbed** and
reproduces P3's committed arm — **detections 2 → created 2 → past dedup 1 → dispatched 1 →
received + 2xx receipted 1, delivery failures 0** — with `warmup_exclude.promoted = "2"`,
`in_effect = "2"`, `arm = 2`.

### 2.2 F5 — cold start: a fresh checkout cannot run the live path, and nothing says so

**Not committed, under any circumstances: private keys, certificates, or the 94 REAL captures.**
The captures are IRREPLACEABLE — they cost board time — and this session touches them **read
only**.

**The fix, decided:** a **machine-readable manifest** consumed by a **preflight**, so the list
and the check cannot drift apart.

- `deployment/live_path_manifest.yaml` — one entry per non-repo artefact: `id`, `path`, `what it
  is`, `where it comes from`, `how to regenerate it`, and `class: REGENERABLE | IRREPLACEABLE`,
  plus `required_for` (which capability dies without it).
- `tools/preflight.py` — reads the manifest, checks each artefact, and **fails loudly naming
  every missing artefact and its regeneration command**, instead of failing obscurely three
  layers down. Exit 0 when complete, non-zero when not.
- The four registry values are manifest entries too, checked by a **fresh hive read**.

**The proof, and it is not optional.** A preflight that has never returned a failure is §4.8's
`enqueue()` again. It is run against a **scratch root with one artefact deliberately absent**
(via a `--root` override) — **never by moving the real certs or captures**. Pre-registered:
**exit non-zero, and the missing artefact named in the output by id and by regeneration command.**

Manifest entries known now, to be completed by inspection:

| artefact | class |
|---|---|
| `certs/{ca,intermediate,gateway,device_00N}.{crt,key}`, `ca-chain.crt`, `crl.pem` | REGENERABLE — `deployment/scripts/gen_pki.sh` |
| `gateway/db/ztiot_dev.sqlite` | REGENERABLE — `python -m gateway.db.migrate` |
| `vlsi/reports/p2_fp_runs/` — the 94 REAL captures + `timing.csv` | **IRREPLACEABLE** — a fresh board campaign, 96 BTNU presses |
| `ZT_MODEL_VERSION` / `ZT_WINDOW_ALERT` / `ZT_TRIAGE_UI` / `ZT_WARMUP_EXCLUDE` | REGENERABLE — four `setx` + a new logon |
| board `210292B578F2A` on JTAG | **IRREPLACEABLE** — hardware, P5 only |

### 2.3 F7 — readiness reports the dead channel but does not gate on it

**The constraint that decides the design, from the brief:** on THIS host the webhook is
**deliberately held** (P4) and the HSM is **deliberately emulated**. So `ready` **must not start
returning false here** — breaking the deployed configuration to fix a reporting bug is the wrong
trade and is not this session's authorisation.

**The fix, decided:**

- `readiness_report()` gains a **`degraded`** list. Each entry is
  `{capability, why, detail}` — naming the capability and why it is degraded, not a bare string.
  Known entries on this host: **alert delivery** (webhook unarmed → pages reach nobody),
  **root of trust** (HSM software-emulated), **PKI anchor** (development root).
- **`ready` is computed exactly as it is today by default.** The degraded list is *additional
  output*, not a new input to the verdict.
- Hard gating happens **only under an opt-in strict mode**, `ZT_READY_STRICT=1`, which is
  **unset on this host and stays unset**. Under strict mode a non-empty `degraded` makes `ready`
  false and `--check` exit non-zero.

**"Byte-identical" is read precisely, because it cannot mean the JSON bytes** — the degraded list
is itself an addition to the output. It means: **the `ready` verdict, the `--check` exit code,
and the gating behaviour are unchanged on this host by default.** Pinned in **both** directions:
a test that `ready: true` survives a non-empty `degraded` with strict off, and a test that strict
mode flips it.

**Stated for P5 in the result doc: read the DEGRADED LIST, not the ready boolean.**

### 2.4 F8 — the gateway leaf expires 2026-11-06

**Measured this session, before any change:** gateway leaf `notAfter = Nov 6 06:01:22 2026 GMT`,
SHA-256 `71:AC:CF:D4:…:C4:87`. Root CA good to 2036, intermediate to 2031.

**The fix, decided: re-issue the GATEWAY LEAF ONLY, from the EXISTING dev CA.** Running
`gen_pki.sh` wholesale would mint a **new root**, which contradicts the brief's own words ("from
the existing dev CA") and would invalidate every locally enrolled device and the trust anchor
itself. `intermediate.key` is on disk, so the leaf is re-issued by `gen_pki.sh`'s `issue_leaf`
logic, extracted for the gateway alone:

- signed by the **existing** intermediate, **90 days**, `nameConstraints` already correct;
- the D4 SAN set **verbatim and complete**:
  `DNS:gateway.ztiot.local,DNS:localhost,IP:127.0.0.1` — **dropping `DNS:localhost` silently
  re-opens the defect D4 closed** and is the one mistake this step can make;
- `gateway.crt` / `gateway.key` **backed up first**, **both fingerprints recorded** in the result;
- verified against `ca-chain.crt` with `openssl verify` before anything else is believed.

**Checked before touching anything:** the repo was grepped for a pinned gateway
fingerprint/thumbprint — **there is none**, so no pin breaks. Tests reach the real `certs/` only
via `tests/integration/{benchmark,test_e2e}.py`; everything else builds a synthetic PKI through
`tests/pki_factory.py`.

**Proving the 30-day warning fires — constructed, not assumed.** A **synthetic** short-lived
certificate is generated in scratch and `check_pki()` is pointed at it, showing `ok: true` **with
a `warning`** field, and an expired one showing `ok: false`. **`PKI_EXPIRY_WARN_DAYS` is NOT
touched** — moving it is precisely the re-tune the gates forbid.

**And the result doc states plainly what happens on the day it expires**, so the next expiry is a
calendar item rather than a surprise.

### 2.5 A finding this session already has in hand, and does NOT silently act on

**The three device leaves expire on the SAME DAY, 2026-11-06** — and `check_pki()` loads only the
**anchor** and the **gateway leaf**, so their expiry is **invisible to the instrument that exists
to catch exactly this**. F8's brief names the gateway leaf only. This is recorded as a **new
finding** with its date and the `check_pki()` blindness, and "re-issue the device leaves too, and
should `check_pki()` see them?" goes into the **GO/NO-GO questions**. It is not quietly done.

---

## 3. PART B — RE-RUN THE P4.5 VERIFICATION, IN FULL

Fixing is half the session. The other half is proving nothing is still open **and** that the
fixes did not break the five things P4.5 already proved.

### 3.1 The dress rehearsal — PRE-REGISTERED, and a miss is a finding, not a rounding

Same entry point P5 will use, `models/robustness/live_traffic_run.py`, over the 94 REAL captures,
an **ABSOLUTE** `--runs-dir`, through the **production** resolvers, with **`--alert-webhook`**
armed.

| quantity | pre-registered |
|---|---|
| `capture_boundaries_signalled` | **94** — **0 IS THE SINGLE WORST OUTCOME**, it means the warm-up exclusion went INERT |
| windows blinded / boundaries / withheld | **188 / 94 / 12** |
| captures served | **94** |
| windows served | **2914** |
| windows adjudicated | **2726** |
| benign false positives | **2** |
| `benign_fp_rate` (adjudicated) | **2 / 2726 = 0.000734** |
| raw classes | **NO_ATTACK 2900 · DPA 12 · FAULT 2** |
| margin minimum | **0.125333** |
| alert chain | **2 → 2 → 1 → 1 → delivered 1**, receipted 2xx, received 1, **agreeing at both ends** |
| `deployed_flags` | **EIGHTEEN** states |
| `window_alerts_10_3` | **0** (control required) |
| `quarantine_decisions` | **0** (control required) |
| `auth_carry.remints` | **0** |
| dashboard payloads | **4 × 200** |
| inadmissible captures | **0** |

`e2e_capture_to_verdict_ms` remains **meaningless on a replayed corpus** (~8 × 10⁷ ms, epoch
arithmetic against months-old producer timestamps) and is **NOT diffed**. Page counts remain a
**LOWER BOUND** — 2914 windows in ~35 s against a 60 s time-keyed dedup — and the dedup window is
**not touched**.

### 3.2 The ledger, the findings, the controls, the cold start

2. **Re-walk the 14-row ledger** (`P45_RESULT.md` §1). Every EXERCISED cell must **still** be a
   runtime counter from the live path — never a green test, never a harness-local copy.
3. **Re-check all nine findings F1–F9, each with a number**, CLOSED or OPEN. **F4 is a recorded
   FACT, not a defect** — the 10:3 rung is armed by `MonitoringPipeline`, not by the engine.
   Confirm it still holds; **change nothing**.
4. **A positive control for every zero.** The three reusable ones: the 10:3 rung fires on the 3rd
   attack in a 10-deque (**drive the PIPELINE, not the engine** — F4); the v6 aux gate routes
   **24/24** UNKNOWN at AM-CPA depth 0.30 vs **0/24** at 0.00; the quarantine producer emits
   **19/200** with `ZT_TRIAGE_BAND=0.0:0.2` (**format is `<conf_lo>:<margin_lo>`, NOT a bare
   float**).
5. **Cold start again**, now that F5 is fixed: fresh interpreter, environment sourced from the
   registry hive, the new preflight run, and an **explicit answer on what a fresh checkout still
   lacks**.

---

## 4. GATES — all must hold, and a miss is REPORTED, never engineered away

| G | gate |
|---|---|
| G1 | `P46_PLAN.md` committed **BEFORE any code**, expectations pre-registered |
| G2 | **F3 CLOSED** — the script runs **un-scrubbed on the deployed host** and records `promoted` from the hive and `in_effect` from the process, each labelled |
| G3 | **F5 CLOSED** — manifest committed, preflight committed, and the preflight **PROVED to fail** against a deliberately-missing artefact, naming it. **No key, cert or capture committed** |
| G4 | **F7 CLOSED** — `degraded` list present and populated; **`ready` and the exit code unchanged by default on this host**, pinned in both directions; strict mode opt-in and unset |
| G5 | **F8 CLOSED** — leaf re-issued from the existing CA, both fingerprints recorded, `openssl verify` passes, `check_pki()` reports the new `not_after`, and the 30-day warning **PROVED to fire** by construction |
| G6 | the dress rehearsal reproduces **every** §3.1 number exactly |
| G7 | the 14-row ledger re-walked; every EXERCISED cell still a runtime counter |
| G8 | **F1–F9 each re-checked with a number**, CLOSED or OPEN |
| G9 | a positive control, or an explicit label, for **every** zero |
| G10 | cold start under a hive-sourced environment + the explicit fresh-checkout answer |
| G11 | full suite **ALONE**: **913 + N new passed / 0 failed** under the promoted configuration (N = tests added this session, so the grown count diffs clean instead of reading as drift) |
| G12 | five md5s unchanged (`vlsi/sca/ep2_guard.py`); **0 of 6 drifted** in `models/trained/` against the **COMMITTED GIT BLOBS** |
| G13 | the four live flags **UNDISTURBED**, read **FRESH FROM THE HIVE**: `ZT_MODEL_VERSION=v6`, `ZT_WINDOW_ALERT=10:3`, `ZT_TRIAGE_UI=1`, `ZT_WARMUP_EXCLUDE=2` |
| G14 | **NOTHING PROMOTED.** No new `setx` without asking. `ZT_RAW_FRONTEND` and `ZT_BOARD_SERIAL` are **NEVER** promotable here |
| G15 | **NO bar, band or threshold re-tuned. NO test relaxed.** If a check fails, **THAT IS THE FINDING**, reported with the failure in full |
| G16 | `P46_RESULT.md`, the P4.6 row ticked, the P5 row carrying forward whatever is left open, and a **GO/NO-GO put to the user** |

---

## 5. TRAPS — each of these has cost a session before

- **`Get-Content` / `Set-Content` MOJIBAKE this repo's UTF-8 Markdown** (em-dashes, §, →). Edit
  `FUTURE_WORK.md`, `current_state.md` and every result doc with the **Edit tool ONLY**. Grep for
  mojibake before committing.
- **PowerShell 5.1:** no `&&`, no ternary; a here-string's closing `'@` sits at column 0; long
  commit messages go through `git commit -F <file>`.
- **RUN THE FULL SUITE ALONE.** Three tests are wall-clock and flake under concurrent load:
  `test_single_latency_under_target` (×2) and `test_handle_attack_dispatch` (< 100 ms).
  **A RED IS ATTRIBUTED BEFORE IT IS BELIEVED** — re-run it alone, read it, then call it. The
  breaker count has fallen 8 → 7 → 6 by attribution alone. **A CONTROL IS GUILTY UNTIL READ.**
- **`live_traffic_run.py` OVERWRITES TWO TRACKED ARTEFACTS** —
  `models/robustness/reports/live_traffic_windows.jsonl` and, via default `--out`,
  `live_traffic_run.json`. **Back up and restore byte-identical, verified by md5.**
- **NEVER probe or time through the driver script:** `--stage clean` clobbers the deployed v5 and
  `--stage calib|adv` clobbers six deployed artefacts. If anything must run near them: backup +
  EXIT trap, and **NEVER pair `&` with `run_in_background`** — it kills the trap silently.
- **Pass ALL FOUR `MonitoringPipeline` arguments** (engine, extractor, `alerter=`,
  `alert_channels=`) — that is **F9**, and it produced an alert that was dispatched, went
  nowhere, and recorded no failure.
- **Never fp16 the v6 aux gate.** `census()` does `relative_to(REPO)` — pass **absolute** paths.
- **Label every number SYNTHETIC / HYBRID / REAL.** Never average across provenance.
- **An md5 moves or an artefact drifts → STOP**, change nothing further, report to the user.
- **Anything ambiguous about promotion → ASK.** That decision has always been the user's.
- **PURE WORK:** no board time, no BTNU press, no ILA arm, no capture campaign, no ESP32, no v7,
  no base retrain, no ep2 revival.

---

## 6. STUCK PROTOCOL

- **A check fails →** attribute it before believing it, then **report** it. Do not repair by
  relaxing.
- **A finding cannot be closed without a promotion, a re-tune or a relaxed test →** **DO NOT DO
  IT.** Put it to the user as a question, with the tradeoff **measured on both sides**.
- **An md5 moves or an artefact drifts →** STOP, change nothing further, report.
- **Anything ambiguous about promotion →** ask the user.

---

**Terminal state: the four open findings CLOSED or explicitly accepted, the P4.5 verification
re-run in full, a findings table covering F1–F9 plus anything new, nothing promoted, nothing
relaxed, nothing tuned — and the GO/NO-GO for P5 put to the user. P5 runs in its own fresh
session, with `--alert-webhook`, and only on a go.**

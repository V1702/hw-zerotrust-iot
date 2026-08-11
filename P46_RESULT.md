# P4.6 RESULT — THE FOUR OPEN FINDINGS, CLOSED; P4.5 RE-VERIFIED IN FULL

**Closed 2026-08-11.** Plan `P46_PLAN.md` (`91a775f`), committed **before any code was
written**, with the rehearsal numbers **pre-registered**. Inserted by the user between P4.5 and
P5, exactly as P4.5 was inserted between P4 and P5.

**NOTHING WAS PROMOTED. NO `setx` WAS ISSUED. NO BAR, BAND OR THRESHOLD WAS MOVED. NO TEST WAS
RELAXED.** No board time, no BTNU press, no ILA arm.

**THE HEADLINE: ALL FOUR OPEN FINDINGS ARE CLOSED, AND THE RE-VERIFICATION REPRODUCED EVERY
PRE-REGISTERED NUMBER.** Suite **950 passed / 0 failed ALONE**. Two new findings are raised
(F10, F11), one of which is a **booked failure date for the test suite itself** and is put to the
user as a question rather than acted on.

---

## 1. THE FOUR FIXES

Every one was a place where the system **said something that is not true of itself**. That is the
axis every serious defect in this project has lived on, so each fix changes what the system
*knows*, not what it *displays*.

### F3 — the guard now knows which arm it measured · **CLOSED**

`alert_chain_run.py:278` asserted `ZT_WARMUP_EXCLUDE` was **unset**, in a block whose own comment
said it was there "to reproduce the DEPLOYED configuration". P4 promoted the flag, so the
assertion came to encode the **opposite** of the deployed state and the script raised on the very
host it certifies. The workaround — scrub the variable — made the artefact record
`"promoted": false`, which was **false**.

**Read and record, never assert:**

| piece | what it does |
|---|---|
| `core/config/hive.py` | reads the **PROMOTED** value from the registry hive (Machine then User, User winning — a new logon's own merge order) |
| `flag_state()` | returns `promoted` **and** `in_effect`, **two labelled values**, because a process-scoped arm is legitimately in effect without being promoted — and every "nothing is promoted" claim in this project rests on that distinction |
| `resolve_arm()` | the arm is **EXPLICIT / DEPLOYED / UNSET**, each with its **own** caption. One caption that has to be true of every arm is how F2 happened |
| the assertion | `pipe._warmup_exclude == effective_warmup` — the label is cross-checked against the object that actually ran, so it is a **reading** rather than a claim |

`DEPLOYED` is the arm that did not exist before: with the flag promoted, running with no argument
now **measures** the deployed system instead of aborting on it.

**CLOSED ON THE DEPLOYED HOST, UN-SCRUBBED, exactly as pre-registered:**

```
[p3] ZT_TRIAGE_BAND: promoted=None in_effect=None -- unset in both
[p3] ZT_TRIAGE_PERSIST: promoted=None in_effect=None -- unset in both
[p3] ZT_WARMUP_EXCLUDE: promoted='2' in_effect='2' -- process (hive-promoted)
[p3] ZT_ALERT_POLICY: promoted=None in_effect=None -- unset in both
[p3] warm-up arm: DEPLOYED (n=2)
[p3] REAL: detections=2 -> alerts_created=2 -> past_dedup=1 -> dispatched=1 -> delivered=1
[p3] CONTROL (SYNTHETIC): 1 -> 1 -> 1 -> 1 -> 1
[p3] gate PASS
```

Runtime counters **188 blinded / 94 captures seen / 12 withheld** — P2b's committed figures. The
guard's intent is preserved: **a run that does not know which arm it measured is the defect.**
7 tests. Commit `4ed396a`.

### F5 — the repo gets the LIST, never the THINGS · **CLOSED**

A fresh checkout cannot run the live path, and nothing said so. Each absence failed **obscurely,
three layers down** — a missing anchor as a TLS error, a missing DB as a dashboard 500, an
unpromoted flag as false positives P2b had already fixed.

**No private key, certificate or capture is committed.** Instead:

- **`deployment/live_path_manifest.yaml`** — every non-repo artefact: what it is, where it comes
  from, how to regenerate it, and **REGENERABLE vs IRREPLACEABLE**.
- **`tools/preflight.py`** — reads that manifest and **fails loudly, naming what is missing and
  the command that brings it back**.

One list, two consumers, deliberately: a documented dependency that nothing verifies is how F5
happened in the first place.

**THE FAILURE PATH IS PROVED, NOT ASSUMED.** §4.8's `enqueue()` reported 0 quarantines and read
as a clean result because it had no producer; a preflight that has never returned a failure is
the same defect. Run against a **simulated fresh checkout** (tracked files only, built in
scratch — **the real certificates and the irreplaceable captures were never moved**):

```
PREFLIGHT FAILED — 6 of 9 MISSING:
  * pki_trust_anchor (REGENERABLE)      regenerate: bash deployment/scripts/gen_pki.sh
  * gateway_leaf (REGENERABLE)          regenerate: bash deployment/scripts/reissue_leaf.sh gateway
  * gateway_key (REGENERABLE)           regenerate: bash deployment/scripts/reissue_leaf.sh gateway
  * ca_key (REGENERABLE)                regenerate: bash deployment/scripts/gen_pki.sh
  * quarantine_queue_db (REGENERABLE)   regenerate: python -m gateway.db.migrate
  * p2_real_captures (IRREPLACEABLE)    NOTHING REGENERATES THESE

  ONE OR MORE MISSING ARTEFACTS ARE **IRREPLACEABLE**: p2_real_captures
  No command in this repository recreates them. They came from board time.
```
**exit 1.** On this host: **exit 0, 13 of 13 present.**

Two details that are the point rather than polish:

- **An EMPTY capture directory counts as MISSING.** `exists()` would pass and then produce a
  census of 0 admissible captures, which reads as a *corpus problem* rather than a *missing
  corpus* — `boards.yaml`'s existence-is-not-loadability lesson, one directory over.
- **The environment half asks the HIVE**, and carries the process reading alongside, so a
  process-only arm reports *"a new logon would lose it"* instead of an inexplicable mismatch.

12 tests. `README.md` §2.1 documents the bootstrap for a human. Commit `248ae70`.

### F7 — `ready` means every dependency came up, not every capability works · **CLOSED**

`--check` disclosed everything an operator needed — `hsm emulated: true`, `pki
is_development_root: true`, `ai_model alert_webhook_armed: false`, a pager wired to nothing — **and
then said `ready: true` anyway.**

**The constraint decided the design.** On this host the webhook is deliberately **held** (P4) and
the HSM is deliberately **emulated**, so `ready` must **not** start returning false here.
Breaking the deployed configuration to fix a reporting bug is the wrong trade.

So `readiness_report()` gains a **`degraded`** list — one entry per capability, each naming the
capability **and why** — computed unconditionally and **gating nothing**. Hard gating is opt-in
via **`ZT_READY_STRICT=1`**, unset here and staying unset.

| measured on this host | default | `ZT_READY_STRICT=1` |
|---|---|---|
| `ready` | **true** | **false** |
| `--check` exit code | **0** | **1** |
| `degraded` entries | **3** (root of trust · alert delivery · PKI trust anchor) | 3, and **NAMED** in `failing_checks` |
| every pre-existing payload key | **byte-identical** | — |

**"Byte-identical" cannot mean the JSON bytes** — the degraded list is itself an addition to the
output. It means the **verdict**, the **exit code** and the **gating behaviour** are unchanged by
default, and both directions are test-pinned. Under strict mode the degraded capability is
**named** rather than leaving "failing checks: unknown", which would be F7 reappearing inside its
own fix. An **expiring certificate** joins the list too — `check_pki()` keeps `ok: true` and
warns, and that warning belongs where an operator will see it.

**WHAT P5 MUST READ: THE DEGRADED LIST, NOT THE `ready` BOOLEAN.** The payload now says so
itself, in a `HOW_TO_READ_READY` field. 10 tests. Commit `9bd6def`.

### F8 — rotating a leaf is not the same command as rebuilding a root · **CLOSED**

`gen_pki.sh` is the obvious tool and the **wrong** one: it rebuilds the PKI from the root down,
minting a **new root** and a **new intermediate**, invalidating every enrolled device and the
trust anchor itself — to rotate a leaf with 86 days left. Rotating a leaf is a routine 90-day
operation; rebuilding a root is not, and they must not be the same command. The brief's own words
decided it: *"re-issue from the **existing** dev CA."*

`deployment/scripts/reissue_leaf.sh` re-issues **one** leaf from the **existing** intermediate.
Root (2036) and intermediate (2031) untouched.

**Checked before touching anything:** the repo was grepped for a pinned gateway
fingerprint/thumbprint — **there is none**, so no pin breaks.

| | value |
|---|---|
| **old** SHA-256 | `71:AC:CF:D4:42:DC:F6:76:C2:28:31:EE:B0:6E:C1:1B:F4:A2:10:26:91:A2:DD:A5:F6:F1:AF:64:A4:C6:C4:87` |
| **old** `notAfter` | Nov 6 06:01:22 2026 GMT |
| **new** SHA-256 | `C2:E1:2B:21:1E:FA:D0:F4:FF:AC:1F:EF:8A:2E:E8:FC:55:A9:2E:34:CF:C2:15:14:A6:BF:FD:99:1D:A4:1D:CD` |
| **new** `notAfter` | **Nov 9 12:38:18 2026 GMT** (90 days) |

`openssl verify` OK against `ca-chain.crt`; the key modulus matches the cert; `check_pki()`
reports the new `not_after` and **89 days remaining**; **81 integration tests pass** against the
new leaf.

The one mistake this operation can make is dropping `DNS:localhost` from the SAN — the name the
whole suite reaches the gateway by, and whose absence forced `tls_insecure_set(True)` into this
codebase originally (D4). So **CN, SAN, EKU and CRL URI are read OUT OF the certificate being
replaced** rather than retyped, and the install is **refused if the SAN changed**. It survived
intact: `DNS:gateway.ztiot.local, DNS:localhost, IP:127.0.0.1`.

**THE 30-DAY WARNING IS PROVED, NOT ASSUMED — and on the LEAF branch.** The existing
`test_check_pki.py` covers the **anchor**; the leaf reaches `check_pki()` through a different
branch (`targets +=` only when the cert path exists). Constructed at:

| condition | result |
|---|---|
| leaf at `WARN_DAYS − 1` | **`ok: true` WITH a `warning` naming `gateway_leaf`** |
| leaf at `WARN_DAYS + 1` | silent — a warning that is always on is not a signal |
| leaf expired | **`ok: false`**, and `readiness_report()["ready"] is False` |

**`PKI_EXPIRY_WARN_DAYS` was NOT touched** — moving a threshold to make a warning appear is the
re-tune this project does not make. 8 tests. Commit `12a8cc4`.

**What happens on the day it expires — so the next one is a calendar item, not a surprise.**
On **2026-11-09** `check_pki()` returns `ok: false`, `readiness_report()` returns
`ready: false`, `python -m gateway --check` exits **1**, and `--serve` **refuses to start**
without `--force`. From **2026-10-10** (30 days out) the check stays `ok: true` and carries a
`warning`, which now also surfaces as a **degraded capability** (F7). The fix is one command:
`bash deployment/scripts/reissue_leaf.sh gateway`.

---

## 2. THE RE-VERIFICATION — PART B

### 2.1 The dress rehearsal, pre-registered vs measured

Same entry point P5 will use (`models/robustness/live_traffic_run.py`), the 94 REAL captures, an
**ABSOLUTE** `--runs-dir`, through the **production** resolvers, with **`--alert-webhook`** armed.

| quantity | pre-registered (`P46_PLAN.md` §3.1) | measured | |
|---|---|---|---|
| `capture_boundaries_signalled` | **94** | **94** | ✅ **not 0** |
| `windows_blinded` | 188 | **188** | ✅ |
| `withheld_detections` | 12 | **12** | ✅ |
| captures served | 94 | **94** | ✅ |
| windows served | 2914 | **2914** | ✅ |
| windows adjudicated | 2726 | **2726** | ✅ |
| benign false positives | 2 | **2** | ✅ |
| `benign_fp_rate` (adjudicated) | **0.000734** | **0.000734** | ✅ = P2b exactly |
| CI95 (Clopper–Pearson) | — | [8.9e-05, 0.002648] | ✅ over 2726 |
| raw classes | NO_ATTACK 2900 · DPA 12 · FAULT 2 | **identical** | ✅ |
| margin minimum | **0.125333** | **0.125333** | ✅ six places |
| alert chain | 2 → 2 → 1 → 1 → delivered 1 | **2 → 2 → 1 → 1 → 1**, receipted 2xx, `counted_at_both_ends_agree: true` | ✅ |
| `window_alerts_10_3` | 0 | **0** | ✅ (control fires) |
| `quarantine_decisions` | 0 | **0** | ✅ (control fires) |
| `auth_carry.remints` | 0 | **0** | ✅ (`mints 1, carried true`) |
| dashboard payloads | 4 × 200 | **4 × 200** | ✅ |
| inadmissible captures | 0 | **`[]`** | ✅ |
| arm-log collisions | none | **`any_collision: false`** | ✅ |
| `deployed_flags` | **18** states | **19** states | ⚠️ **attributed — see below** |

**THE ONE DIFF, AND IT IS THIS SESSION'S OWN DOING.** The plan pre-registered **18** flag states
before F7 existed. F7's fix introduced **`ZT_READY_STRICT`**, so the inventory is now **19**
(4 live + 15 held). Leaving a real new flag out would have **re-opened F1 by exactly one entry,
one session after F1 was closed** — so the inventory grows with the system, the two count
assertions were **updated to an exact 19** (not loosened), and the delta is reported here rather
than absorbed. One test was **renamed** with it —
`test_the_flag_inventory_is_four_live_plus_fourteen_held` →
`..._fifteen_held` — so it does not read as a deleted test.

`e2e_capture_to_verdict_ms` remains **meaningless on a replayed corpus** (~8–10 × 10⁷ ms, epoch
arithmetic against months-old producer timestamps) and is **NOT diffed**. Per-window **5.33 ms**
and inference **2.13 ms** are sound. Page counts remain a **LOWER BOUND** — 2914 windows against
a 60 s time-keyed dedup — and **the dedup window was not touched**.

Provenance **REAL** throughout: Nexys A7-50T, JTAG `210292B578F2A`, one board, **benign only**.

### 2.2 The 14-row ledger, re-walked

Every EXERCISED cell was re-confirmed as a **runtime counter or log line from the live path** —
never a green test, never a harness-local copy. All fourteen still hold, with these updates:

- **L1** v6 resolved and served all 2914 windows; 9-wide head, `feature_dim 88`, `open_set true`.
- **L2** the rung's `_window` deque **maxlen 10 / threshold 3**, read off the engine **after**
  pipeline construction; `window_alerts = 0` on benign, and control C1 fires on the 3rd.
- **L4** `warmup_captures_seen 94 · warmup_blinded 188 · warmup_suppressed_detections 12`,
  reproduced **independently in two harnesses again** (`live_traffic_run` and `alert_chain_run`).
- **L5** `raw_frontend_active` via the **registry rung**; `ZT_RAW_FRONTEND` stays null.
- **L6/L7** the chain counted at every hop **and at both ends**; `delivery_failed 0`.
- **L9 remains the weakest cell and is still labelled so** — counter-level, not store-level. The
  store is inert today (`influx_client=None`). **Unchanged, and not smoothed over.**
- **L12** `mints 1, refreshes 0, remints 0, carried true`.
- **L13** `quarantine_decisions 0`, band null in all scopes, **and the producer fires when armed**.
- **L14** now **fifteen** held flags, all null in the hive (§2.5).

### 2.3 A positive control for every zero — and the control was wrong three times

Now a **committed instrument**, `models/robustness/p46_controls.py`, because these were being
re-derived by hand every session — which is how P4.5's own first control came to drive a bare
engine and read a rung that was not dead (F4).

| zero | control | result |
|---|---|---|
| `window_alerts_10_3 = 0` on 2914 REAL benign windows | drive the **PIPELINE's** rung with 3 attacks in a 10-deque | **FIRES on the 3rd**; and it recorded F4 directly — `rung_armed_before_the_pipeline_existed: false`. **SYNTHETIC** |
| UNKNOWN = 0 on REAL benign | AM-CPA ladder through the deployed v6 | **24/24 UNKNOWN at depth 0.30**, **0/24 at 0.00** (negative control). **SYNTHETIC** |
| `quarantine_decisions = 0` | arm the band process-scoped at `0.0:0.2` | **23 quarantine / 102 block / 75 allow of 200** → reachable. **SYNTHETIC** |
| `delivery_failures = 0` | every dispatched alert produced a receipt, counted at **both** ends | **1 = 1** REAL, **1 = 1** SYNTHETIC |
| alerts reaching a human | **armed for this run**, at an in-process receiver the run owns | **delivered 1, receipted 2xx, received 1** |
| held flags = null | the four live ones read non-null in the **same** instrument | the reader works |

The quarantine control returns **23/200**, not P4.5's 19/200 — **a different RNG draw, labelled as
one.** The claim is *non-zero*, not a reproduced constant, and stating it the other way would be
the kind of false precision this session exists to remove.

**THE AUX-GATE CONTROL READ `0/24` AT DEPTH 0.30 — AN INERT GATE — THREE SEPARATE TIMES, AND ALL
THREE WERE THE INSTRUMENT:**

1. driven through the **LIVE EXTRACTOR**, whose benign-calibrated affine normalisation is fitted
   to **REAL silicon** (`mu_dev 2859.0`); synthetic traces through it emit `CALIB_DRIFT` and land
   where the model was never scored;
2. reading an **`attack_type`** key that `predict()` does not return — it is **`class_name`** — so
   the count was silently always 0;
3. generated at `n=1024` / seed 4242 instead of the committed **`TRACE_LEN=2000`** /
   **`PROBE_SEED=20260720`**, which made the **BENIGN** control flag TIMING **12/24** and
   contradict the committed AM-5 floor.

Corrected, it reproduces P4.5 exactly. **A CONTROL IS GUILTY UNTIL READ** — the same rule as a
flag's suite red, and the negative arm is what made the positive arm believable. The sequence is
in the script's docstring so the next session inherits it rather than repeating it.

### 2.4 Cold start, again

Fresh interpreter, environment **sourced from the registry hive** (anything absent from both
hives **removed** from the process block — what a new logon resolves), now using the committed
`read_hive()` rather than an ad-hoc shell:

```
model_version v6 · model_path models/trained/zerotrust_ai_v6.tflite
window_alert 10:3, active · warmup_exclude 2, active, is_evidenced
raw_frontend null · triage_band null · n_classes 9 · ZT_TRIAGE_UI 1
held/null: 15 of 19
```

**The honest closure statement, and it is not "cold start fixed":** a fresh checkout **still
cannot run the rehearsal or the P2b re-score** — the 94 captures are **IRREPLACEABLE** and no
command in this repository recreates them. What changed is that it now **says so in one command**
instead of failing three layers down, and it names the five other things it lacks **with the
command that brings each one back**.

### 2.5 Gates

| G | gate | result |
|---|---|---|
| G1 | plan committed **before any code**, pre-registered | **PASS** — `91a775f` |
| G2 | **F3 CLOSED** — runs un-scrubbed on the deployed host, records promoted + in_effect | **PASS** — §1 |
| G3 | **F5 CLOSED** — manifest + preflight, **proved to fail** on a missing artefact | **PASS** — exit 1, 6 named |
| G4 | **F7 CLOSED** — degraded list; default verdict and exit code unchanged; strict opt-in | **PASS** — both directions pinned |
| G5 | **F8 CLOSED** — leaf re-issued from the existing CA, both fingerprints, warning **proved** | **PASS** — §1 |
| G6 | rehearsal reproduces every §3.1 number | **PASS** — one attributed diff (18→19), §2.1 |
| G7 | 14-row ledger re-walked, every EXERCISED cell a runtime counter | **PASS** — §2.2 |
| G8 | F1–F9 each re-checked with a number | **PASS** — §3 |
| G9 | a positive control for every zero | **PASS** — §2.3, and one control was **wrong three times** |
| G10 | cold start + explicit fresh-checkout answer | **PASS** — §2.4 |
| G11 | full suite **ALONE**, 913 + 37 new | **PASS — 950 passed / 0 failed** (225.50 s). **No wall-clock red; no re-run needed** |
| G12 | five md5s unchanged; 0 of 6 drifted vs **committed git blobs** | **PASS** — all five OK; **11 of 11** model artefacts clean |
| G13 | four live flags **UNDISTURBED**, read **fresh from the hive** | **PASS** — `v6` / `10:3` / `1` / `2`; **15 of 15 held flags null** |
| G14 | **NOTHING PROMOTED**, no `setx` | **PASS** — every arm process-scoped |
| G15 | no bar/band/threshold re-tuned; no test relaxed | **PASS** — the 60 s dedup, the 10:3 rung, the 0.20 band and `PKI_EXPIRY_WARN_DAYS` all untouched |
| G16 | result doc, ticks, GO/NO-GO to the user | **PASS** — §5 |

**Extra guard:** the rehearsal overwrites two **tracked** artefacts. Both were backed up and
`live_traffic_windows.jsonl` was restored **byte-identical by md5** (`985a3ec2…`);
`live_traffic_run.json` (`107738a4…`) and `alert_chain_run.json` (`94e18ea4…`) were never touched
because every run wrote to scratch. **`git status` is clean.**

---

## 3. THE FINDINGS TABLE — F1..F11

| # | finding | state | the number behind it |
|---|---|---|---|
| **F1** | `deployed_flags` recorded 4 of 18 flag states | **CLOSED** | **19** states recorded (grew with F7; §2.1) |
| **F2** | FP-rate denominator was all-served, and the caption said the opposite | **CLOSED** | **2 / 2726 = 0.000734**, P2b's committed figure; `_all_served` kept and labelled as understating (0.000686) |
| **F3** | `alert_chain_run.py:278` aborted on the host it certifies | **CLOSED** | runs un-scrubbed: arm **DEPLOYED (n=2)**, `promoted='2'`, chain **2→2→1→1→1**, gate PASS |
| **F4** | the 10:3 rung is armed by the PIPELINE, not the engine | **CONFIRMED — A FACT, NOT A DEFECT. UNCHANGED.** | re-observed directly: `rung_armed_before_the_pipeline_existed: false`, then maxlen 10 / threshold 3 after construction |
| **F5** | a fresh checkout cannot run the live path, and nothing said so | **CLOSED** | preflight **exit 1**, 6 of 9 named, 1 flagged IRREPLACEABLE; **exit 0, 13/13** here |
| **F6** | capture residue untracked but not gitignored | **CLOSED** (P4.5) | `git status` clean; extended this session — see F11 |
| **F7** | `--check` reported the dead channel but `ready: true` did not gate | **CLOSED** | **3 degraded entries**; default ready **true**/exit **0** unchanged; strict → **false**/exit **1** |
| **F8** | the gateway leaf expired 2026-11-06 | **CLOSED** | re-issued: `71:AC:CF:D4…` → `C2:E1:2B:21…`, **89 days**, warning proved at WARN−1 / WARN+1 / expired |
| **F9** | `build_pipeline()` did not wire the alert path as production does | **CLOSED** | delivered **1**, receipted, received **1**, `counted_at_both_ends_agree: true` |
| **F10** | **NEW — the three device leaves expire 2026-11-06, and `check_pki()` cannot see them** | **OPEN — a question, §5/Q1** | 3 leaves, one date; `check_pki()` loads only anchor + gateway leaf |
| **F11** | **NEW — `--alert-webhook` writes untracked residue into a tracked directory** | **CLOSED** | `live_traffic_receipts.jsonl` gitignored; `git status` clean |

### F10 — the finding this session had in hand and did NOT silently act on

`certs/device_001.crt`, `device_002.crt` and `device_003.crt` all expire **2026-11-06** — the same
90-day batch as the gateway leaf, and **three days before the leaf's new expiry**. Two facts make
this sharper than the plan recorded:

1. **`check_pki()` is blind to them.** It loads the **anchor** and the **gateway leaf** only, so
   the instrument built to make expiry visible before it is an outage **cannot see three of the
   five leaves it protects**.
2. **The test suite has a booked failure date.** `tests/integration/benchmark.py:174` and
   `tests/integration/test_e2e.py:101` load `certs/device_001.crt` over real TLS. On
   **2026-11-06** those tests go red — not from a code change, from the calendar.

F8's brief named the gateway leaf only, and re-issuing three more certificates was not authorised.
**It is put to the user as Q1 rather than done.**

### A calendar alarm that this session deliberately armed — say it plainly

`test_the_live_gateway_leaf_is_outside_the_warn_window` asserts `days_remaining > 30`. **It will
go red around 2026-10-10 by pure wall clock.** That is the brief's "make the next expiry a
calendar item" implemented as a test rather than a note — but a future session would otherwise hit
an unattributed red under a standing rule that says attribute-before-believe. **So: when that test
reds, it is not a regression. Run `bash deployment/scripts/reissue_leaf.sh gateway`.**

---

## 4. WHAT CHANGED IN THE PROJECT'S CLAIMS

1. **A harness can now read what is promoted**, in code, from the hive — `core/config/hive.py`.
   Every previous session did this in an ad-hoc shell, and the `setx` trap fired anyway.
2. **`ready: true` no longer stands alone.** The degraded list is the thing to read, and P5 is
   instructed to read it. The default verdict on this host is unchanged, deliberately.
3. **A fresh checkout's gaps are enumerated and checkable**, and the irreplaceable ones are
   labelled as such. The captures remain irreplaceable; that is stated, not solved.
4. **Rotating a leaf and rebuilding a root are now different commands.** They were the same one.
5. **F10 is new and it has a date**: three device leaves expire 2026-11-06, `check_pki()` cannot
   see them, and two integration tests will go red on that day.
6. **The aux-gate control was wrong three times before it was right** — the strongest single
   reminder this session produced that a control is guilty until read.

---

## 5. GO / NO-GO FOR P5 — the decisions are the user's

**RECOMMENDATION: GO.** All four open findings are closed with a number behind each. The
re-verification reproduced every pre-registered figure, with one diff that is this session's own
fix and is attributed rather than absorbed. Suite **950/0 ALONE**, five md5s unchanged, 0 of 11
model artefacts drifted, four live flags undisturbed, nothing promoted, nothing tuned, no test
relaxed. **Nothing found here says the system is unsafe to run.**

**Two questions first, and neither can be settled without you.**

**Q1 — F10: re-issue the three device leaves, and should `check_pki()` see them?**
They expire **2026-11-06**, and on that day `tests/integration/{benchmark,test_e2e}.py` go red
over real TLS. Three options, with the tradeoff on both sides:

| | for | against |
|---|---|---|
| **(a) re-issue all three now** (recommended) — `reissue_leaf.sh device_00N`, ~1 minute, the tool is proved | removes a booked suite failure; the leaves are already inside the 90-day cadence | re-issued leaves get **new key material**, so any device that pinned the old thumbprint must re-enrol. The identity store records thumbprints (`identity_manager.py`) |
| **(b) extend `check_pki()` to load the device leaves too** | the instrument stops being blind to 3 of 5 leaves | it **changes readiness semantics** — an expired device leaf would newly make the gateway not-ready, which is a different decision from the one §2.7 made, and is nobody's authorisation this session |
| **(c) book it** | zero risk today | the date arrives during or after P5, and the suite reds with no attribution |

**My recommendation is (a) alone** — rotate the leaves, leave `check_pki()`'s semantics untouched,
and record (b) as a separate decision. **P5 does not depend on any of this**: it uses none of the
device certificates.

**Q2 — is `ZT_READY_STRICT` to stay held?**
It is **unset and held** on this host, which is the correct default — the webhook hold and the
emulated HSM are deliberate here, and arming it would make this host report `ready: false` and
`--check` exit non-zero. **Recommendation: keep it held**, and record it as the **fifteenth** held
flag with its reason, exactly like the others (4 live + 15 held = 19; the count is pinned by
test, and this document does not get to disagree with it). **No action needed unless you disagree** — this is
stated so it is not rediscovered at P5 as an unexplained new flag.

**Not on the table, and recorded so they are not re-litigated:** the fifteen held flags, the
band's real-silicon inertness, `ZT_RAW_FRONTEND` / `ZT_BOARD_SERIAL` on this host, and any bar,
band or threshold.

**Nothing in this session required a promotion, a re-tune or a relaxed test to close a finding.**

---

**Terminal state: P4.6 CLOSED. F3, F5, F7, F8 CLOSED with evidence. F1, F2, F4, F6, F9 re-checked
and still closed. F10 raised and put to the user; F11 raised and closed. Suite 950/0 ALONE. Five
md5s unchanged. 0 of 11 drifted. Four live flags undisturbed. NOTHING PROMOTED, NOTHING TUNED, NO
TEST RELAXED. P5 runs in its own fresh session, with `--alert-webhook`, and only on a go.**

# P4 PLAN — THE BATCHED DEPLOYMENT

**Committed before any `setx`.** This session is the one in which promotion is permitted, and
the only one in this project whose mistakes are **durable**: `setx` writes the user hive, which
outlives the shell, the session and the repo. `git checkout` does not undo it.

**Nothing in this document has been applied.** §7 is the question put to the user; §8 is the
exact procedure if they say yes to any row.

---

## 1. THE INVENTORY — 15 unset, 3 live, verified in a fresh process

Read in user, machine **and** process scope at session start:

| live, do not disturb | value |
|---|---|
| `ZT_MODEL_VERSION` | `v6` |
| `ZT_WINDOW_ALERT` | `10:3` |
| `ZT_TRIAGE_UI` | `1` |

All fifteen candidate flags read `[]` in **all three scopes**. The inventory is exactly the
fifteen named in `FUTURE_WORK.md` P4: the eight of `PROMOTION_DECISION.md` §1, the four added by
§2.7, `ZT_ALERT_POLICY` (§7), `ZT_WARMUP_EXCLUDE` (P2b), `ZT_ALERT_WEBHOOK_URL` (P3).

---

## 2. THE ADMISSIBILITY FILTER, WITH FAILURES **ATTRIBUTED** AND NOT MERELY COUNTED

`FUTURE_WORK.md` §2.10's own warning is the rule here: *a full-suite red under a flag must be
attributed before it is counted against that flag.* P3 proved that by re-reading
`vlsi/reports/promotion_suite_under_flag.json` and finding `ZT_ALERT_CHANNELS` innocent. Every
red below was **read in the test source**, not inferred from its name.

| case | reds | attribution — read, per test |
|---|---|---|
| `mtls_explicit_dev` (`GATEWAY_*` = dev literals) | **0** (823 passed) | clean, and a measured **no-op** |
| `alerts_websocket` | 1 | the §2.9 wall-clock flake `test_handle_attack_dispatch[COMBINED-isolate_device]`; targeted run **283/0** → **CLEAN** (P3 §8) |
| `pki_strict` | 1 | **the same wall-clock flake**, identical test id; targeted run **283/0** → **CLEAN**. This is a *second* application of P3's correction and is new to this document |
| `band` | 2 | **both are PROVENANCE ASSERTIONS, not product defects.** `test_the_band_was_never_armed_on_the_host` and `test_the_band_stayed_process_scoped_in_r3` each execute `assert not os.environ.get("ZT_TRIAGE_BAND")`. They pin the committed claim that §4.8 and §4b were measured **process-scoped**. Promoting the band does not break the product — it makes two committed evidence claims **permanently red**, and the only repair is editing the tests, which this session is forbidden to do |
| `band_persist` | 3 | the two above + the wall-clock flake (`[FAULT-emergency_key_wipe]`). **`ZT_TRIAGE_PERSIST` adds zero reds of its own** |
| `alert_policy_consensus` | 6 | **split, and the split is the finding.** **2 are GENUINE behaviour change, correctly pinned**: `test_process_trace_attack_fires_alert` (×2 files) feeds `is_attack=True, window_alert=False` and asserts a page — under `consensus` that page correctly does not happen. **4 are the documented raise**: the `test_window_alert.py` fixtures build pipelines with `ZT_WINDOW_ALERT` deleted or `window_alert=False`, and `consensus` without an armed window alert **raises rather than silently silencing alerting** — the safety behaviour the ledger advertises, firing on a fixture rather than on production |
| `raw_frontend_calibrated` | 5 | 4 genuine `test_feature_extractor_v2` reds (the affine front-end changes features) + the wall-clock flake. **Genuine** |
| `board_serial` | 11 | 10 genuine (`test_raw_frontend_live`, `test_feature_extractor_v2`, `test_model_registry`, `test_start_monitoring`) + 1 wall-clock (`test_single_latency_under_target`). It arms **the same affine front-end**. **Genuine** |
| `hsm_pkcs11` | 6 failed + 29 errors | `HSMBackendUnavailableError` — PyKCS11 absent, no token. **Genuine and correct**: the design failing loudly |
| **unmeasured — no suite case exists** | — | `ZT_PKI_CRL` at a **valid path**, `ZT_HSM_PKCS11_LIB` **alone**, `GATEWAY_*` at **production** values. These are written **UNMEASURED**, never "clean" |

Two flags carry their **own** ON evidence, at later baselines than that JSON's 822/823:

* `ZT_WARMUP_EXCLUDE=2` — **862 passed / 0 failed ALONE with the flag ON** (P2b G).
* `ZT_ALERT_WEBHOOK_URL` — **897 passed / 0 failed ALONE with the flag ON** at a live receiver,
  with `ZT_ALERT_CHANNELS=webhook` (P3 G8).

**No prior run has had two promoted flags on together.** The per-flag runs above do **not**
certify a combination. Only §8's post-batch run at ≥ 897/0 does, and this plan says so rather
than citing the per-flag runs as if they covered it.

---

## 3. THE PER-FLAG RECOMMENDATION TABLE — all fifteen

Provenance is labelled on every number. Recommendation column is a **recommendation**; §7 asks.

| # | flag | measured evidence | suite, attributed | cost UNATTENDED | rec | rollback |
|---|---|---|---|---|---|---|
| 1 | `ZT_WARMUP_EXCLUDE` | **REAL**, 94 captures / 2914 windows: FP 0.480 % → **0.073 %** window, 12.77 % → **2.13 %** capture; **REAL** pages **2 → 1** (P3 §4); re-score reproduces 14 → 2 on 10 identity checks | **862/0 ON, ALONE** (P2b). Not a breaker; inert until a capture boundary is signalled | 45.9 ms blind per capture; **k ≥ 3 hole** — an attack exactly 3 windows long starting at w0 never pages. Withheld windows are still **logged and counted**, never silent | **PROMOTE at exactly `2`** — §4 | `setx ZT_WARMUP_EXCLUDE ""` |
| 2 | `ZT_ALERT_WEBHOOK_URL` | **REAL** 2 delivered + 2xx receipted; **SYNTHETIC** control 1/1/1/1/1 (P3 §1) | **897/0 ON, ALONE**, at a live receiver | **This flag decides whether alerting exists at all.** Armed at a real pager, a benign 94-press session pages a human **at least twice** (pages ∈ [2, 14]). Armed at a **dead** URL it is a void — and blocks the serving loop 3 s per detection | **HOLD unless the user names a real, durable endpoint** — §5 | `setx ZT_ALERT_WEBHOOK_URL ""` |
| 3 | `ZT_ALERT_CHANNELS` | `websocket` = the existing default, a measured **no-op**; `webhook` is what routes #2 | **CLEAN** — targeted **283/0**; the single full-suite red is the wall-clock flake | a typo aborts `--serve` and `--check` does **not** catch it | **HOLD** — promote as `webhook` **only** in the same act as #2, never alone | `setx ZT_ALERT_CHANNELS ""` |
| 4 | `ZT_ALERT_POLICY` | **REAL** 3 → 0 false pages in the live record; **SYNTHETIC** 13/50 → 0/50 campaign pages; zero measured campaign-recall cost on 11 cohorts, +2..+4 windows latency | **6 reds: 2 genuine, 4 the documented raise** (§2) | **structural**: fewer than 3 detected windows in any 10 is **never paged, at any confidence**; a single-window deployment is **silent outright** | **HOLD** — §6 | `setx ZT_ALERT_POLICY ""` |
| 5 | `ZT_TRIAGE_BAND` | **REAL** inert: 0/183 offline + 0/123 live; benign margins median 0.999999, min 0.4395 vs a 0.20 bound | 2 reds, **both provenance assertions** (§2) | changes the deployed decision function and quarantines **nothing** | **HOLD** | `setx ZT_TRIAGE_BAND ""` |
| 6 | `ZT_TRIAGE_PERSIST` | `triage_persist_inert: true` alone | **adds 0 reds of its own** | no producer fires without #5 | **HOLD.** If ever promoted, set it **FIRST** | `setx ZT_TRIAGE_PERSIST ""` |
| 7 | `ZT_RAW_FRONTEND` | **SYNTHETIC**: benign FP 0.0000 → **1.0000**, trace mean 1.5987 → −337.9858, 50/50 UNKNOWN | 5 reds, 4 genuine | catastrophic on a board-less host | **NEVER here** | `setx ZT_RAW_FRONTEND ""` |
| 8 | `ZT_BOARD_SERIAL` | registry loads since 2026-08-06; targeted **221/0** → suite-*admissible* | 11 reds, 10 genuine | arms the **same affine front-end** as #7 | **NEVER here** — correct only on a host wired to `210292B578F2A` | `setx ZT_BOARD_SERIAL ""` |
| 9 | `ZT_HSM_BACKEND` | `HSMBackendUnavailableError`; readiness **not ready** | **6 failed + 29 errors**, genuine | the root of trust cannot open | **NEVER until a token exists** | `setx ZT_HSM_BACKEND ""` |
| 10 | `ZT_HSM_PKCS11_LIB` | inert alone; read only by the `pkcs11` backend | **UNMEASURED alone** | none alone; pointless alone | **NEVER until a token exists** | `setx ZT_HSM_PKCS11_LIB ""` |
| 11 | `ZT_PKI_STRICT` | every mTLS context on the dev root raises — **the feature**; `check_pki()` reports the anchor | **CLEAN** — targeted **283/0**; the one full-suite red is the wall-clock flake (**new re-read, §2**) | breaks `hw_sim`, by design | **HOLD** — no CA to point at. Not inadmissible; simply nothing to anchor | `setx ZT_PKI_STRICT ""` |
| 12 | `ZT_PKI_CRL` | a **PATH, not a boolean**; `=1` raises `CRLUnavailableError` and **no TLS context builds at all** | **UNMEASURED at a valid path** | a truthy value **takes the listener down** | **NEVER as a truthy value; HOLD as a path** — no CRL is published | `setx ZT_PKI_CRL ""` |
| 13 | `GATEWAY_CA` | dev literal builds a context | **823/0 at dev literals**; **UNMEASURED at production values** | naming an uninstalled bundle → `FileNotFoundError` | **HOLD** — procurement, not configuration | `setx GATEWAY_CA ""` |
| 14 | `GATEWAY_CERT` | as above | as above | as above | **HOLD** | `setx GATEWAY_CERT ""` |
| 15 | `GATEWAY_KEY` | as above | as above | as above | **HOLD** | `setx GATEWAY_KEY ""` |

**The recommended batch is therefore ONE flag: `ZT_WARMUP_EXCLUDE=2`** — plus the webhook pair
**iff** the user supplies a real endpoint.

**Why so small, stated plainly rather than defended.** The filter that eliminates the other
twelve is not caution, it is the standing rule that a guardrail with **no producer and nothing
to point at must not be promoted**. Nine of the twelve are waiting on a token, a CA or a board.
Two are the triage pair, measured inert on the only real substrate this project has. One
(`ZT_ALERT_POLICY`) cannot reach the done-gate without editing tests. Nothing was re-tuned to
reach these verdicts.

---

## 4. THE `ZT_WARMUP_EXCLUDE` DECISION — TAKEN HERE, IN PAGES, WITH BOTH SIDES

P5 is blocked on this and it is not deferred.

**Decide it in PAGES, per P3 §4 — windows overstate the purchase.**

| | detections | **pages a human receives** |
|---|---|---|
| as deployed, flag unset | 14 | **2** (bound [2, 14]) |
| flag armed at `2` | 2 | **1** (bound [1, 2]) |

The 60 s dedup collapses 14 → 2 **before C1 acts**, so the headline 0.480 % → 0.073 % is
largely absorbed by a mechanism deployed all along. The dedup-suppressed count of 12 and C1's
`b = 12` are an **arithmetic coincidence** (key-collapse vs position) and are not read as a
correspondence.

**FOR:** halves the false pages on the only REAL benign record this project has, and the
surviving page changes character — the human gets the mid-capture FAULT rather than the w0 DPA
misfire. Unattended there is nobody to absorb a false alarm, and every REAL page in the record
is a false positive. Withholding acts **after** inference: the raw verdict survives for the
operator (`withheld_is_attack`, a WARNING naming class and confidence, three counters,
`describe()`), so the blind window is **visible, not silent** — the failure mode this project
keeps finding is silence, and C1 does not add any.

**AGAINST, not softened:** 45.9 ms of blind time per capture; a w0-onset attack that persists
pages at w4 instead of w2; and **an attack exactly 3 windows long starting at w0 never pages at
all**. Power-up is not an arbitrary moment for an attacker to choose. The purchase is 2 → 1 on
lower-bounded page counts from a **replay**, whose timing is not real.

**DECISION — PROMOTE at exactly `2`, recommended to the user in §7.** The hole is narrow and
specific (exact length 3, exact onset w0) and its residue is still logged and counted; the
benefit is on every capture. `2` is the **only evidenced value** — the re-score exits 2 on
n ≠ 2 and any other count is an unmeasured variant.

**If the user declines**, that is recorded here as a decision taken, and P5 must report its w0
DPA misfires as **the fix being unpromoted, not the fix failing** — which the harness already
enforces in code by recording the flag state either way.

---

## 5. THE WEBHOOK PAIR — WHY IT IS HELD, AND WHAT WOULD UNHOLD IT

`ZT_ALERT_WEBHOOK_URL` is the single flag that decides whether an unattended deployment can
reach a person at all, and on the merits it is the strongest promotion candidate in the ledger.
It is held for one reason: **there is no durable endpoint on this host.** P3's receiver was a
test process on port 8971, started for the run and gone. Promoting the URL at a dead
destination is the exact defect this project keeps finding — armed, with nothing at the other
end — and it is worse than inert, because dispatch is synchronous and **blocks the serving loop
up to 3 s on every detection** while it times out.

**It becomes a PROMOTE the moment the user names a real, durable URL.** Two consequences to
state before, not after:

1. **Validation is syntactic only** — `parse_webhook_url` checks scheme and netloc, never
   reachability. A wrong-but-well-formed URL passes startup and fails silently-but-counted at
   dispatch (`alerts_delivery_failed`). Nothing retries, queues or escalates (§2.12).
2. **The post-batch suite run will POST real alerts to that endpoint.** P3's G8 receiver took
   **2** alerts from the suite's own dispatch tests. If the endpoint is a real pager, running
   the suite pages a human. Whether a *dead* endpoint turns the suite red is **UNMEASURED** —
   G8 ran against a live receiver only.

Promoted or not, `ZT_ALERT_CHANNELS` moves **with** it or not at all: unset, the pipeline
default is `["websocket"]` and an armed URL delivers nothing.

---

## 6. `ZT_ALERT_POLICY` — THE TENSION, STATED FROM BOTH ENDS

Its case is real: it removes **every** false page in the live record (3 → 0) at zero measured
campaign-recall cost. Against that, two things this session cannot reconcile:

* the **structural** cost — fewer than 3 detected windows in any 10 is never paged at any
  confidence, and a single-window deployment is silent outright; and
* the **done-gate** — the suite under it is 6 red, of which **2 are genuine and correctly
  pinned**. Promoting it makes "suite ≥ 897/0 under the promoted configuration" unreachable,
  and the only route to green is rewriting those tests, which is the forbidden move.

**Recommendation: HOLD.** If the user overrides, the red suite is applied and recorded **as the
finding**, with no test relaxed and no bar moved.

---

## 7. THE QUESTION — asked before anything is applied

* **(A)** Promote `ZT_WARMUP_EXCLUDE=2` alone. *(recommended)*
* **(B)** (A) plus the webhook pair at a URL the user supplies.
* **(C)** Promote nothing; every flag stays unset and P5 runs on today's configuration.
* **(D)** Something else — name the flag, and its case is re-derived rather than cited.

---

## 8. THE PROCEDURE, IF ANYTHING IS AUTHORISED

```powershell
# ONLY the authorised rows. PowerShell 5.1; setx writes USER scope, never .env.
setx ZT_WARMUP_EXCLUDE "2"
# the pair, together or neither:
setx ZT_ALERT_WEBHOOK_URL "<user-supplied>"
setx ZT_ALERT_CHANNELS "webhook"
```

Then, in a **NEW process** — `setx` does not touch this one, and reading the old environment is
how a verification becomes a fiction:

1. re-read all 18 variables in **user, machine and process** scope;
2. `python -c "...describe()..."` in a fresh interpreter — the promoted flags must appear
   **active**, and no unpromoted flag may appear at all;
3. `python -m gateway --check` → `ready: true`;
4. **full suite ALONE**, ≥ **897 passed / 0 failed**. A single
   `test_handle_attack_dispatch[COMBINED]` red is **re-run before it is believed** (§2.9) and
   **the assertion is not relaxed**;
5. `python vlsi/sca/ep2_guard.py` → **five md5s unchanged**;
6. the deployed-v5 check → **0 of 6 drifted**.

**Rollback for every row is `setx <VAR> ""` plus a NEW shell.** Empty is treated as unset
throughout this codebase (`resolve_backend`, `parse_triage_band`, `default_alert_channels`,
`parse_webhook_url`, `resolve_raw_frontend_path` all strip-and-test), so a blank is a true
rollback here and not a half-state. To delete the key outright:
`Remove-ItemProperty -Path HKCU:\Environment -Name <VAR>`.

---

## 9. TRAPS

1. **`setx VAR ""` does not delete**, it blanks. Verified above as equivalent to unset **in this
   codebase**; do not carry that assumption anywhere else.
2. **`setx` does not affect the current process** or any running shell. Verification in this
   shell would read the *old* environment and call it proof.
3. **A half-promoted pair is worse than neither** — `ZT_ALERT_WEBHOOK_URL` without
   `ZT_ALERT_CHANNELS=webhook` delivers nothing; `ZT_TRIAGE_PERSIST` before `ZT_TRIAGE_BAND`;
   `ZT_ALERT_POLICY` without `ZT_WINDOW_ALERT` **raises**.
4. **Do not disturb the three live flags.** They are not in scope and their rollbacks are in the
   ledger.
5. **Never promote a guardrail with no producer or nothing to point at.** Admissible is not a
   reason.
6. **Windows/UTF-8:** `Get-Content`/`Set-Content` mojibake this repo's Markdown. Every doc edit
   in this session uses the Edit tool.
7. **Run the suite ALONE** — five tests carry the `wallclock` marker and flake under concurrent
   load. Deselecting them leaves those bars **unmeasured, not passing**.
8. `ZT_WARMUP_EXCLUDE` takes **`2` and nothing else**; any other count is an unmeasured variant.

---

## 10. STUCK PROTOCOL

* **The suite goes red under the promoted configuration** → attribute the failure to a flag
  before believing it (§2's own rule). If it is genuine: **roll the flag back**, record it as a
  finding about the flag, and **do not touch the test**.
* **`describe()` shows a flag active that was not authorised** → roll back immediately, in a new
  process, and re-read all three scopes before continuing.
* **An md5 moves or an artefact drifts** → stop, promote nothing further, and report. No
  promotion in this session touches a weight, so a drift means something else is wrong.
* **The webhook endpoint is unreachable at verification** → roll the pair back together; a
  half-armed pair is not an acceptable resting state.
* **Anything genuinely ambiguous** → ask the user. The promotion decision has always been
  theirs, and §10 of `PROMOTION_DECISION.md` records them taking it personally once already.

---

## 11. DONE-GATE

`P4_PLAN.md` committed before any `setx` · `P4_RESULT.md` with the per-flag table, the applied
set and every rollback · the `ZT_WARMUP_EXCLUDE` decision **taken and recorded, in pages** ·
verification in a **NEW process** · suite ≥ **897/0 ALONE** under the promoted configuration ·
five md5s unchanged · 0 of 6 drifted · the deployment ledger updated with what is now live ·
tick + closure summary in `FUTURE_WORK.md` **and** `current_state.md` · stop. **P5 is next, in
its own session.**

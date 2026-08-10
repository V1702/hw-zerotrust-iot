# P4 RESULT — THE BATCHED DEPLOYMENT

**Closed 2026-08-10.** Plan `P4_PLAN.md` (`6a7827a`), committed **before any `setx`**.

**THE BATCH IS APPLIED. ONE FLAG WAS PROMOTED: `ZT_WARMUP_EXCLUDE=2`.** The user authorised
option (A) of `P4_PLAN.md` §7 — promote the warm-up exclusion alone, hold the webhook pair,
confirm the other twelve stay unset.

This is the first session in the project's record permitted to run `setx`, and the inversion is
deliberate: every prior session ended *done, not promoted* so that this one could promote as a
single reviewed batch. `PROMOTION_DECISION.md` §10's condition — work every `FUTURE_WORK.md`
item first — is met.

---

## 1. WHAT IS NOW LIVE

| flag | value | scope | how | rollback |
|---|---|---|---|---|
| `ZT_MODEL_VERSION` | `v6` | user env | `setx` 2026-07-26 | `setx ZT_MODEL_VERSION v1` |
| `ZT_WINDOW_ALERT` | `10:3` | user env | `setx` 2026-07-26 | `setx ZT_WINDOW_ALERT ""` |
| `ZT_TRIAGE_UI` | `1` | user env | `setx` 2026-08-01 | `setx ZT_TRIAGE_UI ""` |
| **`ZT_WARMUP_EXCLUDE`** | **`2`** | **user env** | **`setx` 2026-08-10 — THIS SESSION** | **`setx ZT_WARMUP_EXCLUDE ""`** + a new shell |

**Fourteen flags remain unset**, verified in user, machine and process scope after the
promotion. The three previously-live flags were **not disturbed**.

---

## 2. THE PER-FLAG TABLE — all fifteen, with every red ATTRIBUTED

Every suite failure below was **read in the test source**, per `FUTURE_WORK.md` §2.10's own
rule that a red under a flag must be attributed before it is counted against the flag.
Provenance is labelled on every number.

| # | flag | measured evidence | suite, attributed | cost unattended | decision | rollback |
|---|---|---|---|---|---|---|
| 1 | `ZT_WARMUP_EXCLUDE` | **REAL**, 94 captures / 2914 windows: FP 0.480 % → **0.073 %** window, 12.77 % → **2.13 %** capture; **REAL pages 2 → 1**; re-score reproduces 14 → 2 on 10 identity checks | **862/0 ON alone** (P2b); **897/0 ON alone TODAY** (§4) | 45.9 ms blind per capture; the k ≥ 3 hole | ✅ **PROMOTED at `2`** | `setx ZT_WARMUP_EXCLUDE ""` |
| 2 | `ZT_ALERT_WEBHOOK_URL` | **REAL** 2 delivered + 2xx receipted; **SYNTHETIC** control 1/1/1/1/1 | **897/0 ON alone** at a live receiver (P3 G8) | armed at a real pager, a benign 94-press session pages a human **at least twice** (pages ∈ [2, 14]); armed at a **dead** URL it blocks the serving loop 3 s per detection | ❌ **HELD** — §3 | `setx ZT_ALERT_WEBHOOK_URL ""` |
| 3 | `ZT_ALERT_CHANNELS` | `websocket` = the existing default, a measured **no-op**; `webhook` is the value that routes #2 | **CLEAN** — targeted **283/0**; the single full-suite red is the §2.9 wall-clock flake | a typo aborts `--serve`, and `--check` does not catch it | ❌ **HELD** — moves with #2 or not at all | `setx ZT_ALERT_CHANNELS ""` |
| 4 | `ZT_ALERT_POLICY` | **REAL** 3 → 0 false pages; **SYNTHETIC** 13/50 → 0/50; zero measured recall cost on 11 cohorts, +2..+4 windows latency | **6 reds: 2 GENUINE, 4 the documented raise** — §2.1 | **structural**: < 3 detected windows in any 10 is never paged **at any confidence**; a single-window deployment is silent outright | ❌ **HELD** — §2.1 | `setx ZT_ALERT_POLICY ""` |
| 5 | `ZT_TRIAGE_BAND` | **REAL** inert: 0/183 offline + 0/123 live; benign margins median 0.999999, min 0.4395 vs a 0.20 bound | **2 reds, both PROVENANCE ASSERTIONS** — §2.2 | changes the deployed decision function and quarantines **nothing** | ❌ **HELD** | `setx ZT_TRIAGE_BAND ""` |
| 6 | `ZT_TRIAGE_PERSIST` | `triage_persist_inert: true` alone | **adds 0 reds of its own** | no producer fires without #5 | ❌ **HELD** — if ever promoted, set it **FIRST** | `setx ZT_TRIAGE_PERSIST ""` |
| 7 | `ZT_RAW_FRONTEND` | **SYNTHETIC**: benign FP 0.0000 → **1.0000**, trace mean 1.5987 → −337.9858, 50/50 UNKNOWN | 5 reds, 4 genuine (`test_feature_extractor_v2`) + 1 wall-clock | catastrophic on a board-less host | ❌ **NEVER here** | `setx ZT_RAW_FRONTEND ""` |
| 8 | `ZT_BOARD_SERIAL` | registry loads since 2026-08-06; targeted **221/0** → suite-*admissible* | **11 reds: 10 genuine + 1 wall-clock** (`test_single_latency_under_target`) | arms the **same affine front-end** as #7 | ❌ **NEVER here** — correct only on a host wired to `210292B578F2A` | `setx ZT_BOARD_SERIAL ""` |
| 9 | `ZT_HSM_BACKEND` | `HSMBackendUnavailableError`; readiness **not ready** | **6 failed + 29 errors**, genuine | the root of trust cannot open | ❌ **NEVER until a token exists** | `setx ZT_HSM_BACKEND ""` |
| 10 | `ZT_HSM_PKCS11_LIB` | inert alone; read only by the `pkcs11` backend | **UNMEASURED alone** — no suite case exists | none alone; pointless alone | ❌ **NEVER until a token exists** | `setx ZT_HSM_PKCS11_LIB ""` |
| 11 | `ZT_PKI_STRICT` | every mTLS context on the dev root raises — **the feature**; `check_pki()` reports the anchor and expiry | **CLEAN — a NEW re-read, §2.3.** Targeted **283/0**; its one full-suite red is the same wall-clock flake P3 cleared `ZT_ALERT_CHANNELS` of | breaks `hw_sim`, by design | ❌ **HELD** — no CA to point at | `setx ZT_PKI_STRICT ""` |
| 12 | `ZT_PKI_CRL` | a **PATH, not a boolean**; `=1` raises `CRLUnavailableError` and **no TLS context builds at all** | **UNMEASURED at a valid path** | a truthy value **takes the listener down** | ❌ **NEVER as a truthy value; HELD as a path** | `setx ZT_PKI_CRL ""` |
| 13 | `GATEWAY_CA` | dev literal builds a context | **823/0 at dev literals; UNMEASURED at production values** | naming an uninstalled bundle → `FileNotFoundError` | ❌ **HELD** — procurement, not configuration | `setx GATEWAY_CA ""` |
| 14 | `GATEWAY_CERT` | as above | as above | as above | ❌ **HELD** | `setx GATEWAY_CERT ""` |
| 15 | `GATEWAY_KEY` | as above | as above | as above | ❌ **HELD** | `setx GATEWAY_KEY ""` |

### 2.1 `ZT_ALERT_POLICY` — the six reds SPLIT, and the split is the finding

**2 are genuine behaviour change, correctly pinned.** `test_process_trace_attack_fires_alert`
(in `test_ai_defense.py` and `test_ai_inference.py`) feeds a prediction with
`is_attack=True, window_alert=False` and asserts a page is raised. Under `consensus` that page
correctly does **not** happen. The tests are right and the flag is right; they simply describe
different products.

**4 are the documented raise, firing on a fixture.** The `test_window_alert.py` cases build
pipelines with `ZT_WINDOW_ALERT` deleted (`test_unset_leaves_the_pipeline_single_trace`),
opted out (`test_explicit_false_opts_out_even_when_the_env_is_set`), engine-incapable
(`test_engine_without_the_capability_is_reported_not_fatal`) or freshly constructed
(`test_10_3_reproduces_the_offline_campaign_behaviour`). `consensus` without an armed window
alert **raises rather than silently silencing alerting** — the advertised safety behaviour,
firing against a test fixture rather than against production, where `ZT_WINDOW_ALERT=10:3` is
live.

**Why it is held anyway.** Promoting it puts the done-gate ("suite ≥ 897/0 under the promoted
configuration") permanently out of reach, and the only route back to green is rewriting the two
genuine tests — the forbidden move. **That is the finding, not a reason to move a bar.** Its
case remains real and unspent: 3 → 0 false pages in the live record at zero measured
campaign-recall cost.

### 2.2 `ZT_TRIAGE_BAND` — its two reds are PROVENANCE ASSERTIONS, not product defects

`test_the_band_was_never_armed_on_the_host` and `test_the_band_stayed_process_scoped_in_r3`
each execute, literally:

```python
assert not os.environ.get("ZT_TRIAGE_BAND"), \
    "ZT_TRIAGE_BAND must stay unset on this host — arming is live traffic"
```

They pin the **committed claim** that §4.8 and item (4b) were measured process-scoped.
Promoting the band would not break the product — it would make two committed evidence claims
permanently false. Combined with the band's measured inertness on real silicon (0/183 + 0/123),
holding it costs nothing.

### 2.3 A SECOND FLAG CLEARED, by the same re-read P3 used

P3 §8 corrected `ZT_ALERT_CHANNELS` from breaker to clean by attributing its single red to the
§2.9 wall-clock flake. **The identical argument applies to `ZT_PKI_STRICT`:** its one
full-suite red is `test_handle_attack_dispatch[AttackType.COMBINED-isolate_device]` — the same
test id — and its targeted run is **283 passed / 0 failed**. No bar was moved; this is a
re-read of the same committed artefact.

**The honest breaker count is therefore 6 of 10, not 7 and not 8** (`band_persist` also carries
one instance of the flake, but it is a genuine breaker on the other two counts). The count has
now fallen twice by attribution, which is worth carrying: **a flag's suite red is guilty until
read.**

---

## 3. WHY THE WEBHOOK PAIR IS HELD — recorded so P5 does not re-litigate it

On the merits `ZT_ALERT_WEBHOOK_URL` is the **strongest** promotion candidate in the ledger: it
is the one flag that decides whether an unattended deployment can reach a person at all, and it
is suite-clean at 897/0 with the flag ON.

It is held for exactly one reason: **there is no durable endpoint on this host.** P3's receiver
was a test process on port 8971, started for that run and gone. Promoting the URL at a dead
destination is this project's signature defect — armed, with nothing at the other end — and it
is *worse* than inert, because dispatch is synchronous and blocks the serving loop for up to
**3 s per detection** while it times out.

Two facts established while deciding, which the next session should not have to rediscover:

1. **Validation is syntactic only.** `parse_webhook_url` checks scheme and netloc; it never
   probes reachability. A wrong-but-well-formed URL passes startup cleanly and fails at
   dispatch — counted (`alerts_delivery_failed`), never retried, queued or escalated (§2.12).
2. **Promoting it would make the test suite page a human.** P3's G8 receiver took **2** alerts
   from the suite's own dispatch tests. Whether a *dead* endpoint turns the suite red is
   **UNMEASURED** — G8 ran against a live receiver only.

**It becomes a one-line promotion the moment a real, durable endpoint exists**, together with
`ZT_ALERT_CHANNELS=webhook` — the pipeline default is `["websocket"]`, so the URL alone
delivers nothing. Both or neither.

---

## 4. THE `ZT_WARMUP_EXCLUDE` DECISION — TAKEN, IN PAGES, WITH BOTH SIDES

**Decided: PROMOTE at exactly `2`.** Taken by the user on the recommendation in
`P4_PLAN.md` §4. This discharges the obligation P5 is blocked on.

**Decided in PAGES, per P3 §4 — windows overstate the purchase.**

| | detections | **pages a human receives** |
|---|---|---|
| as deployed, flag unset | 14 | **2** (bound [2, 14]) |
| flag armed at `2` — **now live** | 2 | **1** (bound [1, 2]) |

All **REAL**, 94 benign captures / 2914 windows. The page counts are **lower bounds** — the
replay serves 2914 windows in 16.7 s against a 60 s time-keyed dedup, while 94 presses take
tens of minutes on the board.

**The window-level headline is largely already absorbed.** The 60 s dedup collapses 14 → 2
*before* the exclusion acts, so 0.480 % → 0.073 % is not what an operator feels; **2 → 1 pages**
is. The dedup-suppressed count of 12 and C1's `b = 12` are an **arithmetic coincidence**
(key-collapse vs position), not a correspondence.

**FOR.** It halves the false pages on the only REAL benign record this project has, and it
changes the character of the survivor: all 12 DPA false positives sit at `w = 0`, so the human
now gets the mid-capture FAULT rather than the w0 DPA misfire — P2's composition finding,
observed at page level. Unattended there is nobody to absorb a false alarm, and **every REAL
page in the record is a false positive**. Withholding acts *after* inference, so the raw verdict
survives for the operator on six runtime surfaces (`withheld_is_attack`, a WARNING naming class
and confidence, three counters, `describe()`): the blind window is **visible, not silent**.

**AGAINST, stated and not softened.** 45.9 ms of blind time per capture. A w0-onset attack that
persists pages at **w4 instead of w2**. And **an attack exactly 3 windows long starting at w0
never pages at all** — power-up is not an arbitrary moment for an attacker to choose. The
purchase is 2 → 1 on lower-bounded counts from a **replay**, whose timing is not real.

**`2` is the only evidenced value.** The 94-capture re-score exits 2 on n ≠ 2; any other count
is an unmeasured variant. `describe()` confirms `warmup_exclude_is_evidenced: true`.

**Consequence for P5, recorded now:** the flag is **promoted**, so P5 measures the *fixed*
system. A boundary count of 0 while the flag is set would mean the exclusion was **INERT** and
that P5 does not measure it — the harness records `ZT_WARMUP_EXCLUDE` in `deployed_flags`
whether set or unset, pinned by `test_the_live_run_records_the_flag_STATE_either_way`.

---

## 5. VERIFICATION — PERFORMED IN A NEW PROCESS, AND THE TRAP THAT ALMOST BIT

**`setx` did not reach this session's shell tree.** Immediately after the promotion the flag
read `user=[2]` but `proc=[]` — the shell and every child it spawns inherited the environment
block captured *before* the `setx`. Verifying in it would have read the old environment and
called it proof (`P4_PLAN.md` trap 2, live).

So verification was run under an environment **sourced from the registry hive** — Machine then
User, exactly the precedence a new logon process resolves — with all fifteen candidate
variables re-read and any not present in the hive **removed** from the block, so that no stale
value could survive into the check. The raw hive was also read directly:
`(Get-ItemProperty -Path HKCU:\Environment).ZT_WARMUP_EXCLUDE` → `2`.

**`describe()` in a fresh interpreter under that environment:**

```
warmup_exclude                        "2"
warmup_exclude_active                 true
warmup_exclude_windows                2
warmup_exclude_blind_ms_per_capture   45.9
warmup_exclude_is_evidenced           true
model_version                         "v6"          window_alert        "10:3"
raw_frontend        null              alert_policy        null
triage_band         null              triage_persist      null
alert_webhook       null              alert_webhook_armed false
```

**Every unauthorised flag reads null / false.** `python -m gateway --check` → **`ready: true`**.

---

## 6. GATES

| G | gate | result |
|---|---|---|
| G1 | `P4_PLAN.md` committed **before any `setx`** | **PASS** — `6a7827a` |
| G2 | per-flag table over all fifteen, reds **attributed** not counted | **PASS** — §2, with two flags re-read and cleared |
| G3 | the `ZT_WARMUP_EXCLUDE` decision **taken and recorded, in pages** | **PASS** — §4, both sides stated |
| G4 | the batch applied = exactly what the user authorised | **PASS** — one `setx`, one flag |
| G5 | verification in a **NEW process** | **PASS** — §5, environment sourced from the hive; the stale-block trap caught live |
| G6 | full suite **ALONE** under the promoted configuration | **PASS — 897 passed / 0 failed** (171.67 s). No wall-clock red; no re-run needed |
| G7 | five md5s unchanged | **PASS — ALL FIVE UNCHANGED**, before and after |
| G8 | deployed v5 artefacts | **PASS — 0 of 6 drifted**, verified against the **committed git blobs** (all six are tracked and `git status` is clean for `models/trained/`) — a stronger reference than a session-local backup |
| G9 | three live flags undisturbed | **PASS** — `v6` / `10:3` / `ZT_TRIAGE_UI=1` unchanged |
| G10 | every declined flag's reason recorded | **PASS** — §2, §3 |
| G11 | no bar, band or threshold re-tuned to make a flag promotable | **PASS** — the 60 s dedup, the 10:3 rung and the 0.20 band are untouched; two flags were cleared by **re-reading** committed evidence, never by relaxing a test |
| G12 | ledger + tick in `FUTURE_WORK.md` and `current_state.md` | **PASS** |

---

## 7. THE UNATTENDED READING

- **Alerting still cannot reach a person on this host.** The webhook is built, proven and
  **held** for want of a destination. Unattended, today's deployment raises alerts into a log
  line — which is not a smaller cost than paging a human, it is an **unmeasured** one. This is
  now a *configuration* gap, not an engineering one: one URL plus one channel value closes it.
- **The false pages that remain are halved, not eliminated.** On the REAL record the operator
  now receives **1** page per 94 benign presses instead of 2, and both are still false
  positives. The remaining page is the mid-capture FAULT that no warm-up rule reaches.
- **A new blind window is live, and it is visible.** 45.9 ms per capture is now unadjudicated
  in production. Six runtime surfaces say so, and a withheld detection logs a WARNING naming
  the class and confidence it would have paged on. **The hole is real:** an attack exactly 3
  windows long starting at power-up never pages.
- **Thirteen guardrails remain unset because they have nothing to point at** — no token, no CA,
  no second board, no producer. That is the ledger being honest, not incomplete.

---

## 8. WHAT CHANGED IN THE PROJECT'S CLAIMS

1. **The suite-breaker count falls again, 7 → 6 of 10** — `ZT_PKI_STRICT` cleared by the same
   attribution P3 applied to `ZT_ALERT_CHANNELS` (§2.3).
2. **`ZT_TRIAGE_BAND`'s reds are re-classified** from suite breakage to **provenance
   assertions** (§2.2) — it is not a defective flag, it is a flag whose promotion would
   falsify committed evidence.
3. **`ZT_ALERT_POLICY` is now known to be out of reach of the done-gate**, with the 2/4 split
   named (§2.1), so P5 need not re-derive it.
4. **The project has a fourth live flag**, and for the first time a promotion changed the
   *decision* behaviour of the deployed system rather than its plumbing.

---

**Terminal state: the batch is APPLIED — one flag promoted, fourteen held with reasons
recorded. Suite 897/0 ALONE under the promoted configuration. Five md5s unchanged. 0 of 6
drifted. P5 is next, in its own session.**

# LIVE-TRAFFIC GAPS — CLOSURE RESULT

Executed **2026-08-09**, same day the plan was opened (`LIVE_GAPS_CLOSURE_PLAN.md`, `d6f4f96`).
Closes the two pure-work items the standing-goal run left open, plus the two hazards it logged.

**NOTHING PROMOTED. No `setx` was issued. Five md5s unchanged before and after. No committed
number was recomputed, `CANONICAL_SIX` is untouched, nothing was pooled, and no bar, band or
threshold was changed (I5).** Everything here is offline: no board, no human press, no
retraining.

| | item | verdict |
|---|---|---|
| **G1** | P3's four dashboard payloads | **CLOSED — 4×200 in three configurations, with a 4×401 control** |
| **G2** | per-window margin pairing | **CLOSED — the pairing is REAL, and the band's payout is still NO** |
| **G3** | `timing.csv` duplicate-index hazard | **CLOSED — producer advances, consumer detects** |
| **G4** | untracked throwaway queue sqlite | **CLOSED — ignored, never committed** |
| **G5** | the pre-existing docstring-guard suite failure | **CLOSED — the guard is docstring-aware, positive- and negative-controlled. First 0-failure suite in the project's record: 773 / 0** |
| — | §2.6 HSM · §2.8 second board · §2.9 ILA clustering | **STILL OPEN — hardware or money, by construction** |

---

## 1. G1 — the four dashboard payloads

### 1.1 The committed diagnosis was incomplete, and the missing half is decisive

`LIVE_TRAFFIC_RESULT.md` §5.1 recorded the cause as "the helper minted a fresh cert instead of
reusing the token the run already held", and drew the rule *grab the token at start-up and carry
it*. **Carrying is necessary but not sufficient, and the arithmetic settles it:**

```
core/zerotrust/auth_engine.py:32   TOKEN_TTL_SECONDS = 900        # 15 minutes
auth success  13:20:15   ·   dashboard probe  13:55:31   →   gap 2116 s
```

A carried token would have been **expired for 1216 s** by the time P3 ran. On that run the
payloads were unreachable **by either route** — re-minting failed on the certificate, and
carrying alone would have failed on `exp`. The corrected rule is **carry *and* refresh**: mint
once through the in-process `IdentityManager`, then exchange the still-valid token at
`POST /api/v1/auth/refresh` *before* it ages out, not on a 401 (refresh requires a valid token,
so waiting for the 401 is already too late). Pinned by
`test_token_ttl_is_shorter_than_the_live_run_probe_gap`, which fails loudly if the TTL is ever
raised past the gap so the reasoning cannot rot.

### 1.2 P1.0 — the committed script DOES reproduce the 4×401, and the mechanism is expiry

`models/robustness/live_traffic_run.py` as committed takes `hdrs = bearer()` **once** at `:477`
and passes it to `dashboard_snapshot(hdrs)` at `:707`, *after* the follow loop; `DEVICE_ID` is
`nexys_a7_50t_real`; and the string `dev_live_p3_probe` appears in **no tracked `.py` file**.

The first reading of that was "the committed script carries its token, so the 4×401 is not
reproducible from the repository". **That is wrong, and §1.1's own arithmetic refutes it.** The
committed code mints at `:477` (13:20:15) and probes at `:707` (13:55:31) — **2116 s later,
against a 900 s TTL**. So the committed script, run for *any* session longer than 15 minutes,
returns exactly the recorded `"missing or invalid bearer token"`. **Expiry is not a
counterfactual here; it is the actual mechanism behind the committed `dashboard_live`.**

What is *not* in the repository is the `dev_live_p3_probe` re-mint fallback that fired at the
same second (`AUTH cert_invalid`, 13:55:31). So the honest statement is: **the committed script
reproduces the 4×401 by expiry, and the `cert_invalid` line shows an uncommitted re-mint
fallback also ran and also failed.** Two independent failures, one of them still in the tree —
which is why the fix is **carry AND refresh** rather than either half alone.

### 1.3 What was retrieved

`models/robustness/dashboard_payload_probe.py` → `models/robustness/reports/dashboard_payloads.json`.
Three snapshots, **each in its own interpreter**, because the band, the persist flag and the
front-end are all resolved once inside `@lru_cache(maxsize=1)` singletons — reconfiguring them
in-process is the exact silent no-op that cost §4.8 L3 a run.

| mode | configuration | cohort | `http_status` | mints | queue |
|---|---|---|---|---|---|
| **A — DEPLOYED** | `v6` + `10:3` + `ZT_TRIAGE_UI=1`, band **and** persist UNSET | none | **4×200** | 1 | **0 rows** |
| **B — POSITIVE CONTROL** | persist FIRST, then band at the deployed `0.0:0.20` | **SYNTHETIC** `benign_vripple_s1.0`, 2048 traces | **4×200** | 1 | **178 rows** |
| **C — REPLAY** | same armed configuration, registry-rung front-end | **REAL** — the 25 committed captures, 775 windows | **4×200** | 1 | **0 rows** |

**The 200s mean something because of the control.** The same four endpoints called **without a
token** return **4×401 in all three modes**. Authentication is enforced live — the finding P3
did establish — and it is now established alongside the payloads rather than instead of them.

**Mode B reproduces item (4)'s Gate A2 exactly: 178 of 2048.** So mode A's and mode C's empty
queues are *interpretable*: the producer is alive, the band is armed, and it simply has nothing
to quarantine. That is the arm §4.8 originally lacked, now attached to a payload an operator
can actually see.

### 1.4 §5.4's three UI guarantees are now OBSERVED, not read from source

`LIVE_TRAFFIC_RESULT.md` §5.4 asserted these from code. All three are now present in a retrieved
payload, checked on named keys rather than a substring search over the blob (a check that
matched `"block"` anywhere would pass on a payload saying the opposite):

- **AM-CPA exclusion, stated in the frame** — `not_covered`: *"The uncertainty band catches
  0.000 of AM-CPA … An empty queue is NOT evidence of no AM-CPA activity."*
- **Quarantine is not block** — `quarantine_is_not_block`: *"Quarantined traffic is observed,
  logged and flagged while still being served."*
- **Band provenance is SYNTHETIC** — `data_provenance`: *"band measured on SYNTHETIC cohorts
  (vlsi/reports/triage_band_verify.json)"*.

### 1.5 What the operator view actually shows

`system_health` in the deployed mode: `model_version v6`, `models/trained/zerotrust_ai_v6.tflite`,
backend `tflite`, `feature_dim 88`, `n_classes 9`, `open_set true`, `model_accuracy 0.9969`
(sourced, `metrics.single_trace_accuracy`), guardrails `window_alert 10:3 active`,
`raw_frontend_active false`, rollback `ZT_MODEL_VERSION=v1`. In mode C `/metrics` reports the
front-end armed through the registry — `source registry`, `serial 210292B578F2A`,
`gain 0.118844`, `mu_dev 2859.0` — the same constants the live run measured.

---

## 2. G2 — pair margin to window

`models/robustness/margin_window_pairing.py` → `models/robustness/reports/margin_window_pairing.json`.
An offline re-score of the 25 **committed** capture CSVs through the live objects, with the
registry-rung front-end armed and the band **UNSET**, i.e. the deployed configuration the live
run served — and with the **per-window arrays persisted** rather than their reductions. That is
the harness lesson from the live run, applied at the first opportunity.

### 2.1 The faithfulness gate — PASS, exactly

Before any analysis: **775 windows, `NO_ATTACK` 770 / `FAULT` 4 / `DPA` 1, `allow` 770 /
`block` 5**, and every capture's `margin_min` and `margin_median` identical to
`live_traffic_windows.jsonl` at the committed 6 dp. Zero diffs. The alert stream reproduced too,
down to the confidences (0.89 / 0.55 / 0.94 / 0.66 FAULT, 0.93 DPA) and the same two dedup
suppressions. **The re-score describes what the gateway actually did**, so the arrays below are
evidence rather than a second opinion.

### 2.2 Q1 — the pairing is REAL at window granularity

| capture | window | class | conf | margin | rank in capture |
|---|---|---|---|---|---|
| `run17.csv` | **15** | FAULT | 0.5495 | **0.099563** | **0** of 31 |
| `run34.csv` | **1** | FAULT | 0.6552 | **0.411204** | **0** of 31 |
| `run15.csv` | **0** | FAULT | 0.8948 | **0.816687** | **0** of 31 |
| `run38.csv` | **0** | DPA | 0.9314 | **0.895640** | **0** of 31 |
| `run27.csv` | **30** | FAULT | 0.9433 | **0.903112** | **0** of 31 |

**Every one of the five false positives IS the lowest-margin window of its own capture** — 5 of
5, rank 0 in each. Under the null that the FP window is uniform over its capture's 31 windows,
that is `p = 3.49e-8`. The correlation the live run could only state at capture granularity
survives the sharpening.

**And the live run's own caveat was too weak, in the direction that favours the finding.** It
recorded that "three low-margin captures (run36, run01, run24) had no FP". They are in fact the
**6th, 7th and 8th** lowest — the five FP captures occupy the **five lowest** `margin_min` ranks
of all 25, strictly and without a tie (`p = 1/C(25,5) = 1.88e-5`). Corrected here rather than
left standing.

**A third observation, corroborating and not new:** three of the five FP windows sit at position
0 or 1 (`run15` w0, `run38` w0, `run34` w1) — consistent with the start-of-campaign step
confirmed by item (4b)/R3, whose mechanism remains uninstrumented and unclaimed. The other two
(w15, w30) are not, so position does not explain the set.

### 2.3 Q2 — and the band still would not have caught them

This is the half the live run guessed optimistically, and it does not hold.

| | margin **< 0.20** | margin ≥ 0.20 |
|---|---|---|
| **predicted attack** (the 5 FPs) | **1** | **4** |
| **predicted benign** (770 windows) | **0** | **770** |

- **Only 1 of the 5 FPs is inside the band on margin** — `run17` w15 at 0.0996. The other four
  sit at 0.41 – 0.90, far above the 0.20 bound.
- **As deployed the band reaches none of them: `quarantined_as_deployed` = 0.** `decide()`
  short-circuits on `is_attack` **before** the band, so an attack-predicted window is a hard
  block and can never be quarantined — the committed §4 finding, now confirmed on the arrays.
  Mode C of G1 shows the same thing from the other end: with the band genuinely **armed**, the
  same 775 windows produced **0 queue rows**.
- **0 of 770 benign windows fall below the bound.** Margin distribution over all 775:
  min 0.0996, p01 0.9882, p05 0.999988, median 0.999999, max 1.0.

**So `LIVE_TRAFFIC_RESULT.md`'s reading — "first live signal that an armed band would not be
inert on the windows that matter" — is CORRECTED here.** The low-margin windows *are* the wrong
windows (Q1 holds, strongly), but the band as deployed cannot reach them, and even ignoring the
short-circuit it would reach 1 of 5. **§4.4's payout stays NO**, in agreement with §4.8's
finding rather than against it.

The benign side is the other half of that: **0 of 770 additional real benign windows below the
bound**, which extends §4.8's `0/183 offline + 0/123 live` with 770 more and does **not**
recompute either. The band remains **correct and inert on real benign silicon**. **No threshold
was tuned in response to any of this** (I5).

### 2.4 What this does not establish

Five positives, one board, benign traffic only. A correlation is not a mechanism, and the
depressed margin may as easily be a *consequence* of the misclassification as a cause of it —
nothing here separates those. It says nothing about attacked traffic, which the project still
has no real capture of (item (4), closed NEGATIVE for structural reasons).

---

## 3. G3 — the duplicate block index

Blocks 1 and 2 of the standing-goal campaign both started at index 1, so `timing.csv` carried
40 rows over run numbers 1–20 with duplicates while the consumer's `seen` set is keyed on the
run number and the producer writes `run<NN>.csv` **by name**. It audited clean — by luck. Two
good arms on one number would have overwritten a capture and hidden a window, silently, in both
processes.

Fixed on both sides:

- **Producer** (`vlsi/syn/vivado/v84_ila_livetraffic.tcl`): before arming, the block reads
  `timing.csv`, and if any index in `[START, START+NRUNS)` is already used it **advances `START`
  past the highest logged run** and says so loudly. Auto-advance rather than abort — the
  operator is at the board with the budget already agreed, and the correct index is arithmetic.
- **Consumer** (`models/robustness/live_traffic_run.py`): `duplicate_run_numbers()` audits the
  log and distinguishes the two shapes — a number re-used by an arm that never produced a CSV is
  **harmless**; two rows for one number that both reached a readback is a **collision**, meaning
  one capture is gone. The audit is written into every future run's report rather than being
  performed by hand after the fact.

## 4. G4 — the untracked sqlite

`models/robustness/reports/live_traffic_queue.sqlite` and the probe's `dashboard_probe_*.sqlite`
are throwaway queue DBs. **Decision: ignored, never committed.** A binary sqlite in git is a
merge hazard with no audit value — the queue's *content* is already reported in the JSON beside
it. `.gitignore` updated; `git status` is clean at close.

---

## 5. Gates and verification

| gate | result |
|---|---|
| G1 — four payloads retrieved | **4×200 in all three modes**, `dashboard_payloads.json` |
| G1 — auth still enforced | **4×401 unauthenticated, all three modes** |
| G1 — never a second mint | `mints == 1` in every mode, asserted |
| G2 — faithfulness | **PASS**, zero diffs over 25 captures / 775 windows |
| G2 — arrays persisted | 775 per-window records, test-pinned |
| G3 | producer guard + consumer audit, both test-pinned |
| G4 | ignored, tree clean |
| five md5s | **ALL FIVE UNCHANGED** before and after (`vlsi/sca/ep2_guard.py`) |
| G5 — guard is docstring-aware, both controls | **773 passed / 0 failed** — see §6, §7 |

## 6. G5 — the pre-existing suite failure, taken IN scope after all

The plan scoped this **out**: it came from the §3 v7 session, not the live run. That was the
wrong call against the user's actual rule for this session — *close everything that does not
need hardware* — and this needs none. Taken in.

**The defect.** `test_no_unlabelled_verification_disabling_call_remains` is a line regex over
every tracked `.py`/`.sh`/`.ps1`. It fired on **prose**: `tests/security/test_pki_issuance.py`
documents, in its module docstring, why two integration files had once called
`tls_insecure_set(True)` — a defect that is **closed**. The suite went red on a file containing
no call at all.

**Both previously-recorded fixes stay rejected**, and for the reasons recorded: relaxing
`DANGEROUS` edits a security gate to suit one file, and adding `dev-only` to the prose defeats
the guard by keyword on documentation. **The fix applied is the third one, the one the §3
session itself named: teach the guard to tell code from prose.** `_docstring_line_numbers()`
parses each `.py` with `ast` and exempts the lines of **module, class and function docstrings
only** — deliberately *not* every string literal, because a non-docstring string can still be
executed (`eval`, a shell command, a template), and exempting those would widen the hole the
guard exists to close. `.sh`/`.ps1` are unchanged.

**A guard that has only ever run over a clean tree is not known to detect anything**, so the
gate's body is now a callable and carries both controls:

- **positive** — a real `requests.get(..., verify=False)` **directly below** an exempted
  docstring is still caught, at the right line; plus `tls_insecure_set(True)`, `CERT_NONE` and
  `check_hostname=False`;
- **negative** — the actual file that exposed the defect scans clean, with an assertion that
  fails if the motivating prose is ever deleted (which would make the test vacuous).

## 7. Suite

Run **alone** (the two `test_single_latency_under_target` tests are wall-clock and
load-sensitive). Baseline at HEAD was **761 passed / 1 failed**.

**Result: 773 passed / 0 failed** (761 + **12 ADDED** — 9 for G1–G4, 2 controls and the
now-passing gate for G5; none deleted, skipped, xfailed or relaxed). **This is the first
0-failure full-suite run in the project's written record** — §2.7's "762 / 0" was recorded in
good faith but before `git add` made the offending file visible to the guard.

## 8. What is left on the backlog

**Three items, all gated on money or hardware, exactly as before:**

- **§2.6 Real HSM** — procurement. The root of trust is software-emulated.
- **§2.8 Fleet silicon evidence** — a **second** board. (The first one's serial is recorded and
  is the registry key.) Item (4)'s P1–P4 gear ride on this same funding decision.
- **§2.9 ILA pre-trigger and wedge clustering** — apparatus only, and worth doing **only** if a
  future campaign turns out to be *arm*-limited rather than press-limited. It was not.

**There is no unblocked pure work left in `FUTURE_WORK.md`.** The order therefore hands to the
**batched promotion** (`PROMOTION_DECISION.md`), which was deferred until every item was worked
— that condition is now met. The **ESP32 leg remains explicitly out of scope**, a future thing
by the user's instruction.

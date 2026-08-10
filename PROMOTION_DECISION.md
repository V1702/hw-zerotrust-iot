# THE BATCHED PROMOTION DECISION — close-out item (2)

> ## ✅ THE BATCH WAS APPLIED 2026-08-10 — SEE `P4_RESULT.md`
>
> This document is **historical from here down.** §10's answer (a) said the batch step means
> *re-opening this document and re-deriving each row rather than citing it* — that was done in
> `P4_PLAN.md` (`6a7827a`), committed before any `setx`, over **fifteen** flags rather than the
> eight ruled on here.
>
> **Outcome: ONE flag promoted — `ZT_WARMUP_EXCLUDE=2`** (a flag that did not exist when this
> document was written). **Fourteen held, each reason recorded** in `P4_RESULT.md` §2–§3.
> **Live is now four flags:** `ZT_MODEL_VERSION=v6`, `ZT_WINDOW_ALERT=10:3`, `ZT_TRIAGE_UI=1`,
> `ZT_WARMUP_EXCLUDE=2`. **§12's live-state table is SUPERSEDED**; every §1 verdict on the
> original eight was **re-derived and upheld** — all eight are still unset.
>
> Two rows here are corrected by P4 re-reading committed evidence, not by moving a bar:
> `ZT_PKI_STRICT` is **suite-clean** (breaker count 7 → **6 of 10**), and `ZT_TRIAGE_BAND`'s
> suite reds are **provenance assertions** pinning the process-scoped claim, not defects.

**Prepared 2026-08-06.** Nothing in this document has been promoted. No `setx`
was run. Every measurement below came from a **process-scoped** child
environment; rollback was process exit.

**This document asks for a go/no-go. It does not take one.** §10 is the question.

Evidence generated for this decision, both NEW files, nothing overwritten:

| artefact | what it holds |
|---|---|
| `vlsi/reports/promotion_flag_probe.json` | 12 scenarios, each a fresh interpreter with one candidate flag set: `describe()` delta, `gateway --check` verdict, HSM/PKI/alert/queue resolution, benign FP where the flag can move it |
| `vlsi/reports/promotion_suite_under_flag.json` | the admissibility check — does the flag regress the test suite when it is present in the shell |

Scripts: `models/robustness/promotion_flag_probe.py`,
`models/robustness/promotion_suite_under_flag.py`. Both are READ-ONLY: no
training, no weights touched, no tracked artefact rewritten. **Five frozen md5s
verified before and after every run, all five unchanged.**

**All cohorts in this document are SYNTHETIC.** The real-silicon numbers quoted
are cited from `TRIAGE_BAND_LIVE_RESULT.md` and are labelled REAL where they
appear. No new silicon was captured for this decision.

---

## 1. The verdict in one table

Eight flags are unset. **The recommendation is to promote none of them today.**

> **AMENDMENT — E4, P1 easy sweep, 2026-08-09. The unset set is THIRTEEN, not
> eight.** The eight below were the whole set when this table was written; five
> more have been added by later work and had **no probe scenario at all** until
> now, which means the batched promotion (P4) would otherwise have been decided
> over a subset. The eight verdicts below are unchanged. The five additions,
> measured today into `vlsi/reports/promotion_flag_probe.json`:
>
> | flag | measured today | verdict |
> |---|---|---|
> | `ZT_ALERT_POLICY` | resolves to `any` / `consensus`; a misspelling raises `AlertPolicyError` at resolve time, which is the safe direction | **HOLD** — this is P3's flag, and P3 must first prove an alert reaches a human |
> | `ZT_PKI_CRL` | **it is a PATH, not a boolean.** `ZT_PKI_CRL=1` — the spelling a batch would naturally guess — raises `CRLUnavailableError` and **no TLS context can be built at all**. There is no CRL artefact in this repo, so the valid-path case is not measurable here | **NEVER as a truthy value.** A batched `setx ZT_PKI_CRL 1` takes the listener down |
> | `GATEWAY_CA` | resolves; the dev bundle exists and a context builds from it | **HOLD** — procurement, not configuration |
> | `GATEWAY_CERT` | as above | **HOLD** |
> | `GATEWAY_KEY` | as above | **HOLD** |
>
> Naming a production bundle that is not yet installed (`mtls_paths_missing`)
> fails with `FileNotFoundError` from the resolved paths — so these three must
> be promoted **after** the material is on the host, never in the same batch as
> the flags that only need a decision.
>
> A probe defect was fixed to get these numbers: `probe_pki` built its contexts
> from the hard-coded `certs/ca.crt` regardless of what `GATEWAY_*` was set to,
> so every mTLS scenario reported "context built" and measured nothing. It now
> also builds from the **resolved** paths (`context_from_resolved`). Both probe
> scripts now strip `GATEWAY_*` from the child environment alongside `ZT_*`.

| flag | verdict | one-line reason | rollback |
|---|---|---|---|
| `ZT_TRIAGE_BAND` | **HOLD** | admissible, and measured **inert** — 0/183 offline + 0/123 live REAL benign windows. Promoting it changes inference behaviour and buys nothing while nothing serves traffic | `setx ZT_TRIAGE_BAND ""` |
| `ZT_TRIAGE_PERSIST` | **HOLD** (with the band, never before it) | harmless alone and self-labelled `triage_persist_inert: true`, but pointless alone — no producer fires without the band | `setx ZT_TRIAGE_PERSIST ""` |
| `ZT_RAW_FRONTEND` | **NEVER on this host** | re-derived today: benign FP **0.00 → 1.00**, trace mean 1.5987 → **−337.9858**, 50/50 → UNKNOWN | `setx ZT_RAW_FRONTEND ""` |
| `ZT_BOARD_SERIAL` | **NEVER on this host** ~~— and its registry entry is **broken**~~ (registry **repaired** 2026-08-06 — see the amendment below §5) | ~~the only registry key resolves to a file that is not a calibration and raises `KeyError: 'mu_dev'`; `gateway --check` goes **not ready**~~ → the registry now loads and reads `ready: true`; the flag is **suite-admissible**. It stays HOLD for the *original* reason only: it arms the affine front-end, which is catastrophic on this board-less host. See §5 | `setx ZT_BOARD_SERIAL ""` |
| `ZT_HSM_BACKEND` | **NEVER until a token exists** | `HSMBackendUnavailableError` (PyKCS11 absent); readiness **not ready**; targeted suite **1 failed + 25 errors** | `setx ZT_HSM_BACKEND ""` |
| `ZT_HSM_PKCS11_LIB` | **NEVER until a token exists** | inert alone; only read by the `pkcs11` backend, which cannot open | `setx ZT_HSM_PKCS11_LIB ""` |
| `ZT_PKI_STRICT` | **not until a real CA exists** — but no longer *inadmissible* | every mTLS context on the dev root raises, which is the feature. ~~**regresses the suite** (`test_mtls_handshake_simulation`)~~ **— FIXED 2026-08-08 (§2.7 P2): suite-clean, 0 failed with the flag set.** That test was an unlabelled dev-PKI test; it now runs on an ephemeral non-dev CA and is proven *under* strict mode | `setx ZT_PKI_STRICT ""` |
| `ZT_ALERT_CHANNELS` | **HOLD** | the only safe value is `websocket`, which is already the default — a measured **no-op** with a startup-abort failure mode attached | `setx ZT_ALERT_CHANNELS ""` |

Plus one candidate that is **not a flag**: `_v5i16b_g3fz_ep2` — §8. Verdict:
**carry, do not adopt here.**

**Rollback caveat that applies to every row:** `setx` only affects processes
started *after* it. Rollback is `setx <VAR> ""` **plus a new shell**. `setx VAR ""`
leaves an empty-string value in the user hive rather than deleting the key; every
flag in this project treats empty as unset (`resolve_backend`, `parse_triage_band`,
`default_alert_channels`, `resolve_raw_frontend_path` all strip-and-test), so this
is a true rollback and not a half-state. To remove the key outright:
`Remove-ItemProperty -Path HKCU:\Environment -Name <VAR>`.

---

## 2. Why "promote nothing" is the honest answer, not a dodge

The batching rule (§6.2) says promotions go live **together at the end of the
programme**. This is item (2) of six. Items (3) queue volume, (4) an attacked
board capture, (5) the optional ep2 re-graft and (6) live traffic are still
ahead. **The end of the programme is item (6), not today.**

So the question is not "which flags are ready?" but "which flags earn their
behaviour change *now*, on a host that serves no traffic?" Measured against that:

* **Five of the eight depend on hardware or infrastructure that does not exist** —
  a PKCS#11 token, a production CA, a board wired to this host. Setting them
  produces a loud, correct failure. That is the design working, not a promotion.
* **Two are the triage pair, and they are measured inert on the only real
  substrate this project has.** REAL: 0/183 offline and 0/123 live windows
  quarantined; real benign margins median 0.999999, min 0.4395, against a 0.20
  bound (`TRIAGE_BAND_LIVE_RESULT.md`). Arming them today changes the deployed
  decision function and quarantines **nothing**.
* **One is a no-op** (`ZT_ALERT_CHANNELS=websocket` resolves to exactly the
  existing default) that carries a startup-abort failure mode as its downside.

A batch that promotes nothing is the correct outcome here. Every flag's rollback
stays one line, and each can be promoted independently the moment its gate is
answered — §9 says which gate that is for each.

---

## 3. `describe()` before and after — the regression check

**With all eight unset — this is today's live state, measured, not asserted:**

```json
{
  "raw_frontend": null, "raw_frontend_active": false, "raw_frontend_error": null,
  "window_alert": "10:3", "window_alert_active": true, "window_alert_error": null,
  "window_alert_size": 10, "window_alert_threshold": 3,
  "triage_band": null, "triage_band_active": false, "triage_band_error": null,
  "triage_persist": null, "triage_persist_active": false,
  "triage_persist_inert": false, "triage_persist_error": null,
  "model_version": "v6", "model_path": "models/trained/zerotrust_ai_v6.tflite",
  "artefact_exists": true, "backend": "tflite",
  "feature_version": 2, "feature_dim": 88, "n_classes": 9, "open_set": true,
  "rollback": "ZT_MODEL_VERSION=v1"
}
```

**This is the first thing to run if anything looks off.** With every flag unset it
is byte-identical to the pre-D baseline, and `verify_workstream_d.py` asserts
exactly that against its `DESCRIBE_BASELINE`.

```powershell
python -c "import json,core.model_registry as m; print(json.dumps(m.describe(), indent=2))"
```

**What each flag adds (measured deltas, nothing else changes):**

| flag set to | keys that change |
|---|---|
| `ZT_TRIAGE_BAND=0.0:0.20` | `triage_band` → `"0.0:0.20"`, `triage_band_active` → `true`, **new** `triage_band_conf_lo` 0.0, `triage_band_margin_lo` 0.2 |
| `+ ZT_TRIAGE_PERSIST=1` | `triage_persist` → `"1"`, `triage_persist_active` → `true` |
| `ZT_TRIAGE_PERSIST=1` **alone** | as above **plus `triage_persist_inert` → `true`** — the code says so itself |
| `ZT_BOARD_SERIAL=nexys-a7-50t-dev` | `raw_frontend` → the registry path, `raw_frontend_source` → `"registry"`, `raw_frontend_serial`, and **`raw_frontend_error: "KeyError: 'mu_dev'"`** |
| `ZT_RAW_FRONTEND=<calibration>` | `raw_frontend_active` → `true`, `raw_frontend_source` → `"explicit"`, `raw_frontend_gain` 0.118844, `raw_frontend_mu_dev` 2859.0 |
| `ZT_HSM_BACKEND`, `ZT_HSM_PKCS11_LIB`, `ZT_PKI_STRICT`, `ZT_ALERT_CHANNELS` | **nothing — `describe()` stays byte-identical.** These four are invisible there; their state shows up in `gateway --check` (HSM) or nowhere at all (PKI, alerts) |

That last row is a hazard worth naming: **`describe()` is not a complete flag
audit.** Two of the five D flags (`ZT_PKI_STRICT`, `ZT_ALERT_CHANNELS`) change
behaviour without appearing in it *or* in readiness. Read the environment
directly, not only `describe()`.

---

## 4. The admissibility check — does the flag survive being in the shell?

`setx` puts a flag in **every** new shell, including the one that runs `pytest`.
Workstream C set the precedent when `ZT_WINDOW_ALERT=10:3` was promoted: the full
suite was re-run **with the flag set**, before the `setx`.

Targeted run, 218 tests over the security / identity / triage surface
(`vlsi/reports/promotion_suite_under_flag.json`):

| flag in the shell | result |
|---|---|
| *(control — today's live env)* | **218 passed** |
| `ZT_TRIAGE_BAND=0.0:0.20` | **218 passed** |
| `ZT_TRIAGE_BAND` + `ZT_TRIAGE_PERSIST=1` | **218 passed** |
| `ZT_ALERT_CHANNELS=websocket` | **218 passed** |
| `ZT_PKI_STRICT=1` | ~~**1 failed** — `tests/unit/test_zerotrust.py::test_mtls_handshake_simulation`~~ **→ 0 failed, re-measured 2026-08-08 (§2.7 P2).** Targeted run **283 passed / 0 failed** with the flag set; `vlsi/reports/promotion_suite_under_flag.json` regenerated, and the targeted set was widened to include the four new PKI test files so the run actually exercises what the flag governs |
| `ZT_HSM_BACKEND=pkcs11` | **1 failed, 25 errors** — the whole `tests/unit/test_hsm.py` surface |
| `ZT_BOARD_SERIAL=nexys-a7-50t-dev` | **1 failed** — `test_alert_channels.py::test_start_monitoring_passes_the_configured_channels_through` (the pipeline cannot build: the calibration will not load) |

**Full suite**, same file under `control_live_env` / `band_persist` (the targeted
rows are preserved there prefixed `targeted__`):

| shell env | full suite |
|---|---|
| control — today's live env | **641 passed, 0 failed** (116.1 s) |
| `ZT_TRIAGE_BAND=0.0:0.20` + `ZT_TRIAGE_PERSIST=1` | **641 passed, 0 failed** (110.1 s) |

So the triage pair clears the Workstream C precedent in full: the suite does not
move with the flags in the shell. The known load-sensitive flake
(`test_single_latency_under_target`) did not fire in either run; if it does, re-run
it in isolation and **do not relax the bar**.

**Three flags are inadmissible on the suite alone.** Invariant 9 — "the suite is
641 passed / 0 failed, never regress it" — settles `ZT_PKI_STRICT`,
`ZT_HSM_BACKEND` and `ZT_BOARD_SERIAL` without any further argument. Promoting
them would either regress the suite or force tests to be relaxed around them,
which is the thing this project does not do.

---

## 5. A DEFECT FOUND WHILE DOING THIS — `config/boards.yaml` is mis-pointed

Not a promotion question, but it was found here and it blocks items (3) and (4),
so it is recorded rather than left in a probe artefact.

`config/boards.yaml` maps its one entry as:

```yaml
nexys-a7-50t-dev:
  calibration: vlsi/reports/v5rs_raw_frontend_zerotrust_ai_v6.json
```

That file is the **RF-1..RF-8 gate report**, not a calibration. Its top-level keys
are `phase, model, model_md5_before, …, regimes, limitations`. The actual
calibration artefact is `vlsi/reports/frontend_calibration.json`, whose keys are
`board_serial, mu_dev, sd_dev, sd_eff, sd_floor, gain, …`.

Measured consequence of `ZT_BOARD_SERIAL=nexys-a7-50t-dev`:

* `describe()` → `raw_frontend_error: "KeyError: 'mu_dev'"`, `raw_frontend_active: false`
* `python -m gateway --check` → **rc 1, `ready: false`**, `ai_model ok: false`
* the front-end is **not** applied — it fails closed, which is the right direction

So **D6's registry has never been exercised end to end.** Its unit tests cover the
resolution *order* and the refusal-to-guess, not the loadability of the artefact
the one real entry names.

Two further mismatches in the same entry:

* the registry key is the logical name `nexys-a7-50t-dev`, while
  `frontend_calibration.json` records `board_serial: "Digilent 210292B578F2A"` —
  setting **that** (the only hardware serial recorded anywhere in the repo)
  yields `UnknownBoardError: … Known boards: nexys-a7-50t-dev` and readiness
  `false`. Both spellings fail, for different reasons.
* `current_state.md` already notes §2.8's "no hardware serial recorded anywhere"
  is wrong in wording; this is where the real serial lives.

~~**Not fixed here** — repairing it means pointing the entry at
`frontend_calibration.json`, deciding which spelling of the serial is canonical,
and re-verifying on the board. That is board work, and it belongs to item (3)/(4)
where a host is actually wired to silicon.~~ **It must be fixed before
`ZT_BOARD_SERIAL` is ever the mechanism that arms the front-end on a capture
host** — otherwise that host will read `ready: false` and nobody will know why.

### AMENDMENT 2026-08-06 — FIXED, and the sentencing above was wrong

The user directed this be repaired **before** item (3), and that was the right
call: almost none of it was board work. `BOARDS_YAML_FIX_PLAN.md` §1 supersedes
the struck paragraph. The calibration artefact was already in the repo, and so
was the serial — going into scarce board time with a registry that had never
loaded would have spent the hardware session on config debugging.

What changed (`config/boards.yaml`, `tests/unit/test_board_registry.py`):

* the entry now points at **`vlsi/reports/frontend_calibration.json`**;
* it is keyed on the **real JTAG serial `210292B578F2A`**, recorded at
  `vlsi/sca/v5rs_bridge.py:104` — nothing was invented, and this document's own
  claim that no serial was a registry key stands corrected in the other
  direction: the serial existed, the registry just never used it.
  `nexys-a7-50t-dev` is retained as an alias on the same calibration;
* **three tests added**, none removed. The decisive one is
  `test_every_shipped_board_calibration_actually_loads` — the shipped test
  asserted the file **existed**, which any JSON in the repo satisfies.

Measured, child-process scoped, nothing `setx`-ed
(`vlsi/reports/boards_yaml_fix.json`):

| | before | after |
|---|---|---|
| `raw_frontend_error` | `KeyError: 'mu_dev'` | **`None`** |
| `raw_frontend_active` | `false` | **`true`** |
| `gateway --check` | rc 1, `ready: false` | **rc 0, `ready: true`** |
| targeted suite under the flag | 217 passed, **1 failed** | **221 passed, 0 failed** |

The suite total moved 218 → 221 because this fix **adds** 3 tests; the control
run moved identically, so the flag is now suite-neutral. Five md5s unchanged,
`verify_workstream_d.py` **4/4 with `describe_baseline` diffs `[]`** — the
unset payload is untouched, as Gate D6 requires.

**Consequence for §1: `ZT_BOARD_SERIAL` is no longer inadmissible on invariant 9.**
It remains **HOLD**, for the reason that was always the real one — on a host with
no board, arming the affine front-end inverts the defect it corrects. It becomes
promotable on a host wired to `210292B578F2A`, i.e. at item (3)/(4).
**Nothing was promoted here; `ZT_BOARD_SERIAL` is still unset.**

---

## 6. Ordering and dependencies

Only one dependency exists among the eight:

> **`ZT_TRIAGE_PERSIST` is inert without `ZT_TRIAGE_BAND`.** The producer
> (`MonitoringPipeline.process_trace`) only calls `_persist_quarantine` when
> `prediction["decision"] == "quarantine"`, and `decide()` can never return
> `quarantine` with the band unset.

**Harmless or pointless?** *Harmless, and mildly useful — but only as the second
half of a pair.* Setting it alone is not a foot-gun: it writes nothing, it cannot
fail, and `describe()` reports `triage_persist_inert: true`, so an operator can
see that it is armed-but-idle rather than having to infer it. It is nonetheless
**pointless alone**, and the ordering rule follows from which failure you prefer:

* **`PERSIST` first, then `BAND`** — at every instant the system is either
  recording nothing or recording everything it quarantines. **No trace is ever
  quarantined and silently dropped.**
* **`BAND` first, then `PERSIST`** — there is a window in which traces are
  quarantined and *not* recorded. That is exactly the §4.8 L1 bug (a queue with
  no producer) re-created by hand, and it reads as "the band never fired".

**If they are ever promoted: `ZT_TRIAGE_PERSIST` first, `ZT_TRIAGE_BAND` second,
and prefer setting both in one go.** `ZT_HSM_PKCS11_LIB` has the same shape
against `ZT_HSM_BACKEND=pkcs11` (path first, backend second) — but both are
`NEVER` until a token exists, so the ordering is academic.

The other four flags are mutually independent.

---

## 7. What could break in production, per flag

Written for the case where the flag **is** promoted, so the risk is on the record.

### `ZT_TRIAGE_BAND=0.0:0.20`
* **It changes inference behaviour.** `decision` becomes a three-way
  allow/quarantine/block. `is_attack` is **not** touched — `PolicyEngine`,
  `MicroSegmentation`, the alerter and `verify_phase12_FINAL` all key off
  `is_attack`, and `block` is never downgraded to `quarantine`.
* **Failure mode:** a downstream consumer that reads `decision` instead of
  `is_attack` and treats `quarantine` as "not allowed" would start refusing
  benign traffic. Nothing in-repo does this; a customer integration might.
* **Volume is still unmeasured** (item 3). Measured rate is 0 with a 95% upper
  bound of 2.0% of windows, which caps the load — but the cap is 2.0%, not 0.
* **On this host the observable effect is zero**: real benign margins never
  approach the bound. The dashboard queue stays empty.
* **Rollback:** `setx ZT_TRIAGE_BAND ""` + new shell. `decision` reverts to
  `block` iff `is_attack` else `allow`.

### `ZT_TRIAGE_PERSIST=1`
* **Writes to the deployed SQLite** (`gateway/db/ztiot_dev.sqlite`) on every
  quarantine, storing the 88-dim feature vector per row. Unbounded growth if the
  band ever becomes chatty on a substrate that is not this one.
* Enqueue failures are **logged and swallowed by design** — the queue is an audit
  path and a DB fault must never break serving. The flip side: **a silently
  failing queue looks exactly like an inert one.** The `quarantined` stat counts
  decisions, not writes, so compare the two to tell them apart.
* **Rollback:** `setx ZT_TRIAGE_PERSIST ""` + new shell. Rows already written stay
  (they are evidence); the table is only read by the dashboard.

### `ZT_ALERT_CHANNELS`
* The only value that is not a regression is `websocket` — measured to resolve to
  `["websocket"]`, which is precisely `MonitoringPipeline`'s own default. **Zero
  behaviour change, zero benefit.**
* `redis_pubsub`, `mqtt` and `webhook` are accepted names, but their clients are
  not configured on this host — alerts would be dispatched into a sink that
  cannot deliver.
* **A typo is worse than it looks.** `ZT_ALERT_CHANNELS=slack` raises
  `UnknownAlertChannelError` from `start_monitoring()`, i.e. under
  `python -m gateway --serve`. **Measured: `python -m gateway --check` still
  reports `ready: true` with the bad value.** A pre-flight check does **not**
  catch it — the inventory table's "unknown value ⇒ startup abort" is right about
  `--serve` and wrong about `--check`.
* **Rollback:** `setx ZT_ALERT_CHANNELS ""` + new shell.

### `ZT_PKI_STRICT=1`
* **Measured: `gateway --check` still says `ready: true`.** Readiness does not
  cover PKI strictness, so the flag is silent until something builds an SSL
  context.
* Everything that *does* build one breaks: `MTLSConfig.generate_ssl_context`
  raises `DevelopmentPKIInProductionError` on both `certs/ca.crt` and
  `certs/ca-chain.crt`. In-repo callers are `hw_sim/hil_runner.py:78` and
  `hw_sim/device_sim.py:70` — **the HIL demo and the device simulator stop
  working**, which is the "it visibly runs" surface.
* ~~uvicorn's own TLS is **unaffected** — `uvicorn_tls_kwargs()` passes cert
  paths straight through and never calls the assertion. So HTTPS would keep
  serving on the dev root while the simulator refused it: a **split posture**,
  worse than either end alone.~~ **CLOSED 2026-08-08 (§2.7 P1).**
  `uvicorn_tls_kwargs()` and `broker_config._tls_context()` both call
  `assert_pki_is_production_grade` now, so all three anchor-loading sites agree.
  Under strict mode + dev root the gateway **refuses to start** instead of
  serving. The `hw_sim` breakage above is unchanged and still correct — it is
  what the flag is for.
* ~~Regresses the suite (§4).~~ **No longer true — suite-clean as of §2.7 P2**,
  0 failed with the flag set, targeted 283 passed.
* **Still not promoted**, for a different and better reason than before: there
  is no real CA to point it at. Suite-clean is not a promotion.
* **Rollback:** `setx ZT_PKI_STRICT ""` + new shell.

### `ZT_HSM_BACKEND=pkcs11` / `ZT_HSM_PKCS11_LIB`
* **The gateway will not come up ready.** Measured: `rc 1`, `ready: false`,
  `hsm ok: false`, `HSMBackendUnavailableError: ZT_HSM_BACKEND=pkcs11 requires the
  PyKCS11 package, which is not installed`. It never degrades to `sim`, by
  explicit design.
* `connect()` does **not** retry this error (correctly — a missing module is not
  transient), so it fails fast rather than after three backoffs.
* A typo fails equally loudly: `pkcs-11` → `unknown ZT_HSM_BACKEND='pkcs-11';
  expected one of sim, pkcs11`, `backend: "invalid"`.
* **The upside is real but unavailable:** this is the flag that would stop the
  readiness report claiming a hardware root of trust. Today it reports
  `emulated: true` honestly, which is the best available state.
* **Rollback:** `setx ZT_HSM_BACKEND ""` (and `ZT_HSM_PKCS11_LIB ""`) + new shell.

### `ZT_BOARD_SERIAL`
* ~~On this host it takes the gateway **not ready** (§5)~~ — **amended 2026-08-06:**
  the registry was repaired, so it now reads `ready: true` and passes the suite.
  The second clause is the one that survives, and it was always the real
  objection: with the registry working it does something *worse* than failing —
  it **applies** the affine front-end, measured on this synthetic host at benign
  FP **1.00**. Failing closed was hiding a correct decision behind a broken one.
* **Rollback:** `setx ZT_BOARD_SERIAL ""` + new shell.

### `ZT_RAW_FRONTEND`
* **Re-derived today, not cited** (the §3.1 rule: re-derive the incumbent's
  number). 50 synthetic benign traces, `N(1.6, 0.18)`, through
  `FeatureExtractor` → v6:

  | | trace mean into features | classes | benign FP |
  |---|---|---|---|
  | unset | **1.5987** | 50 × NO_ATTACK | **0.0000** |
  | `= frontend_calibration.json` | **−337.9858** | 50 × UNKNOWN | **1.0000** |

  This reproduces the 2026-07-26 record exactly (`−337.9858`, FP `1.0000`,
  50/50 UNKNOWN). The map is calibrated for RO edge counts at ~2859 LSB; this box
  emits already-normalised traces at ~1.6, so applying it inverts the defect it
  was built to fix.
* It is **correct and necessary** on a host wired to real silicon with that
  board's own calibration — where it takes benign FP 1.0 → 0.011, at oracle
  parity. **Not a candidate here, and not a defect.**
* **Rollback:** `setx ZT_RAW_FRONTEND ""` + new shell.

---

## 8. `_v5i16b_g3fz_ep2` — carried as a candidate, with its cost stated

It is **not a flag** and cannot be promoted by one. The live model is
`v6 = frozen-v5 core + raw88 StopGradient aux gate`; ep2 is a **v5-lineage base**.

**What it is worth** (`EP2_G3_FINETUNE_RESULT.md`, ep2 / deployed ep6, all
re-derived at a common `eval_seed`):

| metric | ep2 | deployed ep6 | bar |
|---|---|---|---|
| G3 PGD, detection-scoped | **0.1100** | 0.1233 | ≤ 0.21 |
| acc8 | **0.9991** | 0.9978 | — |
| p-e VRIPPLE | **0.9250** | 0.9075 | ≥ 0.89 |
| PJDL single | **0.7150** | 0.7100 | ≥ 0.54 |

10/10 gates + PJDL 12/12, unmodified. It is also *slightly worse* on G5 open-set
(0.9750/0.9842), G5 thermal (0.9367/0.95), G6 σ=0.4 (0.8104/0.8229) and ECE
(0.0040/0.0028) — all clearing their bars wide.

**What it costs:** adopting it re-bases the frozen core the aux gate was
calibrated against ⇒ `build_v6_raw88.py` → `graft_aux` rebuild, the full v6
battery, the AM-CPA gate, and a real-silicon re-check. That is **close-out item
(5), explicitly optional**, with a pre-registered KILL at d0.10 < 0.90 or any
AM-CPA blocker.

**Verdict: carry, do not adopt in this batch.** The headline gain is +0.0022
acc8 — about 9 traces in 4000 — which does not justify re-basing a deployed
detector as part of a promotion batch. **Do not start the re-graft here.** The
user holds its kickoff prompt outside the repo.

---

## 9. The gate each held flag is waiting on

| flag | promotable when |
|---|---|
| `ZT_TRIAGE_PERSIST` + `ZT_TRIAGE_BAND` | immediately before item (6) live traffic — **or** before item (4) if you want the attacked-board capture to flow through the *deployed* queue rather than a process-scoped one. §10 asks this explicitly |
| `ZT_ALERT_CHANNELS` | when a second sink (redis / mqtt / webhook) is actually configured. Until then `websocket` is what it already does |
| `ZT_HSM_BACKEND`, `ZT_HSM_PKCS11_LIB` | when a physical PKCS#11 token exists and `PyKCS11` is installed (§2.6, procurement) |
| `ZT_PKI_STRICT` | when certificates are issued by a real CA and `GATEWAY_CA` points at that bundle (§2.7, ops) |
| `ZT_BOARD_SERIAL` | on a capture host wired to board `210292B578F2A`. ~~**after** `config/boards.yaml` is repaired~~ — the registry was repaired 2026-08-06 (§5 amendment), so only the board itself is outstanding |
| `ZT_RAW_FRONTEND` | on a capture host, per board, never here |

---

## 10. THE QUESTION

**Recommended: promote nothing. Leave all eight flags unset; re-open this
document at item (6).**

Answer one of:

* **(a) YES — promote nothing.** I update the ledgers to record the batch as
  assembled-and-declined-on-the-evidence, and stop. *(recommended)*
* **(b) NO — arm the triage pair now**, so the attacked-board capture at item (4)
  exercises the deployed queue instead of a process-scoped one. Then §11 is the
  exact procedure, and the full-suite-with-flag evidence in
  `promotion_suite_under_flag.json` is the precondition, already measured.
* **(c) something else** — name the flag and I will re-derive its case.

I am not authorised to promote anything, and nothing here has been promoted.

### ANSWERED 2026-08-06 — (a), PROMOTE NOTHING YET

**The user's decision, in their words:** *"do not promote it yet as we had decided
we will first apply all the problems which are there in the future work.md file
and its appropriate fixes and then promote and deploy the model before the final
live traffic which is the last step."*

So the batch is **assembled and declined on the evidence**, and the ordering is
now explicit rather than implied by §6.2:

1. **Work the remaining `FUTURE_WORK.md` items and land their fixes** — that is
   the gate on the whole batch, not any individual flag's own gate in §9.
2. **Then** promote and deploy as one batch, re-opening this document and
   re-deriving each row rather than citing it.
3. **Then** live traffic, which stays the last step (`goal_live_traffic`).

**All eight flags remain unset. Nothing was promoted, and no `setx` was run.**
`ZT_TRIAGE_UI=1` is still the one authorised exception, from 2026-08-01.

This closes close-out item (2). **Item (3), queue volume, is next** — and it is
now unblocked in the way it was not before, because `config/boards.yaml` loads.

---

## 11. If the answer is (b) — the exact commands

**Deploy** (PowerShell 5.1; `setx` writes user scope, **never `.env`**):

```powershell
# 1. producer FIRST, so nothing is ever quarantined-but-unrecorded (§6)
setx ZT_TRIAGE_PERSIST "1"
# 2. then arm the band
setx ZT_TRIAGE_BAND "0.0:0.20"
# 3. the schema — gateway/db/*.sqlite is gitignored, so a fresh checkout has NO
#    quarantine_queue table. This is why the dashboard deploy was TWO steps.
python -m gateway.db.migrate
```

Then **open a new shell** (`setx` does not affect the current process) and verify:

```powershell
python -c "import json,core.model_registry as m; d=m.describe(); print(json.dumps({k:v for k,v in d.items() if 'triage' in k}, indent=2))"
# expect: triage_band "0.0:0.20", triage_band_active true,
#         triage_persist "1", triage_persist_active true, triage_persist_inert false
python -m gateway --check          # expect ready: true
python -m pytest -q                # expect 641 passed / 0 failed
python vlsi/sca/ep2_guard.py       # expect ALL FIVE UNCHANGED
```

On this host the `quarantine_queue` table already exists with **0 rows**
(measured), so step 3 is a no-op here — it matters on a fresh checkout.

**Rollback** (either flag independently; both are one line plus a new shell):

```powershell
setx ZT_TRIAGE_BAND ""             # decision reverts to block-iff-is_attack
setx ZT_TRIAGE_PERSIST ""          # producer stops; existing rows are kept as evidence
```

Rolling back the band **first** leaves persist armed and inert, which is the safe
intermediate state. To remove the keys entirely rather than blanking them:

```powershell
Remove-ItemProperty -Path HKCU:\Environment -Name ZT_TRIAGE_BAND
Remove-ItemProperty -Path HKCU:\Environment -Name ZT_TRIAGE_PERSIST
```

**The regression check if anything looks off, in this order:** `describe()` with
every flag unset must be byte-identical to the pre-D baseline (§3) →
`python verify_workstream_d.py` (PASS 4/4, and note it rewrites a tracked JSON —
`git checkout --` it; never pass `--fast`, which downgrades check 1 to SKIPPED and
overwrites committed 4/4 evidence) → `python verify_v5_gates.py` (10/10) →
`python verify_g10_pjdl_closure.py` (12/12).

---

## 12. Live state at the time of writing — unchanged by this document

| flag | value | how |
|---|---|---|
| `ZT_MODEL_VERSION` | `v6` | `setx`, user scope, 2026-07-26 |
| `ZT_WINDOW_ALERT` | `10:3` | `setx`, user scope, 2026-07-26 |
| `ZT_TRIAGE_UI` | `1` | `setx`, user scope, 2026-08-01 (the one authorised exception to batching) |
| the other eight | *unset* | verified in user, machine **and** process scope, 2026-08-06 |

Frozen artefacts, verified before and after every step of this work:

```
9a2f8f4b8f077e65ad695253a8fc908a  models/trained/zerotrust_ai_v1.h5
ed267812f9e67ba38bb8923175a4759e  models/trained/zerotrust_ai_v5.h5
faf9e42389e55fb69abab881d2ef242a  models/trained/zerotrust_ai_v5.tflite
9379447d2f3aad9d366f64db994389df  models/trained/zerotrust_ai_v6.h5
764bee4e271d76384965df242c65b5b2  models/trained/zerotrust_ai_v6.tflite
```

**ALL FIVE UNCHANGED.**

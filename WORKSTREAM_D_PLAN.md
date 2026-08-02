# WORKSTREAM D — Productionization (execution plan)

Opened 2026-07-27. Approved by the user. This document is the spec; everything below is
addressed to the executing agent. Successor to `WORKSTREAM_C_HANDOFF.md` (COMPLETE 2026-07-26).

---

## KICKOFF PROMPT (hand this to the executing agent)

```
Read WORKSTREAM_D_PLAN.md in the repo root, in full, then execute Workstream D tasks
D1 -> D6 in order exactly as written — do not re-plan, do not skip the invariants or the
per-task gates, and stop at the close-out sign-off gate without promoting anything.
```

---

## 1. Context — why this work exists

Workstream B (v6 cutover, `ZT_MODEL_VERSION=v6` live) and Workstream C (RAW front-end wired,
`ZT_WINDOW_ALERT=10:3` promoted) both closed 2026-07-26. The project sits in the **filing**
posture — patent + paper. Workstream D is the **fielding** posture: the six gaps listed in
`FUTURE_WORK.md` §1, scoped originally in `WORKSTREAM_C_HANDOFF.md` §4, plus carried items
2.3 and 2.4 from `FUTURE_WORK.md` §2.

**Who this work is for (user, 2026-07-27):** the patent and paper are **closed at Workstream C**.
Everything from D onward exists to make the system demonstrable and credible to **companies** —
an industry/portfolio audience, not a patent examiner or a paper reviewer. That does not relax
any invariant in §2 (a system that quietly broke its own guarantees is a worse portfolio piece,
not a better one), but it does mean *it visibly runs* is now a first-class success criterion
alongside *it is correct*.

None of D is patentable and none of it blocks the paper. What it buys is the distance between
*"the detector works in evaluation"* and *"the gateway defends real hardware"*: today the app
has no launcher, no secrets mechanism, a root of trust that is software-emulated, a dev PKI
with certificate verification explicitly disabled in one path, no ops surface, and a monitoring
pipeline that has never once constructed successfully in the live path.

**The user's three scope decisions (already made — do not re-litigate):**

| decision | ruling |
|---|---|
| D3 HSM / D4 PKI | **Pluggable backend + honestly documented gap.** No hardware procurement. Never claim a hardware root of trust that does not exist. |
| D5 CI / ops | **Local only.** CI YAML may be written but stays disabled. Never `git push`. |
| Promotion | **Behind the sign-off gate.** Every new flag defaults OFF. Prove the launcher end-to-end, then STOP and ask. |

**Read before writing any code, in full:** `FUTURE_WORK.md` (especially §5 DO-NOT-RE-RUN and
§6 invariants), `WORKSTREAM_C_HANDOFF.md` §1 and §4, `current_state.md`, and
`vlsi/ENG_NOTES.md` "Workstream C".

---

## 2. Invariants — non-negotiable

Carried verbatim from Workstream B/C §1. These are not style preferences; each one encodes a
failure that has already happened on this project at least once.

1. **LOCAL ONLY.** Never `git push`. Pre-patent. Commit locally as often as you like.
2. **Never self-promote.** Nothing serves traffic without an explicit user sign-off gate.
3. **md5-guard the five frozen artefacts before AND after every task.** "exit 0" is not evidence.
   - v1 `.h5` `9A2F8F4B…` · v5 `.h5` `ED267812…` · v5 `.tflite` `FAF9E423…`
   - v6 `.h5` `9379447D…` · v6 `.tflite` `764BEE4E…`
4. **Never delete `zerotrust_ai_v1.h5`** — `verify_phase12_FINAL.py:68` hardcodes it and v1 is
   the rollback target forever.
5. **Every change behind a reversible flag**; rollback stays one line.
6. **Never fp16 the v6 TFLite artefact.** The aux gate is `sigmoid(50·(a−τ))`; fp16 rounding is
   amplified ~50× and silently flips AM-CPA UNKNOWN → known class on 3795/3800 traces.
7. **Never hardcode the feature width** — always call `active_feature_version()`.
   Four harnesses once had `80` baked in and fed v6 an 80-dim vector.
8. **Never run `train_model_v5.py --stage calib|adv`** — clobbers 6 deployed artefacts.
   If you ever must, guard with a backup + `trap restore EXIT`, and **never** pair a trailing
   `&` with the Bash tool's `run_in_background` (it kills the trap silently).
9. **D adds no weights and performs no retraining.** If a task appears to need training, it is
   out of scope — stop and report.
10. `StopGradient` stays a registered custom layer, never a `Lambda`.
11. **Label SYNTHETIC vs REAL** on every number you report. Same-generator numbers are
    optimistic and must say so.
12. **No benchmark gaming.** No eval-generator edits, no metric redefinition, no loosened bars,
    no deleted/skipped/xfailed tests. Amendments require the user's explicit acceptance and must
    be labelled as amendments.
13. **Baseline suite is 365 passed / 0 failed.** Never regress it. Every task adds tests.
14. **`describe()` output must be byte-identical to today when every new D flag is unset.**
    This is the single strongest regression check in the whole workstream — use it constantly.

---

## 3. Environment facts you will need

- Windows 11, PowerShell primary, **no WSL**. Bash tool is Git-Bash.
- Cutovers on this project are done with `setx` (user scope), **not** `.env` — because there is
  currently no secrets loader. D2 does not change that for the `ZT_*` flags.
- Deps already present in `requirements.txt` — **do not add new ones**:
  `fastapi==0.104.1`, `uvicorn[standard]==0.24.0`, `pydantic==2.13.4`,
  `pydantic-settings==2.14.1`, `python-dotenv==1.0.0`.
- Test entry point: `pytest` (config in `pytest.ini`, `testpaths = tests`, markers
  `unit / integration / security / slow`).
- Root-level `verify_*.py` scripts each write a `verify_*_result.json`. Mirror that pattern.
- Live env right now: `ZT_MODEL_VERSION=v6`, `ZT_WINDOW_ALERT=10:3`, `ZT_RAW_FRONTEND` **unset
  and it must stay unset on this host** — this box emits already-normalised synthetic traces
  (~1.6), so applying the RO-count calibration here drives benign FP 0.02 → 1.00.

---

## 4. Tasks

Execute **in order**. For every task: md5-guard → implement → add tests → run full suite →
`git status` → md5-guard again → local commit.

---

### D1 — Production launcher + the dead monitoring pipeline
*Closes `FUTURE_WORK.md` §1.1 and §2.3.*

**Problem.** `uvicorn.run` appears in this repo **only inside a docstring** at
`gateway/startup.py:206`. The app has only ever been driven in-process by `TestClient`.
Separately, `start_monitoring()` at `gateway/startup.py:181` calls `MonitoringPipeline()` with
**zero arguments** inside a `try/except Exception`. Its real signature
(`core/ai_defense/monitoring_pipeline.py:34`) requires `inference_engine, feature_extractor`,
so it raises `TypeError` on **every** invocation, the exception is swallowed, and the function
reports `{"pipeline": false}`. The live monitoring pipeline has never constructed.

**Files**
- new `gateway/__main__.py`
- `gateway/startup.py` — `start_monitoring()` (:181-196)
- `gateway/api/dependencies.py` — two new providers
- new `tests/integration/test_launcher.py`, `tests/unit/test_start_monitoring.py`

**Implementation**
1. **`gateway/__main__.py`**, runnable as `python -m gateway`:
   - `--check` (**the default action**): `bootstrap()` → print `readiness_report()` as JSON →
     exit 0/1. Serves nothing. This is the safe path and what CI calls.
   - `--serve`: `bootstrap()` → `start_monitoring()` → `uvicorn.run(app, host, port, **uvicorn_tls_kwargs())`.
     **Reuse `uvicorn_tls_kwargs()` at `gateway/startup.py:202`** — do not re-derive TLS config.
   - `--host` / `--port` default from `GATEWAY_HOST` / `GATEWAY_PORT` (currently `0.0.0.0` /
     `8443` in `.env`); `--no-tls` for plain HTTP local dev; `--force` to serve despite a false
     readiness verdict.
   - Refuse `--serve` when `readiness_report()["ready"]` is false unless `--force`, and log the
     failing check names.
   - Import `app` from `gateway.api.main` (`gateway/api/main.py:61`) — do not construct a new one.
2. **Fix `start_monitoring()`**:
   - Add to `gateway/api/dependencies.py`, following the existing `@lru_cache(maxsize=1)` +
     lazy-import pattern (see `get_device_registry`, line 159):
     - `get_inference_engine()` → `InferenceEngine(confidence_threshold=0.5)`; the artefact path
       resolves itself through `core/model_registry.active_model_path()` — **do not pass a path**.
     - `get_feature_extractor()` → `FeatureExtractor()`; width resolves through
       `active_feature_version()` — **do not pass a width** (invariant 7).
   - Pass both into `MonitoringPipeline(...)`. Leave `window_alert=None` so `ZT_WINDOW_ALERT`
     still resolves from env (`core/ai_defense/monitoring_pipeline.py:65`).
   - Keep the `try/except` but log `type(exc).__name__` explicitly and include it in the returned
     dict — the bare swallow is exactly what hid this bug for the life of the project.
3. Do **not** change `readiness_report()`'s contract in this task (D3 and D6 extend it).

**Gate D1** — all must hold:
- `python -m gateway --check` exits 0 and prints `"ready": true`.
- `start_monitoring()` returns `{"pipeline": true, ...}` with a real engine, and a test asserts
  the constructed object is a `MonitoringPipeline` with a non-None `_engine` and `_fe`
  (a mock that happens to accept `()` does **not** count).
- `python -m gateway --serve --no-tls --port <free>` in a subprocess: `/health` and `/ready`
  both answer, then it shuts down cleanly. Record the evidence; **leave nothing running.**
- Full suite still green.

---

### D2 — Secrets injection
*Closes `FUTURE_WORK.md` §1.2.*

**Problem.** Nothing in the repo calls `load_dotenv`. `.env` is docker-compose-only and
self-labels *"NOT for production use"*. `JWT_SECRET_KEY`, `HSM_PIN`, `HSM_SO_PIN`,
`DB_PASSWORD`, `INFLUX_TOKEN`, `REDIS_PASSWORD` have **no injection mechanism at all** —
which is why both cutovers were done with `setx`.

**Files**
- new `core/config/__init__.py`, `core/config/settings.py`
- new `.env.example` (committed, placeholders only)
- `gateway/__main__.py` (load settings at startup)
- new `tests/unit/test_settings.py`

**Implementation**
1. A `pydantic-settings` `Settings` class covering exactly the keys `.env` already defines:
   `DB_PASSWORD`, `INFLUX_PASSWORD`, `INFLUX_TOKEN`, `REDIS_PASSWORD`, `HSM_PIN`, `HSM_SO_PIN`,
   `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `GATEWAY_HOST`, `GATEWAY_PORT`, `ENVIRONMENT`,
   `MODEL_CONFIDENCE_THRESHOLD`, `INFERENCE_DEVICE`.
2. **Precedence: real process env > `.env` > default.** `.env` must never override an
   explicitly exported variable — that ordering is what makes the `setx` cutovers survive.
3. **Refuse dev credentials in production.** When `ENVIRONMENT=production`, any value matching
   the shipped literals (`ztiot_dev_*`, `HSM_PIN=123456`, `HSM_SO_PIN=12345678`, the
   `ztiot_dev_jwt_secret_key…` string) must raise a **named** error and abort startup. A
   mechanism that still boots on dev creds has closed nothing — this rule *is* the deliverable.
4. **Do not route `ZT_MODEL_VERSION` / `ZT_RAW_FRONTEND` / `ZT_WINDOW_ALERT` through Settings.**
   They stay plain `os.environ` reads in `core/model_registry.py` and
   `core/sidechannel/feature_extractor.py`. Settings may *report* them; it must never resolve
   or override them. (Invariant 14 — `describe()` must not move.)
5. `.env.example`: every key, placeholder values, a header saying real secrets are injected via
   the environment and this file is documentation. **Never commit a real secret.**

**Gate D2**
- Tests prove the precedence order in all three positions.
- Test proves `ENVIRONMENT=production` + any shipped dev literal → named exception.
- Test proves `describe()` output is byte-identical before and after importing Settings.
- `.env` itself is unchanged and still gitignored.

---

### D3 — Pluggable HSM backend
*Closes `FUTURE_WORK.md` §1.3, scoped as the user approved.*

**Problem.** `core/hsm/hsm_interface.py` is honest in its docstring — real crypto, software
backend — but `check_hsm()` at `gateway/startup.py:73` reports
`{"backend": "pkcs11-bridge", "ok": true}` unconditionally, which reads to an operator (and to
a reviewer) as a real PKCS#11 token. The root of trust of a *hardware* zero-trust system is
currently software-emulated. **This is the item most likely to be challenged by a reviewer**, so
the deliverable is honesty plus a real migration path — not a pretend token.

**Files**
- `core/hsm/hsm_interface.py`, `core/hsm/hw_bridge.py`
- `gateway/startup.py` — `check_hsm()` (:73-82)
- new `docs/HSM_HARDWARE_BRINGUP.md`
- new `tests/unit/test_hsm_backend_select.py`

**Implementation**
1. `ZT_HSM_BACKEND` = `sim` (default; today's `hw_sim` PKCS#11 bridge + `cryptography`
   primitives) | `pkcs11` (real token via `PyKCS11`, module path from `ZT_HSM_PKCS11_LIB`).
   **Unset = `sim` = byte-identical current behaviour.**
2. The `pkcs11` path will very likely be untestable on this host. That is expected and fine.
   It must: (a) import `PyKCS11` **lazily**, (b) raise a clear named error when the package or
   the library path is missing, and (c) **never silently fall back to `sim`.** Silent fallback
   is the exact failure this task exists to prevent — it would make a software root of trust
   look like hardware in a readiness report.
3. `check_hsm()` reports the **truly resolved** backend plus an explicit `"emulated": true|false`
   field. On this host that is `sim` / `emulated: true`, and it should say so plainly.
4. `docs/HSM_HARDWARE_BRINGUP.md`: exact steps to bind a real token (SoftHSM2 on Linux, or a
   YubiHSM/Nitrokey), the env vars, the key-migration procedure — **and** a blunt paragraph
   headed *"Limitation: software-emulated root of trust"* written so the paper and the patent
   can cite it verbatim.

**Gate D3**
- Every existing HSM test passes unchanged with the flag unset.
- `ZT_HSM_BACKEND=pkcs11` with no library → named error, **no fallback** (test asserts this).
- Readiness on this host shows `backend: "sim"`, `emulated: true`.

---

### D4 — PKI hardening
*Closes `FUTURE_WORK.md` §1.4, scoped as the user approved.*

**Problem.** The PKI is a self-signed ZTIOT dev root (`deployment/scripts/gen_pki.sh`:
RSA-4096 root, RSA-4096 intermediate, RSA-2048 leaves, 1-year device certs, no CRL/OCSP).
Worse, `tests/integration/benchmark.py:165` calls `c.tls_insecure_set(True)` **immediately
after** configuring `tls_set()` against `ca-chain.crt` — disabling the hostname verification
the preceding four lines just set up.

**Files**
- `tests/integration/benchmark.py` (:159-168)
- `deployment/scripts/gen_pki.sh`
- new `docs/PKI_PRODUCTION.md`
- new `tests/security/test_tls_verification.py`

**Implementation**
1. Remove `tls_insecure_set(True)` at `benchmark.py:165` and verify properly against
   `certs/ca-chain.crt`. If the gateway/server cert's CN/SAN does not cover `localhost`,
   **fix the SAN in `gen_pki.sh`** and regenerate — do **not** re-disable verification.
   Regenerating `certs/` is acceptable here; note it in the handoff (device certs are dev-only).
2. Add `ZT_PKI_STRICT=1`: refuses a self-signed ZTIOT-root chain, for production use.
   Default unset = today's behaviour.
3. Grep the whole repo for other verification-disabling calls (`tls_insecure_set`,
   `verify=False`, `CERT_NONE`, `check_hostname = False`) and fix or explicitly label each.
4. `docs/PKI_PRODUCTION.md`: the production-CA migration path, plus the current limitations
   stated plainly (self-signed dev root, 1-year leaves, no CRL/OCSP, no rotation automation).

**Gate D4**
- MQTT benchmark path connects with verification **ON**, or falls back with a logged, named
  reason — never by disabling verification.
- No `tls_insecure_set` / `verify=False` / `CERT_NONE` remains outside a branch explicitly
  labelled dev-only, and a test asserts that.

---

### D5 — Local ops: CI, monitoring, alert routing, backup/restore
*Closes `FUTURE_WORK.md` §1.5, scoped as the user approved (local only).*

**Files**
- new `verify_workstream_d.py` (repo root) + `verify_workstream_d_result.json`
- new `gateway/api/routes/metrics.py`, registered in `gateway/api/main.py` (~:164)
- `core/ai_defense/alerter.py` (channel routing), `core/ai_defense/monitoring_pipeline.py`
- new `deployment/scripts/backup_restore.ps1`
- new `tests/integration/test_metrics_endpoint.py`, `tests/unit/test_backup_restore.py`

**Implementation**
1. **CI, local only.** `verify_workstream_d.py` mirrors the existing root `verify_*.py` pattern
   (see `verify_deployment_readiness.py` for the shape: checks dict, PASS/FAIL, JSON result
   file, non-zero exit only on real failure). It runs:
   - the full `pytest` suite (assert ≥ 365 passed, 0 failed),
   - the md5 guard over all five frozen artefacts against the invariant-3 values,
   - `python -m gateway --check`,
   - `describe()` with all D flags unset, diffed against a recorded baseline.
   A `.github/workflows/ci.yml` may be **written** as documentation of intent but must be
   inert/disabled. **Never `git push`.**
2. **Monitoring.** A read-only `/metrics` route exposing the counters `MonitoringPipeline`
   already tracks in `_stats` (`core/ai_defense/monitoring_pipeline.py:51`): `processed`,
   `attacks`, `alerts`, `window_alerts`, `last_class`, `last_confidence` — plus the resolved
   `core.model_registry.describe()` config. Prometheus text format or JSON, your call; state
   which in the handoff. **Introduce no new state.**
3. **Alert routing.** `SecurityAlerter.send_alert` already validates against `VALID_CHANNELS`
   (`core/ai_defense/alerter.py:85-90`). Add a configurable sink list (env-driven, e.g.
   `ZT_ALERT_CHANNELS`) plumbed into `MonitoringPipeline`'s `alert_channels`
   (`monitoring_pipeline.py:48`). **Default stays `["websocket"]`** so unconfigured behaviour
   is unchanged. An unknown channel must fail loudly at startup, not per-alert.
4. **Backup/restore.** PowerShell script snapshotting `models/trained/*`, `certs/*`, and the
   calibration JSONs under `vlsi/reports/`, writing an md5 manifest. Restore **verifies the
   manifest before writing anything**, and refuses on mismatch. Never let restore touch
   `zerotrust_ai_v1.h5` unless the manifest md5 matches `9A2F8F4B…` (invariant 4).

**Gate D5**
- `python verify_workstream_d.py` exits 0, all checks PASS, result JSON committed.
- `/metrics` returns live counters and the resolved config.
- Unknown alert channel → startup error; default unset → `["websocket"]`, behaviour unchanged.
- backup → restore round-trips **md5-identical** on all five frozen artefacts.

---

### D6 — Fleet calibration registry
*Closes `FUTURE_WORK.md` §1.6 / §2.4, deferred from `FRONTEND_DEPLOYMENT_PLAN.md` §11 Q3.*

**Problem.** `ZT_RAW_FRONTEND` is a **per-board** absolute path to one board's calibration JSON
(`core/sidechannel/feature_extractor.py:126`). More than one board has no resolver. Getting this
wrong is not a soft failure: on the wrong board the affine map inverts the defect it fixes —
measured on this host, benign FP **0.02 → 1.00**, all 50 traces → UNKNOWN.

**Files**
- `core/sidechannel/feature_extractor.py` — `default_raw_frontend()` (:121), `raw_frontend_status()` (:133-160)
- new `config/boards.yaml`
- new `tests/unit/test_board_registry.py`
- `docs/` — per-board bring-up note

**Implementation**
1. `config/boards.yaml` maps `{board_serial: calibration_path}`. Ship it with the one known
   Nexys A7-50T serial and its calibration, commented as the only board with real evidence.
2. New `ZT_BOARD_SERIAL`. **Resolution order, strictly:**
   `ZT_RAW_FRONTEND` (explicit path) wins → else `ZT_BOARD_SERIAL` → registry lookup → else
   `None` (today's behaviour, front-end off). **Never guess a calibration for an unknown board.**
3. A serial with **no registry entry** is a **readiness failure**, not a silent fallback — the
   same rule `raw_frontend_status()` already applies to an unloadable path
   (`core/sidechannel/feature_extractor.py:143-146`), and for the same measured reason.
4. Extend `raw_frontend_status()` with the resolved serial and the resolution **source**
   (`"explicit" | "registry" | "none"`). `describe()` (`core/model_registry.py:104`) picks these
   up automatically — no change needed there.
5. **`ZT_RAW_FRONTEND` and `ZT_BOARD_SERIAL` both stay unset on this host.** Do not set either
   during development or testing outside `monkeypatch`.

**Gate D6**
- With nothing set, `describe()` is **byte-identical** to the pre-D baseline.
- Known serial → correct path resolved, `source: "registry"`.
- Unknown serial → readiness `ok: false` with a named error, **no fallback**.
- Explicit `ZT_RAW_FRONTEND` still overrides a set serial, `source: "explicit"`.

---

## 5. Gate summary

| task | gate | headline check |
|---|---|---|
| D1 | launcher + pipeline | `python -m gateway --check` → ready true; `pipeline: true` with a real engine |
| D2 | secrets | precedence proven; production + dev creds → named abort |
| D3 | HSM | `sim` unchanged; `pkcs11` fails loudly, never falls back; `emulated: true` reported |
| D4 | PKI | verification ON; no unlabelled `tls_insecure_set` / `verify=False` anywhere |
| D5 | ops | `verify_workstream_d.py` exits 0; backup→restore md5-identical |
| D6 | fleet | unset ⇒ `describe()` byte-identical; unknown serial ⇒ readiness failure |
| all | regression | ≥ 365 passed / 0 failed; five artefacts md5-identical |

---

## 6. Close-out

1. Full suite — must be **≥ 365 passed / 0 failed** (baseline 365; D adds tests, so expect more).
2. `python verify_workstream_d.py`; commit `verify_workstream_d_result.json`.
3. md5-verify all five frozen artefacts one final time; paste the hashes into the handoff.
4. Write `WORKSTREAM_D_HANDOFF.md`, same shape as `WORKSTREAM_C_HANDOFF.md`:
   - per-task outcome table,
   - measured numbers, each labelled **SYNTHETIC** or **REAL**,
   - a flag ledger: every new flag, its default, and its **one-line rollback**,
   - an explicit **"still open / out of scope"** section — real HSM hardware, production CA,
     fleet silicon evidence beyond the single Nexys A7-50T bitstream.
5. Update `current_state.md` — **terse only**; verbose notes go to `vlsi/ENG_NOTES.md` and
   bugs to `vlsi/BUGS_FIXED.md`. Strike §1 from `FUTURE_WORK.md` and move any residue into §2.
6. **STOP.** Report to the user and ask for sign-off before any flag is promoted via `setx` and
   before anything is left serving. Do **not** start `FUTURE_WORK.md` §2, §3 or §4 — §3 is
   research with its own plan and gate set, §4 (uncertainty triage + oversight dashboard) is
   explicitly placed LAST by the user, and §5 lists approaches that must never be re-run.

7. **OBLIGATION AT CLOSE — raise the re-ordering question (user asked to be reminded,
   2026-07-27).** Same pattern as `WORKSTREAM_C_HANDOFF.md` §4, which carried the obligation to
   ask about D and discharged it on time. When D closes, put this to the user and let them
   decide — do not act on it unilaterally:

   > The backlog order in `FUTURE_WORK.md` (§1 → §2 → §3 → §4) was set on 2026-07-26, while the
   > project was still in the **filing** posture. On 2026-07-27 the user closed patent + paper
   > at Workstream C and re-aimed everything from D onward at **companies**. Under that
   > audience the highest-value remaining item is **§4's oversight dashboard** — a live view of
   > attack classification on real FPGA silicon is the strongest demonstrable artefact this
   > project can produce — yet it is currently scheduled **last**, behind the two research
   > tracks in §3, each of which can run for multiple sessions.
   >
   > D1/D2/D5 are §4's hard prerequisites and will have just landed. So the question is:
   > **promote §4 ahead of §3, or keep the original order?**

   Note honestly when raising it that §4.4 (the labeled-trace flywheel) was the argument for
   doing §4 *after* §3 — it feeds the research — and that argument weakens once research is
   closed. §4.5 (the dashboard) is what carries the value now.

---

## 7. Known traps on this project

Each of these has already cost a session at least once.

- **Silent `except Exception`** — D1 exists because one hid a `TypeError` for the life of the
  project. When you add a try/except, log the exception type.
- **`@lru_cache` singletons in `dependencies.py`** — memoised across tests. Clear the cache in
  fixtures (`get_x.cache_clear()`) or you will chase phantom state.
- **`describe()` drift** — the highest-signal regression check available. Diff it after every
  task with all D flags unset.
- **`ZT_RAW_FRONTEND` on this host** — turning it on inverts the failure it fixes. Never set it
  outside `monkeypatch`.
- **`setx` needs a new shell** — a promoted flag is invisible to the current process. Never
  conclude a flag "did nothing" without opening a fresh shell.
- **Windows path separators** — `active_model_path()` deliberately returns POSIX-style
  (`core/model_registry.py:78`) because callers string-compare it. Preserve that.
- **Glob ordering** on `vlsi/reports/run*.csv` bit this project before (`run20.csv` sorting
  before `run3.csv`). Sort numerically if you touch it. **2026-08-02 (§4.8 L6):** `run20.csv`
  is TRACKED (f16c5be) — three docs including this one wrongly called it untracked. The set
  is now 11 files (run43/44/45/47 added); PIN it via `load_real_sequences(files=...)` rather
  than relying on the glob for any published number.
- **`&` + `run_in_background`** silently kills an EXIT trap. Never pair them.

---

## 8. WHEN YOU GET STUCK — dispatch a diagnostic agent

**Trigger this protocol when any of the following is true:**
- two failed fix attempts on the same error;
- a frozen artefact's md5 changed;
- a test that was passing in the 365 baseline now fails;
- `describe()` output changed when it should not have;
- a task's gate cannot be met without touching an invariant in §2.

**Do not**, under any circumstance, get unstuck by: loosening a gate, editing a test to pass,
skipping/xfailing a test, redefining a metric, or amending a bar. Amendments require the user's
explicit acceptance and must be labelled as amendments (`FUTURE_WORK.md` §6.7).

Dispatch with `Agent`, `subagent_type: "general-purpose"`, `run_in_background: false`. The
prompt must contain **all** of the following sections. A vague report gets a vague fix — be
exhaustive, paste everything verbatim, and never summarise an error.

```
CONTEXT
  Repo (absolute path): <path>
  Task: Workstream D <task id, e.g. D3>. In one sentence, what this task is supposed to achieve.
  Spec: WORKSTREAM_D_PLAN.md in the repo root — read the whole thing before answering,
  especially §2 (invariants) and the section for this task.
  Project background: pre-patent and LOCAL ONLY (never git push); five frozen model artefacts
  that must stay md5-identical; baseline test suite 365 passed / 0 failed; Windows 11 +
  PowerShell, no WSL; the deployed detector is v6 via ZT_MODEL_VERSION.

WHAT I WAS DOING
  Exact file(s) and line range(s) I was editing.
  The diff I applied — paste it in full, not a description of it.

THE ERROR — VERBATIM
  The exact command I ran, its working directory, and its exit code.
  The complete stack trace / test output, uncut and unparaphrased.
  If it is a test failure: the failing assertion AND the full source of the test function.

WHAT I ALREADY TRIED
  Attempt 1: <the change> -> <the exact resulting error>. Why I expected it to work.
  Attempt 2: <the change> -> <the exact resulting error>. Why I expected it to work.
  For each attempt, what it definitively RULED OUT.

ENVIRONMENT SNAPSHOT
  python --version; pip show <the relevant package>; git status; git log --oneline -3.
  Values of: ZT_MODEL_VERSION, ZT_RAW_FRONTEND, ZT_WINDOW_ALERT, ZT_HSM_BACKEND,
  ZT_BOARD_SERIAL, ZT_ALERT_CHANNELS, ZT_PKI_STRICT, ENVIRONMENT.
  State explicitly which are UNSET — "unset" is information, not absence of information.
  Current md5 of all five frozen artefacts, next to the expected values from §2.3 of the plan.
  Current output of core.model_registry.describe(), next to the pre-D baseline.

MY CURRENT HYPOTHESIS
  What I believe the mechanism of the failure is, and the evidence for it.
  If I have no hypothesis, say exactly that — do not invent one.

HARD CONSTRAINTS ON ANY FIX YOU PROPOSE
  - No retraining, no new weights, no modification to the five frozen artefacts.
  - No fp16 conversion anywhere near v6 (the aux gate amplifies fp16 error ~50x).
  - No hardcoded feature width — must call active_feature_version().
  - No test may be deleted, skipped, xfailed, or weakened. No gate or bar may be loosened.
  - Every new behaviour behind a flag that defaults OFF; rollback must be one line.
  - describe() output must stay byte-identical when all Workstream D flags are unset.
  - No git push. No new dependencies, and no network installs, unless you state explicitly
    why it is unavoidable.
  - Windows 11 + PowerShell, no WSL. Solutions requiring Linux-only tooling are not usable
    unless you say so up front.

WHAT I NEED BACK
  1. The ROOT CAUSE stated as a mechanism — what is actually happening and why — not a list
     of things to try.
  2. The MINIMAL fix, as a concrete diff against named files and line numbers.
  3. How to VERIFY it: the exact command and the exact expected output.
  4. BLAST RADIUS: what else in this repo the fix could plausibly break, and the specific
     command to check each.
  5. If NO fix exists without violating one of the constraints above: say so explicitly, name
     the constraint that blocks it, and lay out the options for the user to choose between.
     Do NOT invent a workaround that quietly breaks one of them.
```

When the agent returns: its report is **not** shown to the user, so relay the root cause and the
fix in your own words. If its answer conflicts with something you measured directly, trust your
own measurement, say so, and re-dispatch with the contradicting evidence included.

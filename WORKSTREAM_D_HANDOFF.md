# Workstream D — Handoff (productionization)

**Status: COMPLETE, awaiting sign-off. Nothing promoted. Nothing serving.**

Date: 2026-07-29 · Branch `main`, local only, never pushed.
Spec: `WORKSTREAM_D_PLAN.md` (commit 548925e).

---

## 1. Per-task outcomes

| task | outcome | headline evidence |
|---|---|---|
| **D1** launcher + monitoring pipeline | DONE | `python -m gateway --check` → `ready: true`, exit 0. `--serve` answers `/health` 200, `/ready` 200, `/api/v1/devices` 401 over a real socket. `start_monitoring()` returns `pipeline: true`. |
| **D2** secrets injection | DONE | Precedence proven in all three positions. `ENVIRONMENT=production` + a shipped dev literal → exit **1**, all 7 offenders named. |
| **D3** pluggable HSM | DONE | Default `sim` unchanged. `pkcs11` with no module → `HSMBackendUnavailableError`, **no fallback**, readiness `ok: false`. Readiness reports `emulated: true`. |
| **D4** PKI hardening | DONE | Pre-D4 cert **refused** for `localhost`; post-D4 cert handshakes successfully. No unlabelled verification-disabling call remains. |
| **D5** local ops | DONE | `verify_workstream_d.py` exits 0, all 4 checks PASS. `/metrics` returns live counters. Backup→restore md5-identical. |
| **D6** fleet registry | DONE | Nothing set ⇒ `describe()` byte-identical. Unknown serial ⇒ gateway exit 1, no fallback. |

**Two defects found and fixed that were not in the plan** — see §5.

---

## 2. Measured numbers

Every number below is **SYNTHETIC / local-host** unless explicitly marked REAL.
No new training was performed and no weights were added (invariant 9).

| measurement | value | label |
|---|---|---|
| Full test suite | **525 passed / 0 failed** (baseline was 365/0) | SYNTHETIC |
| Tests added by D | 160 | — |
| Suite wall-clock | 118 s | local host |
| `verify_workstream_d.py` | PASS on all 4 checks | SYNTHETIC |
| Gateway cold start (`--serve`, TF load) | ~11 s | local host |
| Pre-D4 gateway cert vs `localhost` | **REFUSED** — "Hostname mismatch" | measured, local |
| Post-D4 gateway cert vs `localhost` | **SUCCEEDED** | measured, local |
| HSM backend on this host | `sim`, `emulated: true` | REAL statement of fact |
| Backup → restore round-trip | md5-identical on every file | measured, local |

**Frozen artefact md5s — final verification (invariant 3, all unchanged):**

```
9A2F8F4B8F077E65AD695253A8FC908A  zerotrust_ai_v1.h5
ED267812F9E67BA38BB8923175A4759E  zerotrust_ai_v5.h5
FAF9E42389E55FB69ABAB881D2EF242A  zerotrust_ai_v5.tflite
9379447D2F3AAD9D366F64DB994389DF  zerotrust_ai_v6.h5
764BEE4E271D76384965DF242C65B5B2  zerotrust_ai_v6.tflite
```

`describe()` with every D flag unset is **byte-identical** to the pre-D
baseline (invariant 14), verified in-process, in a clean interpreter, and by
the harness.

---

## 3. Flag ledger

**Every flag below defaults to OFF/unset. None has been promoted. No `setx` was run.**

| flag | default | effect when set | rollback |
|---|---|---|---|
| `ZT_HSM_BACKEND` | unset ⇒ `sim` | `pkcs11` binds a real PKCS#11 token; fails loudly if absent | unset it |
| `ZT_HSM_PKCS11_LIB` | unset | path to the native PKCS#11 module | unset it |
| `ZT_PKI_STRICT` | unset | refuses any context anchored on the self-signed ZTIOT root | unset it |
| `ZT_ALERT_CHANNELS` | unset ⇒ `["websocket"]` | comma-separated alert sinks; unknown ⇒ startup abort | unset it |
| `ZT_BOARD_SERIAL` | unset | selects a per-board calibration from `config/boards.yaml` | unset it |

Pre-existing flags, unchanged by D: `ZT_MODEL_VERSION=v6` (promoted, rollback
`v1`), `ZT_WINDOW_ALERT=10:3` (promoted), `ZT_RAW_FRONTEND` (unset — must stay
unset on this host; on synthetic traces it inverts the defect it fixes).

---

## 4. What changed, per task

**D1** — `gateway/__main__.py` is new. `start_monitoring()` had been calling
`MonitoringPipeline()` with zero arguments against a two-required-argument
signature: it raised `TypeError` on *every* invocation and the bare `except`
reported `pipeline: false` forever. The monitoring pipeline had never once run.
It now builds from two cached providers that resolve the artefact via
`active_model_path()` and the width via `active_feature_version()`.

**D2** — `core/config/settings.py` is new. Nothing in the repo had called
`load_dotenv`; seven secrets had no injection mechanism and their dev literals
are committed and public. Precedence is process env > `.env` > default, which
is what makes this project's `setx` cutovers survive a checkout.

**D3** — `check_hsm()` reported `backend: "pkcs11-bridge"` unconditionally,
which reads as a real token. It now reports the resolved selector plus an
explicit `emulated` flag. `docs/HSM_HARDWARE_BRINGUP.md` carries the blunt
"Limitation: software-emulated root of trust" section.

**D4** — `tls_insecure_set(True)` sat on the line immediately after `tls_set()`
in the MQTT benchmark, cancelling the verification it had just configured. The
root cause was a certificate defect (gateway leaf covered only
`gateway.ztiot.local`), so the fix was the SAN, not the flag. `certs/` was
regenerated; it is gitignored, so it does not appear in the diff.

**D5** — `verify_workstream_d.py`, `/metrics`, `ZT_ALERT_CHANNELS`,
`backup_restore.ps1`, and an inert `.github/workflows/ci.yml`.

**D6** — `config/boards.yaml` plus strict board resolution.

---

## 5. Defects found that the plan did not anticipate

1. **The monitoring pipeline had never started** (D1). Not "sometimes failed" —
   it raised `TypeError` on every call since it was written. The plan expected
   to *wire* the pipeline; it turned out to be dead code behind a silent
   `except`.

2. **An intermittent full-suite failure** that appeared after D1 and cost
   significant time. A different wall-clock SLO assertion failed each run
   (`p99_latency_ms < 10.0`, then `response_time_ms < 100.0`), always
   marginally (10.506 vs 10.0). Ruled out: functional regression, `lru_cache`
   pollution, GC pressure (profile identical between the 365- and 420-test
   runs), and sustained CPU throttling (a 180 s all-core burn did not
   reproduce it). The trigger was the *number of TensorFlow-loading child
   processes* the new tests spawned: on Windows a child that size makes the OS
   trim the parent pytest process's working set, evicting the parent's own
   TFLite pages so the next timed call eats hard page faults.
   **Fixed without touching a bar**: the `--serve` tests now share one
   module-scoped server instead of booting one each. Same assertions, one
   fewer TF child, suite 214 s → ~100 s, and three consecutive clean runs.
   No test was deleted, skipped, xfailed, retimed, or given retries, and the
   launcher tests remain in the default `pytest` run.

3. **The D4 audit test began flagging itself** once D4 was committed and
   `git ls-files` started returning it — it necessarily contains the banned
   patterns as its own regex and as prose. Excluded by exact path, with the
   resulting gap closed structurally by an AST check on that same file, where
   comments and string literals cannot hide a real call.

4. A leftover diagnostic `conftest.py` from an earlier investigation was
   monkeypatching the two methods the SLO tests measure. Its logging and GC
   modes were inert, so it did not change any outcome, but it was deleted and
   the suite re-run clean before any result was reported.

---

## 6. Still open / out of scope

Stated plainly, because these are the things a reviewer or a customer will ask
about:

- **No real HSM hardware.** The root of trust is software-emulated. Private
  keys live in ordinary process memory and on the ordinary filesystem; an
  attacker with host code execution can extract device-identity keys. The
  `pkcs11` backend is implemented and its failure paths are tested, but it has
  **never been exercised against a physical token** — not even SoftHSM2. See
  `docs/HSM_HARDWARE_BRINGUP.md`.

- **No production CA.** The PKI root is self-signed and `certs/ca.key` is
  generated locally and left unprotected on the gateway host, so anyone with
  read access to that host can mint a trusted certificate. ~~anyone with the
  repo~~ — corrected 2026-08-08: `certs/` is gitignored and was never
  committed. `ZT_PKI_STRICT=1` exists to make this fail loudly in a real
  environment. ~~No CRL, no OCSP, 1-year leaves, no rotation automation~~ —
  §2.7 landed CRL checking (`ZT_PKI_CRL`), 90-day leaves, name constraints and
  expiry reporting; what remains is the CA itself, which is ops. See
  `docs/PKI_PRODUCTION.md` and `PRODUCTION_CA_RESULT.md`.

- **Fleet silicon evidence is a single board.** `config/boards.yaml` has one
  entry, and it is keyed by a *logical name*, not a hardware serial — no serial
  is recorded anywhere in this repo. Every real-silicon number in this project
  comes from that one Nexys A7-50T. There is no multi-board evidence, and the
  registry deliberately refuses unknown boards rather than pretending
  otherwise.

- **CI is inert by design.** `.github/workflows/ci.yml` is documentation of
  intent, disabled by `if: false`. Enabling it requires solving artefact
  distribution (the five frozen artefacts are not in git) and
  hardware-independent test selection. Nothing was pushed.

- **`ZT_RAW_FRONTEND` / `ZT_BOARD_SERIAL` are unset here** and must stay so on
  any host not wired to real silicon.

- **`--force` on the launcher** will serve a gateway that failed readiness. It
  logs which checks failed, but it exists and is a foot-gun.

---

## 7. Reproducing the verification

```bash
python verify_workstream_d.py          # ~2 min, all four checks
python -m pytest -q                    # 525 passed / 0 failed
python -m gateway --check              # ready: true, exit 0
```

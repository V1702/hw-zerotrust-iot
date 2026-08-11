# P4.7 PLAN — ARM THE HELD FLAGS FOR P5

**Committed before any `setx`.** Precedent: `P4_PLAN.md` (`6a7827a`) was committed before the
one promotion P4 made. This plan is the same contract.

## 0. The instruction, and the one thing it collides with

The user's instruction, verbatim in intent: *turn on every held flag, even ones not required for
P5, so we can see how the system behaves fully deployed and judge readiness.*

**The count first, because count drift is F1's axis.** It is **15 held of 19**, not "14–15".
4 are live (`ZT_MODEL_VERSION=v6`, `ZT_WINDOW_ALERT=10:3`, `ZT_TRIAGE_UI=1`,
`ZT_WARMUP_EXCLUDE=2`). All 15 others read `promoted=None` from the hive right now.

**The collision.** "Everything on" and "ready for the final live-traffic run" are not the same
configuration on this host. `P4_RESULT.md` §2 already measured that ~6 of the 15 do not degrade
gracefully — they take the serving path *down*:

- `ZT_HSM_BACKEND=pkcs11` → `HSMBackendUnavailableError`, readiness **not ready**, 6 failed +
  29 errors. There is no PKCS#11 token on this host.
- `ZT_PKI_STRICT=1` → every mTLS context on the dev root raises. That is the feature.
- `ZT_PKI_CRL` truthy-but-not-a-path → **no TLS context builds at all**.
- `ZT_RAW_FRONTEND=1` → benign FP 0.0000 → **1.0000** on a board-less host.
- `ZT_BOARD_SERIAL` → arms the same affine front-end; 10 genuine suite reds.

Arming those does not produce a more-deployed system. It produces a host that **cannot run P5**.

**So this is not a refusal and not a narrowing — it is the readiness finding the user asked
for.** The plan: *measure the all-on configuration, promote every flag that survives, and report
each one that does not as a named readiness gap with its number.* A flag held for a missing
**token**, a missing **CA** or a missing **board** is a procurement gap, not a configuration
choice, and no `setx` can close it.

## 1. Buckets, pre-registered

**A — ARM (the instruction covers these; no further permission sought).**

| flag | value | why it is safe | pre-registered expectation |
|---|---|---|---|
| `ZT_TRIAGE_PERSIST` | `1` | inert without a band; ledger says **set FIRST** | 0 suite reds |
| `ZT_TRIAGE_BAND` | `0.0:0.2` | `<conf_lo>:<margin_lo>`, never a bare float; the P4.6 control value | 2 reds, both **provenance assertions** (P4 §2.2) — read before believing |
| `GATEWAY_CA` | `certs/ca-chain.crt` | the coded default, made explicit | 0 reds |
| `GATEWAY_CERT` | `certs/gateway.crt` | ditto; leaf is the rotated `C2:E1:2B:21…` | 0 reds |
| `GATEWAY_KEY` | `certs/gateway.key` | ditto | 0 reds |

Paths are the **repo-relative literals already coded as defaults** in `mtls_config.py`, not
absolute paths: an absolute path would silently change behaviour for any process with a
different cwd, which is a re-tune disguised as a promotion.

**B — MEASURE, THEN ARM IF CLEAN.** Promote only on a clean targeted+full run; any red is a
finding reported with its count, never a relaxed test.

| flag | candidate value | the open question |
|---|---|---|
| `ZT_ALERT_CHANNELS` | `webhook` | ledger: "moves with the webhook URL or not at all" |
| `ZT_ALERT_POLICY` | `consensus` | last probed **6 reds, 2 genuine**; also a *structural* cost — under `consensus` a lone detected window is never paged |
| `ZT_PKI_CRL` | `certs/crl.pem` | **a PATH.** `certs/crl.pem` exists, so this may be armable at a real value. **UNMEASURED at a valid path** — that is exactly the gap to close |

**C — BLOCKED ON THE USER. No `setx`, both sides measured, put as one question.**

| flag | why it is not mine to set |
|---|---|
| `ZT_RAW_FRONTEND`, `ZT_BOARD_SERIAL` | the user's **own** standing rule, stated one session ago: "NEVER promotable here". A later blanket instruction is not read as revoking a *named* prohibition |
| `ZT_HSM_BACKEND`, `ZT_HSM_PKCS11_LIB` | no token exists; gateway never becomes ready → **P5 impossible** |
| `ZT_PKI_STRICT` | no production CA to point at; the listener cannot build a context on the dev root |
| `ZT_READY_STRICT` | the HSM is emulated *by design* here, so strict pins `ready:false` permanently |
| `ZT_ALERT_WEBHOOK_URL` | promoting it stalls **every** future gateway run 3 s per detection unless a receiver is up. P5 arms the webhook per-run via `--alert-webhook`; promoting it is a **double-arm** |

## 2. Method

1. **Probe first, never `setx` to observe a failure.** `promotion_flag_probe.py` and
   `promotion_suite_under_flag.py` run each candidate in a **fresh child interpreter** — required,
   because `get_inference_engine` is `lru_cache`'d and `FeatureExtractor` resolves its flags at
   construction, so setting env after a singleton exists silently does nothing (the §4.8 `enqueue()`
   bug).
2. **An explicit ALL-ON scenario** — every one of the 15 set at once, in a child — so the user's
   actual question ("how does it behave when everything is deployed") is answered with a
   measurement rather than an argument.
3. `setx` the survivors, `ZT_TRIAGE_PERSIST` first.
4. Verify each via `read_hive()`, **not** `os.environ`: `setx` does not reach a running shell.
5. Full suite **ALONE**, once.

## 3. Gates

| | gate |
|---|---|
| G1 | plan committed before the first `setx` |
| G2 | full suite **ALONE** ≥ **950/0** with every armed flag live |
| G3 | the five frozen md5s unchanged |
| G4 | 0 of 11 model artefacts drifted vs committed git blobs |
| G5 | the 4 already-live flags **undisturbed**, read fresh from the hive |
| G6 | no bar, band or threshold re-tuned; no test relaxed. A red is a finding |
| G7 | bucket C untouched in the hive |
| G8 | every armed flag has a recorded one-line rollback |
| G9 | ALL-ON measured and reported, including what it breaks |
| G10 | PURE WORK — no board, BTNU, ILA, ESP32, v7, base retrain, ep2 |

## 4. Traps

- `setx VAR ""` **blanks** rather than deletes; rollback is stated per flag and verified by hive read.
- `setx` needs a **new shell** to take effect — P5 must start in a fresh session or it will run the
  old configuration while the docs claim the new one. That is F3's exact failure mode.
- `ZT_TRIAGE_BAND` bare float is a parse error; format is `<conf_lo>:<margin_lo>`.
- `ZT_PKI_CRL` truthy non-path takes the listener down.
- Two wall-clock suite tests + `test_handle_attack_dispatch` flake under load — run the suite ALONE.
- Never probe through the driver script: `--stage clean` clobbers the deployed v5.

## 5. Stuck protocol

An md5 moves, an artefact drifts, or a live flag changes → **stop, change nothing further,
report**. Anything ambiguous about promotion beyond bucket A → ask.

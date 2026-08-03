# Documentation + data audit — 2026-08-01

Full scan of the project directory for **stale or wrong data**, run as the pre-flight for
`FUTURE_WORK.md` §4 (triage + oversight dashboard). Scope: all 42 tracked `.md` files, the
model artifact set, and the live code paths that publish model numbers.

**Nothing promoted. No model artefact touched** — five frozen md5s verified before and after
(v1 `9a2f8f4b…`, v5 `ed267812…`, v5 tflite `faf9e423…`, v6 `9379447d…`, v6 tflite
`764bee4e…`).

---

## 0. The rule this audit followed

Three categories, treated differently on purpose:

| category | action |
|---|---|
| **A. Present-tense claims about the live system that are now false** | **Fixed**, with the old value and the reason recorded inline. |
| **B. Historical records** (session handoffs, superseded plans, iteration logs) | **Numbers left exactly as written.** A dated banner was added where a cold reader could mistake history for current instruction. |
| **C. Code/artifact gaps** | Fixed where safe and additive; otherwise recorded as a §4 task with evidence. |

Rewriting category B to "v6 data" would falsify the evidence trail, which is the project's
actual deliverable, and would break invariant 11. `V4_HARDENING_PLAN.md` saying "the live
pipeline stays on v1" is **true history**; it is not an error to correct.

---

## 1. Category A — wrong present-tense data, FIXED

| # | Where | Was | Now | Root cause |
|---|---|---|---|---|
| A1 | `README.md` status line | "full unit suite **248 passing**, model test accuracy **0.9981**" | 525 passing; deployed `zerotrust_ai_v6`, single-trace 0.9969 / macro-F1 0.9973 / p99 1.32 ms, flags and rollback named | Written at Phase 12 and never revised through four model generations and 277 added tests |
| A2 | `README.md` attack-class table | TIMING "per-trace ~30%", CACHE "per-trace ~15%" | **TIMING 0.9925, CACHE 0.9925**, all 8 classes listed with v6 per-class recall + the 9th UNKNOWN head at 97.90% | v1's weakest-class numbers. **Not current since v2 (2026-07-04)** — v2 lifted CACHE 0.08→1.00 and TIMING 0.38→0.81 |
| A3 | `README.md` module map | `models` = "trained artifacts (`zerotrust_ai_v1.{h5,tflite}`)" | v1..v6 listed, v6 marked deployed, v1 marked permanent rollback | Never updated after v2 |
| A4 | `README.md` §1 diagram + `core/sidechannel` row + §7 claim table | "80-dim feats" as *the* front-end | 88-dim under the deployed v6/v5 contract, 80-dim for v1/v2, width resolved by `active_feature_version()` | The 88-dim contract landed at v4 |
| A5 | `README.md` §3 Configuration | no deployment flags documented at all | full flag table: `ZT_MODEL_VERSION`, `ZT_WINDOW_ALERT`, `ZT_RAW_FRONTEND` (+ why it must stay unset here), the **five** Workstream D flags (`ZT_HSM_BACKEND`, `ZT_HSM_PKCS11_LIB`, `ZT_PKI_STRICT`, `ZT_ALERT_CHANNELS`, `ZT_BOARD_SERIAL`) — corrected 2026-08-03, this row said "four", and the two test-only escape hatches | The flags post-date the README |
| A6 | `docs/security_audit_report.md` §1 | "regression suite is **248 tests**" | 525, with the 248→320→365→525 trail | same as A1 |
| A7 | `docs/security_audit_report.md` §1 table | "Model test accuracy / macro-F1 **0.9981 / 0.9981**"; "TIMING/CACHE via burst" | v6's 0.9969 / 0.9973 labelled SYNTHETIC, plus open-set 97.90% and worst-vector 85.67% | Read from `model_metadata.json`, which is **v1's file** |
| A8 | `docs/security_audit_report.md` §7 residual risks | timing/cache row still open; synthetic-data row said validation against ASCAD/DPAv4 was "planned" | timing/cache row struck as closed at v2; synthetic row rewritten as *partly addressed* — ASCAD **and** real Nexys A7 silicon done, but still six captures from one board; two new rows added for the AM-CPA floor and confident-miss failure mode; HSM and PKI rows updated to reflect what D actually shipped | Risks were closed or measured but the register was never revisited |
| A9 | `docs/patent_technical_spec.md` §5.1 | "Model test accuracy 0.9981 / macro-F1 0.9981" sourced to `model_metadata.json` | v6's numbers as the live figures, v1's retained and **labelled historical** | same as A7 |

## 2. Category B — historical docs, banner only, numbers untouched

A dated banner was inserted after the H1 of eight files. It states that the live stack has
served v6 since 2026-07-26, that their "live pipeline stays on v1" / "vN is gate-only"
statements were true when written and are deliberately unedited, and where to read current
state instead.

`V4_HARDENING_PLAN.md` · `V5_FORWARD_PLAN.md` · `V5_SPECIFICITY_PLAN.md` ·
`V5_PE_CONTRAST_STRICT_PLAN.md` · `V6_ACCURACY_PARITY_PLAN.md` · `PHASE_B_TRAINING_BRIEF.md` ·
`V6_NEXT_SESSION_PROMPT.md` · `EP2_G3_CLOSURE_PROMPT.md`

Two of those banners carry a specific correction:

- **`V6_ACCURACY_PARITY_PLAN.md` said "Status: READY, NOT STARTED".** It was executed on
  2026-07-23 and closed NEGATIVE. A cold reader could have re-run a closed negative result —
  exactly the failure mode `FUTURE_WORK.md` §5 exists to prevent.
- **`EP2_G3_CLOSURE_PROMPT.md`** is flagged as *still an open lead* (§3.1), so only its
  deployment statements are stale, not its substance.

**Deliberately NOT touched:** `FRONTEND_DEPLOYMENT_PLAN.md:122` ("blind at depth ≤ 0.18")
refers to **v5**, where the claim is correct — and the 2026-08-01 frontier measurement
confirms it (v5 is flat at its benign floor across the entire depth grid). That file already
carries its own "the live stack now serves v6" note at line 18.

## 3. Category C — code and artifact gaps found

### C1 — `system_health` publishes the wrong model's accuracy · **RECORDED AS §4 TASK T0**

`gateway/api/routes/dashboard.py:24`:

```python
_MODEL_META = Path("models/trained/model_metadata.json")   # <- this is v1's file
```

`_model_accuracy()` returns its `test_accuracy` — **0.9981, v1's bag-mode number** — from
`GET /api/v1/dashboard/system_health`, **regardless of `ZT_MODEL_VERSION`**. The single model
number the dashboard publishes today is the wrong model's, and the endpoint bypasses
`core/model_registry.describe()` entirely — the module that exists precisely so that a
half-applied cutover cannot look healthy.

This is **not** fixed in this audit, on purpose: it is dashboard behaviour, T5 renders
whatever it returns, and changing a live API response belongs inside §4's design rather than
ahead of it. It is now **T0 in `TRIAGE_DASHBOARD_PLAN.md`, to be done first**, with a gate
requiring the endpoint to track the flag in both directions.

### C2 — the deployed model had no metadata file · **FIXED (additive)**

v1–v5 each have a `model_metadata_v*.json`; **v6 had none**, because it is built by
`models/robustness/v6_build/build_v6_raw88.py` (which promotes an aux head onto the frozen v5
base) rather than by a `models/train_model*.py` run, and only the latter emit metadata.

`models/trained/model_metadata_v6.json` now exists. Every number in it is **copied from a
named evidence artifact** — none recomputed, none estimated — and it carries a `provenance`
block saying exactly that, plus SYNTHETIC/REAL separation, the real-silicon figures, the
deployment flags, and the two v6 invariants (never fp16; StopGradient stays a registered
layer). Purely additive: nothing reads it yet, which is what T0 changes.

### C3 — checked and clean

- **No hardcoded model path in the live path.** `gateway/startup.py:133` lists
  `zerotrust_ai_v1.tflite` as a *fallback candidate*, but readiness **fails** if the resolved
  artefact differs from `describe()["model_path"]` — correct by design, not a bug.
- `core/model_registry.py` REGISTRY omits `v3` deliberately (v3 was explored and never
  accepted).
- No feature width is hardcoded outside `feature_extractor.POWER_DIM`, per invariant 8.

---

## 4. Live configuration, verified at audit time

```
model_version v6 · model_path models/trained/zerotrust_ai_v6.tflite · backend tflite
feature_version 2 · feature_dim 88 · n_classes 9 · open_set true
window_alert 10:3 ARMED · raw_frontend null (correct on this synthetic host)
rollback ZT_MODEL_VERSION=v1
```

## 5. Gate evidence

| check | result |
|---|---|
| `pytest` | **525 passed / 0 failed** |
| `verify_v5_gates.py` | **10/10 PASS** (G1–G10) |
| `verify_g10_pjdl_closure.py` | **PASS** (amended gate, 12/12) |
| `verify_workstream_d.py` | **PASS 4/4** |
| `python -m gateway --check` | `ready: true` (Influx/Redis unreachable — services not up on this host, `require_services: false`) |
| five frozen artefacts | md5-identical before and after |

## 6. What is genuinely left before §4 can start

1. **T0** — the `system_health` fix above. First task of §4.
2. **One input owed by the user: windows per board per day.** Queue volume =
   `windows_per_day × 0.0067` at the recommended `m<0.20` band under 10:3 consensus. Without
   it the queue rate is a fraction, not a rate.

Nothing else blocks §4. Its three hard prerequisites (D1 launcher, D2 secrets, D5 `/metrics`)
all landed in Workstream D, and Step 0's queue-rate measurement is done.

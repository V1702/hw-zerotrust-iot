# Workstream B handoff — wire v6 into the live runtime

> # ✅ COMPLETE — 2026-07-26. SIGNED OFF BY THE USER; **v6 IS LIVE.**
> B0–B6 executed as written plus B7 (readiness observability). The user signed off on 2026-07-26 and
> the cutover was applied: `ZT_MODEL_VERSION=v6` is set persistently at Windows **user scope**
> (`setx`), so the live stack resolves to v6 / 88-dim / open-set / tflite.
> **Rollback stays one line: `setx ZT_MODEL_VERSION v1` (or unset — the code default is v1).**
> `ZT_RAW_FRONTEND` is deliberately **left OFF** here; see §5 Closure. The checklist below is
> preserved verbatim as the historical record.

> **Greenlit by the user 2026-07-23.** Bounded **integration**, NOT research. Source of truth for
> the checklist: `V6_ACCURACY_PARITY_PLAN.md` §"WORKSTREAM B" (lines 202–237) + its COMMON FIXES
> (lines 241–283). Prior-session context and traps: `V6_AUX_GATE_LEDGER.md`.

---

## 0. State at handoff

- **Deployed model:** `models/trained/zerotrust_ai_v6.h5`, md5 `9379447D2F3AAD9D366F64DB994389DF`.
  10/10 gates + 12/12 PJDL + AM-CPA all-blockers & stretch. Validated on Nexys A7-50T 2026-07-21.
- **Workstream A: CLOSED NEGATIVE.** Nothing promoted, no candidate replaces v6. Do not reopen it.
- **v5 guards:** `.h5` `ED267812F9E67BA38BB8923175A4759E`, `.tflite` `FAF9E42389E55FB69ABAB881D2EF242A`.
- **Uncommitted working-tree changes** (local only, never pushed): `build_v6_raw88.py`,
  `models/training_v2/trainer.py` (`graft_aux`), `V6_AUX_GATE_LEDGER.md`,
  `V6_ACCURACY_PARITY_RESULT.md`, `models/robustness/v6_build/probes/`. **Commit these locally
  before starting B** so an integration mistake can't lose them.
- **Verified facts** (re-checked at handoff, not recollection):
  - `models/trained/zerotrust_ai_v6.tflite` **does not exist**.
  - `core/sidechannel/feature_extractor.py:21` is `POWER_DIM = 80`, **no `feature_version` knob**.
  - `vlsi/sca/raw_frontend.py` exists (`AffineFrontEnd`), not wired into the live path.

---

## 1. Standing invariants (unchanged, non-negotiable)

1. **LOCAL ONLY — never `git push`.** Pre-patent.
2. **Never self-promote.** The cutover is presented for explicit user sign-off before it serves traffic.
3. **md5-guard v5 `.h5`/`.tflite` and `zerotrust_ai_v6.h5` before and after every step**, plus
   `git status`. **"exit 0" is not evidence** — verify.
4. **Do NOT delete `zerotrust_ai_v1.h5`** — `verify_phase12_FINAL.py:68` hardcodes its existence,
   and v1 is the one-line rollback.
5. Every cutover change goes **behind a reversible flag/env**. Rollback must stay one line.
6. **`StopGradient` stays the registered custom layer** (`core/ai_defense/sg_layer.py`) — never a
   Python `Lambda` (Keras 3 `safe_mode` rejects it; was a historical gauntlet blocker).
7. **NEVER pair a trailing `&` with the Bash tool's `run_in_background`** — orphans the job, EXIT
   traps never fire, wrapper still says "exit 0".
8. **Never run `train_model_v5.py --stage calib|adv`** — it clobbers 6 deployed artifacts. Not
   needed anywhere in B.
9. No benchmark gaming: no eval-generator edits, no metric redefinition, no loosened bars.

---

## 2. The one real gap

The runtime **already** accepts 9-class open-set 88-dim models — `inference_engine.py` reads the
feature dim from the loaded tensor (lines 114/119) and auto-names a 9th `UNKNOWN` head
(`_build_prediction`, 168–171); `attack_classifier.py` maps `UNKNOWN(8) → MEDIUM → ALERT_OPERATOR`
(46, 70, 139); `response_engine.py` handles UNKNOWN non-destructively (153–160). **No downstream
redesign is needed.**

**But the live feature extractor is hardcoded 80-dim** and cannot emit v6's 88-dim contract. The
88-dim synthesis (`batch_power_features(feature_version>=2)`, `generate_dataset.py:206/243`) lives
only in the training/eval stack. **This is the blocking item.**

---

## 3. Execution checklist (in order)

### B1 — Export and verify `zerotrust_ai_v6.tflite`
Does not exist yet. Confirm the `StopGradient` layer converts (`tf.stop_gradient` is forward-identity
→ folds away). **Acceptance:** `tflite argmax == h5 argmax` on a fixed eval set (byte-equivalence
check), and v5's `.tflite` md5 still `FAF9E423…`.

### B2 — Upgrade the live `FeatureExtractor` to feature_version=2 (88-dim) ← the real work
Add the extra 8 spectral descriptors from `batch_power_features`'s v2 branch behind a version flag;
keep 80-dim as the default until B3 flips. **Acceptance:** the live 88-dim vector **byte-matches**
`batch_power_features(feature_version=2)` offline on the same input. Do not accept "close".

### B3 — Re-point config behind a flag/env (reversible)
`gateway/startup.py` (lines 88–89) · `inference_engine.py` default (line 64) ·
`attack_classifier.DEFAULT_MODEL` (line 17) → v6. Keep v1 as one-line rollback; do not delete it.

### B4 — Re-validate the FULL live stack on v6 (Docker up)
`verify_phase12_FINAL` (was 11/11 on v1) · the 25 e2e + penetration tests · the detect→action
chains (SPA → key-rotate < 200 ms; COMBINED → isolate → HSM-wipe → alert < 100 ms).
**Plus: add the missing `UNKNOWN → ALERT_OPERATOR` e2e test** — no such test exists in the 25-test
set, and the 9th head is new to the live path. This is the highest-value new coverage in B.

### B5 — Wire the real-silicon raw front-end
`vlsi/sca/raw_frontend.py` `AffineFrontEnd` as a pre-feature stage. **Motivation is concrete:**
`vlsi/reports/v5rs_realsilicon_zerotrust_ai_v6.json` shows the RAW regime at **FP 1.0 / all→UNKNOWN**
precisely because the front-end was not in the path. Unlike Workstream A's 3 synthetic traces, this
is a genuine field defect.

### B6 — Latency/SLO recheck
v6 offline p99 ≈ 1.3 ms vs the 10 ms SLO; confirm end-to-end under the live harness.

---

## 4. Deliverable and stop condition

A **reversible, flag-gated cutover** with the full live-stack suite green on v6, presented with
evidence (before/after test counts, latency, md5 guards, `git status`) — **then STOP for explicit
user sign-off** before it serves real traffic. Never self-promote.

If genuinely stuck on a critical error: dispatch **one** Opus 5 (high) subagent with a sharp,
self-contained problem statement, apply the fix, move on — do not thrash or re-plan.

---

## 5. Closure — what was actually delivered

**Status: COMPLETE 2026-07-26, pending user sign-off. NOT PROMOTED.**

### The cutover

| | |
|---|---|
| Enable v6 | `ZT_MODEL_VERSION=v6` |
| **Rollback (one line, verified live)** | **`ZT_MODEL_VERSION=v1`** |
| Real-silicon front-end (independent, opt-in) | `ZT_RAW_FRONTEND=vlsi/reports/frontend_calibration.json` |
| Default with no env set | v1 · 80-dim · closed-set · front-end off — byte-identical to pre-B behaviour |

### Per-step results

| Step | Delivered | Evidence |
|---|---|---|
| B0 | Working tree committed locally | `f16c5be`, 493 files; ~700 MB regenerable scratch gitignored |
| B1 | `zerotrust_ai_v6.tflite` exported + verified | `348e2c7`; md5 `764BEE4E…`; argmax **3800/3800** vs h5 |
| B2 | `FeatureExtractor(feature_version=2)` → 88-dim | `f3549dd`; **byte-equal** to `batch_power_features(v2)` |
| B3 | `core/model_registry.py` — one switch, all call sites | `9790983`; 11 tests |
| B4 | Full live stack green on v6 | `9d0c8f5`; `verify_phase12_FINAL` 11/11 + 12/12 phases; new UNKNOWN e2e |
| B5 | `AffineFrontEnd` wired as a pre-feature stage | `5a1bf73`; real-silicon **FP 1.0000 → 0.0110** on held-out run06/08/11 |
| B6 | Latency SLO re-checked under the live harness | `5a1bf73`; inference p99 **3.0 ms**, chain+front-end **7.8 ms** vs 10 ms SLO |
| B7 | Both cutover flags visible in `/ready` | this commit; `describe()` reports front-end state; broken calibration fails readiness |

### B7 — why it was added beyond the checklist

The checklist produced **two** independent flags, but readiness reported only one. On real silicon
they are not independent in effect: `ZT_MODEL_VERSION=v6` **without** `ZT_RAW_FRONTEND` is exactly
the configuration measured at **FP 1.0 / all-benign→UNKNOWN**. A half-applied cutover would have
looked healthy on `/ready` and then flooded the operator. `describe()` now reports
`raw_frontend` / `raw_frontend_active` / `raw_frontend_error`, and a configured-but-unloadable
calibration file fails readiness rather than silently serving the uncalibrated path:

```
v1  fe=None                                     active=False ready_ok=True
v6  fe=None                                     active=False ready_ok=True    <- visible, not inferred
v6  fe=vlsi/reports/frontend_calibration.json   active=True  ready_ok=True
v6  fe=vlsi/reports/nope.json                   active=False ready_ok=False   FileNotFoundError
```

### Test counts

| Configuration | Before B | After B |
|---|---|---|
| v1 default (rollback path) | 315 passed + 1 skipped | **319 passed + 1 skipped** |
| v6 cutover | — | **320 passed** |
| e2e + penetration | 25 | **26** (new `UNKNOWN → ALERT_OPERATOR`) |
| `verify_phase12_FINAL` | 11/11 (v1) | **11/11 + 12/12 phases** under v1 *and* v6+front-end |

### Two findings worth carrying forward

1. **fp16 is unsafe for v6.** The project-standard fp16 TFLite conversion scored 3795/3800, and all
   5 misses were AM-CPA traces where h5 says UNKNOWN and fp16 says a known class — a detection loss
   on the exact path v6 exists to cover. Cause: the aux gate is `sigmoid(50·(a−τ))`, so fp16
   rounding is amplified ~50× near τ. **v6 ships float32** (+1 MB). Revisit only under a hard flash
   constraint, and re-run `models/export_tflite_v6.py` acceptance if so.
2. **Four harnesses hardcoded the 80-dim width** (`test_e2e.py`, `test_penetration.py`,
   `benchmark.py`, `verify_phase5/6.py`) and fed v6 an 80-dim vector. All now follow
   `active_feature_version()`; bars stayed exact-equality — no generator edited, no metric redefined.

### Known, accepted, not fixed

- **One unidentified flaky failure** in a single v1 full-suite run during Docker startup load; did
  not reproduce in 4 subsequent full runs, nor in the 2 runs at closure. The wall-clock assertions
  (`inferences_per_sec >= 100`, `response_time_ms < 100/200`, `pol_eval_speed`) have ~3× margin —
  enough normally, not enough against four containers starting on the same box. Harness fragility,
  not a product defect; **bars deliberately left untouched** (invariant §9).
- **Windows scheduler jitter** produces isolated 25–41 ms single-sample outliers across *all*
  configurations including v1 and front-end-off. p99 is stable at n=1000; do not read n=200 p99.
- **B5 evidence uses the 91 held-out windows** (run06/08/11); run01/02/03 were consumed by
  calibration. The result tracks the offline bridge's 0.0094 on the full 213-window corpus.
- **`ZT_MODEL_PATH` bypasses feature-width derivation.** Setting it without `ZT_MODEL_VERSION` fails
  loudly with a reshape `ValueError` — never a wrong answer — so it is left as an escape hatch.

### Invariants at closure

Local only, never pushed (no git remote configured). Working tree clean. `zerotrust_ai_v1.h5`
present and untouched. md5 guards all intact:

```
v1 .h5      9A2F8F4B8F077E65AD695253A8FC908A   (rollback target, never deleted)
v5 .h5      ED267812F9E67BA38BB8923175A4759E
v5 .tflite  FAF9E42389E55FB69ABAB881D2EF242A
v6 .h5      9379447D2F3AAD9D366F64DB994389DF
v6 .tflite  764BEE4E271D76384965DF242C65B5B2   (new, B1)
```

### Stop condition — HONOURED, then released by the user

Nothing was self-promoted. The work stopped with `describe()` returning `model_version: v1`, and the
user signed off on 2026-07-26 with "set it".

### Cutover as applied (2026-07-26)

`setx ZT_MODEL_VERSION v6` — persistent at Windows **user scope**, not machine scope and not `.env`.
**`.env` would not have worked:** nothing in the Python path calls `load_dotenv`; `.env` is consumed
by `docker-compose` only, so a `ZT_MODEL_VERSION` line there would be silently inert.

Verified on the AMBIENT setting (no explicit override in the shell):

```
model_version v6 · model_path models/trained/zerotrust_ai_v6.tflite · backend tflite
feature_version 2 · feature_dim 88 · n_classes 9 · open_set true · readiness ok
320 tests passed · verify_phase12_FINAL 11/11 · all 12 phases PASS
```

**`ZT_RAW_FRONTEND` intentionally left OFF.** Its constants are calibrated to the Nexys A7-50T RO
sensor (`mu_dev` ≈ 2860 LSB); applying them to this box's synthetic traces would distort inputs the
model handles correctly as-is. It must be switched on **only** on the real-silicon deployment, where
OFF is the measured FP-1.0 regime. Both states are now visible in `/ready`.

**Rollback (one line, unchanged):** `setx ZT_MODEL_VERSION v1`, then open a new shell — or clear the
variable entirely, since the code default is v1. `models/trained/zerotrust_ai_v1.*` remain in place.

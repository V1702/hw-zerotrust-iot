# Workstream B handoff — wire v6 into the live runtime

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

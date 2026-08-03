# Fresh-session prompt — V6 accuracy parity + runtime deployment

> **HISTORICAL RECORD — banner added 2026-08-01. Do not follow this file's deployment statements.**
> Both workstreams it describes have been run: A closed NEGATIVE 2026-07-23, B cut v6 over on 2026-07-26.
> The live stack has served **`zerotrust_ai_v6`** since the Workstream B cutover (2026-07-26, `ZT_MODEL_VERSION=v6`, rollback `=v1`), with `ZT_WINDOW_ALERT=10:3` armed.
> Every "the live pipeline stays on v1" / "vN is gate-only" statement below was **true when written** and is kept unedited on purpose — this file is evidence, not documentation of the current system.
> For current state read `current_state.md`, `README.md` and `FUTURE_WORK.md`.


Copy the block below verbatim into a fresh session. Two ordered workstreams:
A (primary) bring v6's clean accuracy to parity with v5 without losing the AM-CPA
coverage win; B (REQUIRED END-STATE) wire the validated v6 champion into the live
runtime — today the gateway still serves v1, and the project is not "done" until v6
actually serves traffic. B is mandatory eventual work, not optional; only its timing is
flexible (after A, this session or a later one). The ep2 v5 work IS optional — it's the
appendix, read the "why" note before touching it. This targets a patent + a paper:
rigor and honesty are the bar; a well-evidenced negative result is a valid deliverable,
a fabricated positive is not.

---

## CONTEXT (2026-07-21, all local, no push, pre-patent)

- **Live runtime pipeline runs `zerotrust_ai_v1`** (`gateway/startup.py`,
  `inference_engine.py` default = `zerotrust_ai_v1.tflite`). v2/v4/v5/v6 are
  GATE-ONLY adopted hardened artifacts — champions, not the wired runtime model.
  Wiring any of them into the gateway is a separate step needing explicit sign-off.
- **`zerotrust_ai_v6` is the current champion** (promoted + committed on `main`,
  tag `v6-amcpa-complete`). v6 = **frozen** `zerotrust_ai_v5.h5`
  (md5 `ed267812f9e67ba38bb8923175a4759e`, tflite `faf9e42389e55fb69abab881d2ef242a`)
  + a raw88 open-set aux gate: `GlobalAvgPool(input) -> Dense32 relu ->
  sigmoid(clock_phase_aux) -> StopGradient -> 9-way UNKNOWN`. Artifact
  `models/trained/zerotrust_ai_v6.h5` (md5 `9379447d2f3aad9d366f64db994389df`).
- v6 gauntlet is green: `verify_v5_gates.py` 10/10, `verify_g10_pjdl_closure.py` 12/12,
  AM-CPA gate all blockers + AM-3 stretch (`models/robustness/eval_amcpa_gate.py`),
  real-silicon (Nexys A7) no regression.
- G3 uses the amended metric `evasion_success_rate_detection` (= pred!=true AND
  pred!=UNKNOWN), legacy key retained (`evaluate_robustness.py::_summary`,
  `verify_v5_gates.py`).
- The graft is productionized: `models/training_v2/trainer.py::V2Trainer.graft_aux`
  takes `aux_input="raw88"`, `use_stop_gradient=True`, `standardize=(mu,sd)` (v5 default
  byte-identical). Build driver `models/robustness/v6_build/build_v6_raw88.py`; gauntlet
  `models/robustness/v6_build/run_gauntlet.ps1 -Candidate <h5> -Tag <tag>`.
- Read first: `current_state.md` ("V6 AM-CPA HARDENING COMPLETE"), memory
  `v6_g3_stopgradient_nextstep`, `vlsi/ENG_NOTES.md`.

## HARD CONSTRAINTS
- Deployed `zerotrust_ai_v5.h5` (md5 `ed267812…`) + `.tflite` (`faf9e423…`) must
  **never change** — md5-guard both before/after every step. Never overwrite v1–v5.
- No benchmark gaming: never touch an eval-side generator, redefine a metric, or loosen
  a bar. The AM-CPA eval family (`models/robustness/amcpa_family.py`, held-out depths)
  stays disjoint from training.
- No security-gate amendment (AM-CPA blocker bars + G3 0.21 are hard).
- Promotion needs explicit user sign-off after a full pass: `verify_v5_gates.py` 10/10
  + `verify_g10_pjdl_closure.py` 12/12 + AM-CPA gate (all blockers + AM-3 stretch) +
  real-silicon recheck. Plan up to that gate; never self-promote.
- LOCAL ONLY, no push. Fixed seeds; never re-run for variance.
- **Plan before executing. When stuck on a critical error, dispatch a separate Opus 4.8
  (high) agent with a sharp, self-contained problem statement, get the fix, then apply
  it** — do not thrash.

## THE TASK — bring v6 clean accuracy to parity with v5

**Ceiling, up front (do not chase past it):** v6 is frozen-v5 + a gate that only
*subtracts* (routes inputs to UNKNOWN). On the 8 known classes it can only equal or
lose vs v5 — never win. So the target is **parity at v5's 0.9978, not above.** Beating
0.9978 would require a better CNN base, which is out of scope here (see the ep2 appendix).

**The gap:** v6 clean 8-class acc 0.9969 vs v5 0.9978 — entirely the raw88 aux gate
soft-firing on **3/400 benign traces** -> UNKNOWN (NO_ATTACK recall 0.9975 -> 0.9900);
all 7 attack-class recalls are byte-identical to v5. Evidence:
`models/robustness/reports/deployment_readiness_v6raw88sg.json` (benign confusion row
`[396,0,0,1,0,0,0,0,3]`).

**Honesty reframe (state it in the write-up):** this is on SYNTHETIC benign. On REAL
silicon v6's domain-matched benign FP was 0.94% — *lower* than v5's 1.09%
(`vlsi/reports/v5rs_realsilicon_zerotrust_ai_v6.json`), and in bag-mode (the deployed
decision mode) both v5 and v6 score 1.000. This is a synthetic-specificity polish, not
a real-world defect.

**The lever (aux gate only — the CNN never moves):** operating point lives in
`build_v6_raw88.py`: `TAU_Q = 0.980` (tau = that quantile of the benign+clean-carrier
pool), the benign negative pool (`Fbn`, `Fbn_clean`), `BAND = (0.05, 0.30)`, `HID = 32`.
Evaluate (decide which survive; don't assume):
1. Raise `TAU_Q` (0.985 / 0.990) — measure benign-FP vs AM-CPA depth-0.10/0.05 recall.
2. Benign hard-negative mining: identify the 3 firing benign families, add as explicit
   aux-0 negatives, retrain the aux head, re-fold via `graft_aux`.
3. Both jointly minimized.

**Target (all hold simultaneously):** clean acc >= 0.9978 and NO_ATTACK recall >= 0.9975;
AM-CPA all blockers + AM-3 stretch still PASS (keep depth-0.10 flag >= 0.90, depth-0.18
= 1.0, benign floor AM-5 <= 0.02); `verify_v5_gates.py` 10/10, `verify_g10_pjdl_closure.py`
12/12; real-silicon no regression; v5 md5/tflite unchanged.

**Kill criterion (cap the search):** if no tau/pool operating point removes the synthetic
benign false-fire without pushing AM-CPA depth-0.10 recall below 0.90 (or failing any
gate), STOP: report the benign-FP-vs-AM-coverage frontier as a quantified tradeoff and
present it for user decision. Max 4 aux-head retrains. Not an open-ended search.

**Deliverable:** rebuild via `graft_aux` (single source of truth), re-run the full
gauntlet + AM-CPA gate + real-silicon recheck under a new tag, produce a v6-accuracy
report, and stop at the user sign-off gate. If promoted, it supersedes the current v6
(bump artifact + tag, re-verify v5 md5). Update `current_state.md`, memory, `ENG_NOTES.md`.

---

## WORKSTREAM B (do after A, or in a future session) — wire v6 into the live runtime

Today the gateway serves `zerotrust_ai_v1`; v6 is a gate-only champion. Promoting v6 to
the ACTUAL runtime is a bounded, well-defined integration task (NOT research). The
runtime already accepts 9-class open-set models — `inference_engine.py` auto-detects the
88-dim feature path and the 9th head, and `attack_classifier.py` already maps
`UNKNOWN(8) -> MEDIUM -> ALERT_OPERATOR`. So no downstream redesign is needed. Checklist:

1. **Export + verify `zerotrust_ai_v6.tflite`.** Only the `.h5` exists; the gateway
   loads `.tflite`. Confirm the `StopGradient` custom layer converts (tf.stop_gradient is
   forward-identity, should fold away) and that tflite argmax == h5 argmax on a fixed
   eval set (byte-equivalence check, like the graft equivalence test).
2. **Confirm the live feature path emits feature_version=2 (88-dim).** The tiled path
   must produce v6's 88-dim contract vector, not v1's 80-dim. Trace the gateway's feature
   extractor; add the v2 extractor if it currently hardcodes v1.
3. **Re-point config** (behind a flag/env, reversible): `gateway/startup.py`,
   `InferenceEngine` default, `attack_classifier.DEFAULT_MODEL` -> v6. Keep v1 as a
   one-line rollback.
4. **Re-validate the FULL live stack on v6** (Docker up): `verify_phase12_FINAL` (was
   11/11 on v1), the 25 e2e + penetration tests, and the detect->action chain
   (SPA->key-rotate, CRITICAL->isolate->HSM-wipe->alert, and the NEW UNKNOWN->alert path).
   None of these have run against v6 yet.
5. **Wire the real-silicon raw front-end** (`vlsi/sca/raw_frontend.py` affine calibration)
   so the raw-scale regime is handled in the field, not just domain-matched captures.
6. **Latency/SLO recheck under the live harness** (v6 offline p99 ~1.3ms, well under the
   10ms SLO, but confirm end-to-end).

Deliverable: a reversible, flag-gated runtime cutover to v6 with the full live-stack
suite green on v6, presented for explicit user sign-off before it serves real traffic.

---

## APPENDIX (OPTIONAL, LOW PRIORITY) — ep2 G3 closure

Do this ONLY if, after the task above, you specifically want a stronger v5 *base* model
(not required to complete v6 accuracy work). Why it's optional:
- It's a different lever: `EP2_G3_CLOSURE_PROMPT.md` (repo root) targets adopting a
  better-trained v5 CNN (`_v5i16b_g3fz_ep2`, acc8 0.9991, p-e +0.0175, PJDL +0.005),
  which is the only way to beat 0.9978 on the *base*. The v6 task above cannot.
- ~~But the accuracy gain is marginal (+0.0013), it is BLOCKED by G3 (0.2167 vs 0.21),
  and the 31-checkpoint Pareto sweep predicts a negative result is the likely outcome.~~
  **CORRECTED 2026-08-03 (`EP2_G3_FINETUNE_RESULT.md`): ep2 is NOT blocked by G3.** The
  0.2167 was seed-mismatched and on the pre-amendment legacy PGD key; on the gate as
  committed, ep2 reads **0.1100** vs deployed ep6 **0.1233**, bar ≤0.21 — it passes, and
  beats the deployed model. ep2 screens **10/10 + PJDL 12/12 unmodified**. The accuracy gain
  is still only +0.0013, and the re-graft cost below is unchanged — so this remains
  optional, but it is now **an available candidate, not a blocked one**.
- Nothing is lost by deferring: if ep2 is ever closed later it becomes a new v5 base,
  and you would then re-graft v6 on it (`build_v6_raw88.py` -> `graft_aux`) and re-run
  the full v6 gauntlet + AM gate + real-silicon before any v6 re-promotion.

If you do pursue it, execute `EP2_G3_CLOSURE_PROMPT.md` verbatim — it is a complete,
self-contained brief (three failed approaches not to re-propose, frozen-CNN constraint,
the calib/adv artifact-overwrite trap, the temperature-invariance measurement trap).

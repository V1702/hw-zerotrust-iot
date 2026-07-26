# WORKSTREAM C — Real-Silicon Front-End Wiring + Red-Team Operational Fixes

Status: **COMPLETE — 2026-07-26.** Successor to `WORKSTREAM_B_HANDOFF.md`
(COMPLETE — v6 is live via `ZT_MODEL_VERSION=v6`). Two tracks, C1 and C2, both required
before the system can defend real hardware. Both executed; all gates green; nothing pushed;
nothing self-promoted.

| track | outcome |
|---|---|
| **C2.1** `ZT_WINDOW_ALERT` | DONE. Flag arms `enable_sliding_window` in `MonitoringPipeline`, surfaced in `describe()`, fails readiness when misconfigured. Default unset = prior behaviour. 25 new tests. |
| **C2.2** re-point v5 → v6 | DONE. Plan + `v5rs_raw_eval.py` re-pointed; RF-1..RF-8 **re-measured** on v6 (all PASS), not re-labelled. |
| **C1** front-end wiring | DONE. Stages 0–5, gates **FD-1..FD-11 all PASS**. `core/ai_defense/raw_ingest.py` + real-silicon HIL entry point. Evidence: `vlsi/reports/frontend_deployment_execution.json`. |
| **C2.2/C2.3/C2.4** report amendment | DONE. `RED_TEAM_EVALUATION_V6.md` §6: wrong cause corrected, double-counted grade corrected, omitted battery folded in (true mean **97.90%**, not 98.94%), AM-CPA coverage gap recorded. |

**Measured headline (held-out REAL silicon, 91 windows, v6, through the newly wired path):**
benign FP **1.000 → 0.011**, DPA any-attack recall **1.000**, uncalibrated control FP
**1.000**. Full suite **365 passed / 0 failed** (baseline 320). All five frozen model
artefacts md5-identical before and after every step.

**Still behind the sign-off gate:** `ZT_RAW_FRONTEND` remains **OFF**. C1 built and proved
the path; turning it on for a board is a deployment decision, not a code change.

**§4 obligation discharged at close:** the user must be asked whether to proceed with
Workstream D — *filing* (C is sufficient) vs *fielding* (D is required).

Scope was set by two inputs: `FRONTEND_DEPLOYMENT_PLAN.md` (the RAW affine front-end,
planned 2026-07-20, never implemented) and `RED_TEAM_EVALUATION_V6.md` (independent
adversarial audit, 2026-07-26), reviewed against its own artifacts this session.

---

## §1 INVARIANTS — carried forward verbatim from Workstream B §1

1. **LOCAL ONLY.** Never `git push`. Pre-patent.
2. **Never self-promote.** Nothing serves traffic without an explicit user sign-off gate.
3. **md5-guard before and after every step**, plus `git status`. "exit 0" is not evidence.
   - v1 `.h5` `9A2F8F4B…` · v5 `.h5` `ED267812…` · v5 `.tflite` `FAF9E423…`
   - v6 `.h5` `9379447D…` · v6 `.tflite` `764BEE4E…`
4. **Never delete `zerotrust_ai_v1.h5`** — `verify_phase12_FINAL.py:68` hardcodes it and v1
   is the rollback.
5. **Every change behind a reversible flag**; rollback stays one line.
6. `StopGradient` stays a registered custom layer, never a `Lambda`.
7. Never pair a trailing `&` with Bash `run_in_background` (kills the EXIT trap silently).
8. Never run `train_model_v5.py --stage calib|adv` — clobbers 6 deployed artifacts.
9. **No benchmark gaming.** No eval-generator edits, no metric redefinition, no loosened bars.
10. **Never convert v6 to fp16 TFLite.** The aux gate is `sigmoid(50·(a−τ))`; fp16 rounding is
    amplified ~50× and silently flips AM-CPA UNKNOWN → known class (3795/3800). v6 is float32.
11. **Never hardcode the feature width.** Anything building power features calls
    `active_feature_version()`. Four harnesses had 80 baked in and fed v6 an 80-dim vector.

---

## §2 TRACK C1 — Wire the RAW affine front-end into the live inference path

### C1.0 Why
`vlsi/sca/raw_frontend.py` is validated but **not wired**: it is imported only by
`v5rs_bridge.py` and `v5rs_raw_eval.py`, both offline. Nothing under `core/ai_defense/`
touches it. A live deployment feeding raw on-chip RO counts to `InferenceEngine` today has
**no normalization stage at all** and reproduces the measured benign **FP = 1.0**.

This is the single seam between "the detector works on real hardware in evaluation"
(real FP 1.09%, DPA recall 0.99, six Nexys captures) and "the gateway defends real hardware."

### C1.1 Execute `FRONTEND_DEPLOYMENT_PLAN.md` as written — do not re-plan
That document is the spec: §4 design, §5 file-by-file change list, §6 Stages 0–5, §7 gates
FD-1..FD-11, §8 the problems-you-will-hit section. Read it first, in full.

**Its §1.5 sequencing block is now SATISFIED and must not re-gate the work.** It said to
land two loophole fixes first; both have since resolved:
- Loophole 1 (V5 p-e strict closure) — closed NEGATIVE, `v5_pe_frontier_negative_result.md`.
  No new weights were adopted, so the frozen fingerprints still hold.
- Loophole 2 (AM-CPA low-depth floor) — closed by V6, which did **not** fall back to
  `feature_version=3`. Feature space is still fv2/88-dim, so `REF_MEAN`/`REF_STD` stand.

**But the plan is pinned to v5 and the deployed model is now v6.** Before Stage 0, re-point:
- Plan header + FD-1/FD-2 constants: v5 `ed267812…` → the v6 artifact actually served.
- `vlsi/sca/v5rs_raw_eval.py:49` (`MODEL_MD5`).
- FD-3's "10 V5 gates" → v6's gate set.
- FD-4/FD-7's RF-1..RF-8 numbers must be **re-measured against v6**, not re-asserted.
  Per the plan's own §1.5.5 this is a re-run, not a re-label.
- `mu_dev`/`sd_dev` are properties of the **board**, not the model — no recalibration
  campaign is needed (plan §1.5.4).

### C1.2 The central hazard, restated
The affine map applied to already-normalized synthetic data is catastrophic:
`(1.6 − 2859.0)·0.118844 + 1.6004 ≈ −338.3`. Every synthetic gate would regress.
Resolution is plan §3.2 **Scheme A**: explicit `frontend=None` default, identity no-op,
proven byte-equal by FD-6. Schemes B (auto-detect by scale), C (ambient calibration file),
and D (in-band sentinel) are REJECTED — do not reintroduce them.

### C1.3 Check first, before Stage 2
Plan §2.5 flags an unverified assumption: scan `gateway/api/routes/{monitoring,devices,dashboard}.py`
for an endpoint that accepts a raw trace payload. If one exists it is the true integration
point and takes priority over the generic wrapper.

---

## §3 TRACK C2 — Red-team fixes that are genuinely operational

Audit reviewed 2026-07-26. Battery B numbers verified against
`models/robustness/reports/robustness_v6_ood.json` — **exact match, no fabrication.**
Three items below are real; the rest of the report is framing to correct, not defects.

### C2.1 REAL CODE FIX — sliding-window consensus is never enabled in the live path
The report's Mandatory Guardrail #2 ("edge inference must run in bag/sliding-window mode")
is **not implemented**. `enable_sliding_window()` (`core/ai_defense/inference_engine.py:230`)
is called from exactly three places — `models/robustness/evaluate_robustness.py:318`,
`models/robustness/evaluate_ood.py:145`, and `tests/unit/test_ai_inference.py:64`. All
offline. `MonitoringPipeline` (`gateway/startup.py:182`) builds an engine that leaves
`self._window = None`, so the `window_alert` read at `core/ai_defense/monitoring_pipeline.py:99`
is permanently `False`.

Every mitigation the audit leans on — the 5% thermal-ramp leak, the 14% markov leak —
exists only in evaluation scripts. **The deployed system is single-trace only.**

Fix: new flag `ZT_WINDOW_ALERT="<size>:<threshold>"`, default **unset = today's behavior**.
When set, `MonitoringPipeline` calls `enable_sliding_window(size, threshold)`. Surface the
resolved value in `core.model_registry.describe()` alongside the other two flags, same
rationale as B7 — a guardrail an operator cannot see is a guardrail that silently isn't there.
Rollback: unset the variable.

Gates: existing 320 tests unchanged with the flag unset; new unit tests proving the flag
parses, that unset is byte-identical to today, and that `10:3` reproduces the harness's
campaign behavior on a fixed seed.

### C2.2 CORRECT THE REPORT — Guardrail #1 names the wrong cause
`RED_TEAM_EVALUATION_V6.md` §5.1 blames the raw-trace collapse on missing DSP and prescribes
"frontend DSP must execute `batch_power_features`, feature_version=2, 88-dim." **The raw
cohort already went through exactly that** — `evaluate_ood_v6.py:95` is the only feature path
in the script. The guardrail as written would change nothing.

Real cause is in the report's own metadata: `real_raw_mean −11.5392 / std 25.7421` vs
`synthetic_benign_ref_mean 1.6004 / std 0.1765`. Amplitude/offset domain mismatch saturates
the 8 raw-stat and 64 FFT dims; all 2000 traces collapse to `NO_ATTACK` at confidence 1.0.
That is precisely what Track C1 fixes.

Corrected guardrail: **`ZT_RAW_FRONTEND` must be ON with a board-matched calibration.**

Also correct §3's rating matrix: raw `NO_ATTACK` "100% specificity, A+" and raw `DPA`
"0%, F" are **the same degenerate collapse**, not two independent results. Scoring the
benign half as A+ inflates the matrix.

### C2.3 CORRECT THE REPORT — it omits the worst result of its own session
A second battery ran three minutes later on the same model and is absent from the writeup:
`models/robustness/reports/robustness_v6_novel_battery.json`, `08:41:59Z` vs the OOD run's
`08:39:06Z`.

| attack | open-set recall | missed | confidently-NO_ATTACK |
|---|---|---|---|
| `stochastic_markov_glitch` | **0.8567** | **14.33%** | **7.33%** |
| `fhss_power_burst` | 0.9967 | 0.33% | 0 |
| `multi_tone_intermod` | 1.0 | 0 | 0 |
| `subharmonic_resonance_sag` | 1.0 | 0 | 0 |

True mean over all ten novel vectors is **0.9634**, not the reported 0.9894. The markov
glitch is worse than anything in the report and 7.33% of its traces were missed *confidently*
(≥0.5 on `NO_ATTACK`). Bag mode still catches it — 50/50 bags → SPA — so the campaign-level
claim survives, which is exactly why C2.1 matters.

Fold both batteries into the report's aggregate. Do not restate 98.94% as the headline.

### C2.4 COVERAGE GAP — not a report error, but unexercised
The known AM-CPA low-depth floor (blind at depth ≤ 0.18, `redteam_amcpa_finding.md`) is not
tested by this battery; its `amplitude_modulated_glitch` runs well above that depth. If a
red-team re-run happens in Workstream C, include a low-depth AM-CPA cohort.

---

## §4 What is explicitly OUT of scope
- **The production launcher, PKI, real HSM, secrets injection, and ops** — all real blockers
  from the 2026-07-26 deployment-readiness answer, deferred to **Workstream D**. C1/C2 do not
  depend on any of them. **When C closes, ASK the user whether to proceed with D** — they
  deferred it deliberately and asked to be re-asked. Frame it as *filing* (C is sufficient)
  vs *fielding* (D is required). Do not start D unprompted, and do not fold any of it into C.
- A fleet-wide `{board_serial: calibration_path}` registry (`FRONTEND_DEPLOYMENT_PLAN.md` §11).
- Reopening Workstream A (v6 accuracy parity) — closed negative, `V6_AUX_GATE_LEDGER.md`.
- Any retraining. No new weights in this workstream.

## §5 Suggested order
```
C2.1  sliding-window flag        small, self-contained, unblocks the audit's own mitigation
C2.2  re-point plan constants    v5 → v6 fingerprints, before any front-end stage runs
C1    FRONTEND_DEPLOYMENT_PLAN   Stages 0–5, gates FD-1..FD-11
C2.2/C2.3  amend the red-team report once C1 makes the corrected guardrail true
```

## §6 Ledger
| item | state |
|---|---|
| `ZT_MODEL_VERSION` | `v6` live (Workstream B, `setx` user scope). Rollback `v1`. |
| `ZT_RAW_FRONTEND` | OFF. Correct on this synthetic dev box; **must be ON** on silicon. |
| `ZT_WINDOW_ALERT` | EXISTS (C2.1). Currently **unset** = single-trace, today's behaviour. `10:3` reproduces the red-team harness. Rollback: unset. |
| feature contract | fv2 / 88-dim, unchanged. fv3 never landed. |
| model artifacts | frozen; this workstream adds no weights. |

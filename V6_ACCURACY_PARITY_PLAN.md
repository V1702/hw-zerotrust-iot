# V6 Accuracy Parity + Runtime Deployment — Executable Plan

> **HISTORICAL RECORD — banner added 2026-08-01. Do not follow this file's deployment statements.**
> **This plan's own status line below says "READY, NOT STARTED" — that is stale.** Workstream A was executed 2026-07-23 and closed NEGATIVE (`V6_ACCURACY_PARITY_RESULT.md`, `V6_AUX_GATE_LEDGER.md`); Workstream B was executed and v6 is live. The four authorized levers are now on the do-not-re-run list.
> The live stack has served **`zerotrust_ai_v6`** since the Workstream B cutover (2026-07-26, `ZT_MODEL_VERSION=v6`, rollback `=v1`), with `ZT_WINDOW_ALERT=10:3` armed.
> Every "the live pipeline stays on v1" / "vN is gate-only" statement below was **true when written** and is kept unedited on purpose — this file is evidence, not documentation of the current system.
> For current state read `current_state.md`, `README.md` and `FUTURE_WORK.md`.


> **Status: READY, NOT STARTED.** This is the plan of record. Execute Workstream A first, exactly
> as written. Stop at the user sign-off gate — never self-promote. Workstream B is documented in
> full but executes only on a separate user greenlight. LOCAL ONLY, no push (pre-patent).

---

## CONTEXT — why this work exists

`zerotrust_ai_v6` is the current champion (frozen `zerotrust_ai_v5.h5` + a raw88 open-set aux
gate that routes suspicious inputs to a 9th `UNKNOWN` class). It closed v5's AM-CPA low-depth
blind spot and passes the full gauntlet. But the aux gate **soft-fires on exactly 3 of 400
synthetic benign traces**, routing them to `UNKNOWN`. That is the entire accuracy gap:

- v6 clean 8-class acc **0.9969** vs v5 **0.9978** (Δ = 3 traces / 3200).
- v6 NO_ATTACK recall **0.9900** vs v5 **0.9975**.
- Evidence: `models/robustness/reports/deployment_readiness_v6raw88sg.json`, benign confusion
  row (row 0) = `[396, 0, 0, 1, 0, 0, 0, 0, 3]` → 396 correct, **1 → TIMING (pre-existing
  base-v5 CNN error, immovable), 3 → UNKNOWN (the aux-gate false-fires)**.
- All 7 attack-class recalls are byte-identical to v5.

**The job is precise: eliminate those 3 benign→UNKNOWN aux fires** (recover row 0 to
`[399,0,0,1,0,0,0,0,0]` → NO_ATTACK recall 0.9975, clean acc 0.9978) **without losing the
AM-CPA coverage win.**

**Ceiling (do not chase past it):** v6 = frozen-v5 + a gate that only *subtracts* (routes to
UNKNOWN). On the 8 known classes it can only equal or lose vs v5, never beat it. Target is
**parity at 0.9978, not above.** Beating 0.9978 needs a better CNN base = out of scope (that
is the optional ep2 appendix, `EP2_G3_CLOSURE_PROMPT.md`).

**Honesty reframe (must appear in the write-up):** this is a *synthetic* benign specificity
polish. On **real silicon** v6's domain-matched benign FP was 0.94% — *lower* than v5's 1.09%
(`vlsi/reports/v5rs_realsilicon_zerotrust_ai_v6.json`), and in bag-mode (the deployed decision
mode) both v5 and v6 score 1.000. This is not a real-world defect. A well-evidenced negative
result (frontier tradeoff) is a valid deliverable; a fabricated positive is not. Targets a
patent + paper — rigor and honesty are the bar.

---

## GROUND-TRUTH FACTS (verified from source — trust these over any recollection)

### Key files & what they do
| File | Role | CLI |
|---|---|---|
| `models/robustness/v6_build/build_v6_raw88.py` | Builds the v6 candidate: trains the aux head, computes `tau`, grafts via `graft_aux`, saves candidate. | **No argparse** — all constants hardcoded (lines 17–21). Output: `models/trained/_v6_auxgate_raw88_sg.h5`. Asserts v5 md5 unchanged (lines 23, 89). |
| `models/training_v2/trainer.py` → `V2Trainer.graft_aux` | Single source of truth for the graft. Signature (line 388): `graft_aux(sharpness=50.0, unknown_index=8, aux_input="lstm_emb", use_stop_gradient=False, standardize=None)`. v6 uses `aux_input="raw88", use_stop_gradient=True, standardize=(mu,sd)`. | library method |
| `models/robustness/v6_build/run_gauntlet.ps1` | Regenerates the 6 gauntlet reports from a candidate, copies them over the hardcoded `*_v5.json` names, runs `verify_v5_gates.py` + `verify_g10_pjdl_closure.py`, then **restores** the v5 reports + re-runs verify to restore the adopted verdict. | `-Candidate <h5> -Tag <tag>` (both mandatory) |
| `verify_v5_gates.py` (repo root) | 10-gate acceptance. **No `--model`** — reads hardcoded `*_v5.json` reports. Writes `verify_v5_gates_result.json`. Exit 0 iff all pass. | `python verify_v5_gates.py` |
| `verify_g10_pjdl_closure.py` (repo root) | 12-check PJDL/VRIPPLE/SSEM closure. **No `--model`** — reads 3 hardcoded reports. Exit 0 iff all pass. | `python verify_g10_pjdl_closure.py` |
| `models/robustness/eval_amcpa_gate.py` → `run_gate(model_path, tag=...)` | AM-CPA promotion gate. `model_path` is a required positional. `B_GATE=1024`. Writes `models/robustness/reports/amcpa_gate_<tag>.json`. | inline: `python -c "from models.robustness.eval_amcpa_gate import run_gate; run_gate('models/trained/<cand>.h5', tag='<tag>')"` |
| `models/robustness/amcpa_family.py` | EVAL-ONLY AM-CPA generator (held-out depths 0.22/0.14). Disjoint from training (`training_v2.data.fam_amcpa` uses different params/seeds). **Never import into training.** | library |
| `core/ai_defense/sg_layer.py` | `StopGradient(keras.layers.Layer)`, `@keras.saving.register_keras_serializable(package="ztd", name="StopGradient")`. Forward-identity; registered so bare `load_model` deserializes it. | — |
| `vlsi/sca/v5rs_bridge.py` | Real-silicon recheck on the 6 Nexys A7 captures. Has a `--model` flag (default v5). | `python vlsi/sca/v5rs_bridge.py --model <h5> ...` — **run `--help` first to confirm exact args** |

### The operating-point levers (in `build_v6_raw88.py`, lines 17–21)
- `TAU_Q = 0.980` — quantile of the benign+clean-carrier pool used to set the gate threshold
  `tau`. **Raising it raises `tau` → fewer aux fires → higher benign specificity, but lower
  AM-CPA low-depth recall.** Recomputing `tau` needs the trained aux head only — **no retrain.**
- `Fbn` (augmented benign, `SEED+6`) and `Fbn_clean` (un-augmented benign, `SEED+41`) — the
  aux-0 negative pools (lines 45, 48–51). Adding the 3 firing benign families here is
  hard-negative mining — **requires an aux-head retrain.**
- `BAND = (0.05, 0.30)` — AM-CPA positive depth range. `HID = 32` — aux hidden units.
- `SEED = 20260720`; positives `Fpos` (12000 @ BAND), clean-carrier `Fcc` (8000 @ 0.0–0.03).

### Deployed-artifact invariants (HARD — verify every step)
- `models/trained/zerotrust_ai_v5.h5` md5 = `ed267812f9e67ba38bb8923175a4759e` — **never changes.**
- `models/trained/zerotrust_ai_v5.tflite` md5 = `faf9e42389e55fb69abab881d2ef242a` — **never changes.**
- Never overwrite v1–v5 (`.h5` or `.tflite`). v6 is a gate-only champion; live pipeline is on v1.
- LOCAL ONLY — no git remote, no push (pre-patent). Fixed seeds; never re-run for variance.

### AM-CPA gate — ACTUAL bars from `eval_amcpa_gate.py` (NOT the V6 prompt's recollection)
The V6 prompt said "depth-0.10 ≥ 0.90, depth-0.18 = 1.0". **The code says otherwise** — use the
code:
- **AM-1**: `fr[0.18] ≥ 0.90` (blocker)
- **AM-2**: `fr[0.10] ≥ 0.50` (blocker)  ← the real depth-0.10 bar
- **AM-3**: `fr[0.05] ≥ 0.20` (**stretch, non-blocking**, but required for promotion per the prompt)
- **AM-4a**: `fr[0.22] ≥ 0.70` (blocker, held-out) · **AM-4b**: `fr[0.14] ≥ 0.40` (blocker, held-out)
- **AM-5**: `fr[0.0] ≤ 0.02` (blocker — benign control floor, the tightest gate)
- **AM-6@{0.50,0.80,1.20}**: `fr[d] ≥ baseline[d]` (no regression at caught depths)
- Current v6 flag rates: depth0.10 = **0.965**, depth0.18–0.50 = 1.0, benign floor = 0.0098.

**USER-CONFIRMED promotion rule + kill criterion:**
- **PROMOTE iff** `eval_amcpa_gate` all blockers PASS **and** AM-3 stretch PASS (the code gate),
  **and** all A-targets below hold.
- **STOP (kill) iff** depth-0.10 flag rate falls **below 0.90** (self-imposed no-regression floor
  that guards the v6 AM-CPA win — stricter than the code's 0.50 on purpose), OR any formal gate
  fails, OR the max retrain budget is exhausted with no operating point that clears both.

---

## WORKSTREAM A — bring v6 clean accuracy to parity (EXECUTE FIRST)

### Targets (ALL must hold simultaneously on the best candidate)
1. Clean 8-class acc **≥ 0.9978** AND NO_ATTACK recall **≥ 0.9975** (i.e. ≤ 1 benign misroute;
   the 3 UNKNOWN fires eliminated).
2. AM-CPA: all blockers PASS + AM-3 stretch PASS; **depth-0.10 ≥ 0.90** (no-regress floor);
   depth-0.18 = 1.0; AM-5 benign floor ≤ 0.02.
3. `verify_v5_gates.py` 10/10; `verify_g10_pjdl_closure.py` 12/12.
4. Real-silicon (`v5rs_bridge.py --model <cand>`) no regression vs v6 (domain-matched benign
   FP ≤ 1.09%, DPA campaign detected, switching-stress FP 0).
5. v5 `.h5` md5 `ed267812…` and `.tflite` md5 `faf9e423…` unchanged.

### Step A0 — Baseline snapshot & guard (do once, before anything)
```
# from repo root; PowerShell
(Get-FileHash models/trained/zerotrust_ai_v5.h5     -Algorithm MD5).Hash   # expect ED267812...
(Get-FileHash models/trained/zerotrust_ai_v5.tflite -Algorithm MD5).Hash   # expect FAF9E423...
git status                                                                 # note baseline
```
Record both md5s. **If either differs from the expected value, STOP** — restore from a backup
dir (`models/trained/v5_iter16b_backup/`) before doing anything else.

### Step A1 — Reproduce the current v6 candidate (sanity anchor)
```
$env:PYTHONPATH="."
python models/robustness/v6_build/build_v6_raw88.py     # writes models/trained/_v6_auxgate_raw88_sg.h5
```
Then md5-guard v5 again (Step A0 checks). Confirm the printed FP-at-tau matches prior runs. This
candidate = the parity baseline.

### Step A2 — LEVER 1: TAU_Q sweep (cheap — no retrain; try this first)
Raising `TAU_Q` raises the threshold so borderline benign traces stop firing. Because `tau` is
computed *after* aux-head training from the (seed-fixed, deterministic) trained logits, a TAU_Q
sweep does **not** consume the retrain budget.

**Recommended minimal, reproducible change** — add optional argparse to `build_v6_raw88.py`
(backward-compatible; defaults preserve current behavior), then save/reuse the trained aux head
so tau sweeps skip retraining:
- Add flags `--tau-q <float>` (default 0.980), `--out <path>` (default `_v6_auxgate_raw88_sg.h5`),
  and optionally `--aux-ckpt <path>` to save/load the trained aux head + `(mu,sd)` + pools.
- If `--aux-ckpt` exists, load it and skip the 60-epoch aux train; recompute `tau` at `--tau-q`;
  re-graft; save to `--out`. Makes the sweep near-instant and keeps ONE trained aux head.

Sweep `TAU_Q ∈ {0.985, 0.990}` (and 0.995 only if 0.990 still fires). For each value produce a
tagged candidate, then measure on the two decisive metrics **before** a full gauntlet:
```
# per tau value <q> with tag v6tau<q>:
python models/robustness/v6_build/build_v6_raw88.py --tau-q <q> --out models/trained/_v6_tau<q>.h5 --aux-ckpt models/trained/_v6_auxhead.npz
python models/robustness/deployment_readiness.py --model models/trained/_v6_tau<q>.h5 --out models/robustness/reports/deployment_readiness_v6tau<q>.json
python -c "from models.robustness.eval_amcpa_gate import run_gate; run_gate('models/trained/_v6_tau<q>.h5', tag='v6tau<q>')"
```
Read the benign row (want row 0 = `[399,0,0,1,0,0,0,0,0]`) and `amcpa_gate_v6tau<q>.json`
(want depth-0.10 ≥ 0.90). Tabulate benign-FP vs depth-0.10 recall across tau. **If a tau value
gives 0 benign UNKNOWN fires AND depth-0.10 ≥ 0.90 AND AM-5 ≤ 0.02 → that is the candidate; go
to Step A4.**

### Step A3 — LEVER 2: Benign hard-negative mining (only if A2 alone is insufficient; retrains)
1. **Diagnose the 3 fires:** one-off probe (do NOT edit eval-side generators) — regenerate the
   benign eval pool with the same seed `deployment_readiness` uses, run the aux logit head, find
   the 3 traces with logit > tau, record their generating family (VRIPPLE? ben_supply? lowpass?
   the specific `BENIGN_FAMILIES_V5` member). Save the diagnosis to a report.
2. **Add them as negatives:** raise the representation of the offending family in `Fbn`/
   `Fbn_clean` (raise count/weight, or add a targeted `hard_neg` pool of that family) inside
   `build_v6_raw88.py`. This is training-side augmentation of the *negative* pool — allowed; it
   is NOT touching an eval-side generator or a metric.
3. **Retrain + re-graft** (counts against the budget). Produce candidate `_v6_hn<n>.h5`.
4. Measure benign row + AM-CPA flag rates exactly as in A2.
5. Optionally combine with the best TAU_Q from A2 (joint minimization).

**Budget: maximum 4 aux-head retrains total across A3 (tau sweeps in A2 do not count).**

### Step A4 — Full gauntlet + AM-CPA gate + real-silicon on the single best candidate
```
$env:PYTHONPATH="."
# 1) Full 6-report gauntlet + both verify scripts (script handles report swap + restore):
pwsh models/robustness/v6_build/run_gauntlet.ps1 -Candidate models/trained/<best>.h5 -Tag v6acc
#    -> expect: VERIFY_V5_GATES EXIT: 0  and  VERIFY_G10_EXIT: 0
# 2) AM-CPA promotion gate (foreground):
python -c "from models.robustness.eval_amcpa_gate import run_gate; run_gate('models/trained/<best>.h5', tag='v6acc')"
#    -> amcpa_gate_v6acc.json: all_blockers_pass=true, am3_stretch_pass=true, depth0.10>=0.90
# 3) Real-silicon recheck (confirm args with --help first):
python vlsi/sca/v5rs_bridge.py --help
python vlsi/sca/v5rs_bridge.py --model models/trained/<best>.h5   # + capture args from --help
#    -> domain-matched benign FP <= 1.09%, DPA campaign detected, switching-stress FP 0
# 4) Re-guard v5:
(Get-FileHash models/trained/zerotrust_ai_v5.h5 -Algorithm MD5).Hash      # still ED267812...
(Get-FileHash models/trained/zerotrust_ai_v5.tflite -Algorithm MD5).Hash  # still FAF9E423...
git status
```

### Step A5 — Decision (STOP HERE for user sign-off — never self-promote)
- **SUCCESS** (all A-targets hold): write the v6-accuracy report; present the full evidence table
  (before/after benign row, all gate exits, AM-CPA flag rates, real-silicon numbers, v5 md5s) and
  **request explicit user sign-off** to promote. Do not proceed to A6 without it.
- **KILL** (no operating point removes the 3 fires without depth-0.10 < 0.90 or a gate failure,
  within 4 retrains): STOP. Produce the **benign-FP-vs-AM-CPA-coverage frontier** as a quantified
  tradeoff table (tau/pool → benign fires, depth-0.10, depth-0.05, AM-5), state it plainly as a
  valid negative result, and present it for the user's operating-point decision. Do not tune
  further.

### Step A6 — Promotion (ONLY after explicit sign-off)
- Copy best candidate → `models/trained/zerotrust_ai_v6.h5` (bump artifact). Export `.tflite`
  (see Workstream B Step 1; needed anyway).
- Re-run `verify_v5_gates.py` + `verify_g10_pjdl_closure.py` + AM-CPA gate against the promoted
  artifact for the record.
- Re-verify v5 md5s unchanged. Tag (e.g. `v6-accuracy-parity`). Commit LOCAL ONLY.
- Update `current_state.md`, `vlsi/ENG_NOTES.md`, and the `v6_g3_stopgradient_nextstep` memory.

---

## WORKSTREAM B — wire v6 into the live runtime (DEFERRED; execute only on greenlight)

Bounded integration, NOT research. The runtime already accepts 9-class open-set 88-dim models —
`core/ai_defense/inference_engine.py` reads the feature dim from the loaded tensor (lines
114/119) and auto-names a 9th `UNKNOWN` head (`_build_prediction`, lines 168–171);
`attack_classifier.py` maps `UNKNOWN(8) → MEDIUM → ALERT_OPERATOR` (lines 46, 70, 139);
`response_engine.py` handles UNKNOWN non-destructively (lines 153–160). So no downstream redesign.

**The one real gap:** the **live feature extractor is hardcoded 80-dim.**
`core/sidechannel/feature_extractor.py` has `POWER_DIM = 80` (line 21) and **no `feature_version`
knob** — it cannot emit v6's 88-dim contract. The 88-dim synthesis
(`batch_power_features(feature_version>=2)`, `generate_dataset.py:206/243`) lives only in the
training/eval stack. This must be wired before v6 can serve traffic.

Checklist (each behind a reversible flag/env; keep v1 as a one-line rollback):
1. **Export + verify `zerotrust_ai_v6.tflite`** (does not exist yet). Confirm the `StopGradient`
   custom layer converts (tf.stop_gradient is forward-identity → folds away) and that
   `tflite argmax == h5 argmax` on a fixed eval set (byte-equivalence check).
2. **Upgrade the live `FeatureExtractor` to emit feature_version=2 (88-dim)** — add the extra 8
   spectral descriptors from `batch_power_features`'s v2 branch, behind a version flag. Prove the
   live 88-dim vector byte-matches the offline `batch_power_features(feature_version=2)` output.
3. **Re-point config behind a flag/env** (reversible): `gateway/startup.py` candidate list
   (lines 88–89), `inference_engine.py` default (line 64), `attack_classifier.DEFAULT_MODEL`
   (line 17) → v6. Keep v1 as one-line rollback. **Do NOT delete v1** — `verify_phase12_FINAL.py`
   line 68 hardcodes `zerotrust_ai_v1.h5` existence.
4. **Re-validate the FULL live stack on v6** (Docker up): `verify_phase12_FINAL` (was 11/11 on
   v1), the 25 e2e+penetration tests, and the detect→action chains (SPA→key-rotate <200ms;
   COMBINED→isolate→HSM-wipe→alert <100ms). **Add the missing UNKNOWN→ALERT_OPERATOR e2e test**
   — none exists in the 25-test set (the 9th head is new to the live path).
5. **Wire the real-silicon raw front-end** (`vlsi/sca/raw_frontend.py` `AffineFrontEnd`) as a
   pre-feature stage so the raw-scale regime is handled in the field.
6. **Latency/SLO recheck** under the live harness (v6 offline p99 ~1.3 ms vs 10 ms SLO; confirm
   end-to-end).

Deliverable: a reversible, flag-gated cutover with the full live-stack suite green on v6,
presented for explicit user sign-off before it serves real traffic.

---

## COMMON FIXES / GOTCHAS (read before executing — these caused real failures before)

1. **`--stage calib`/`--stage adv` CLOBBER the deployed v5 artifacts.** `build_v6_raw88.py` does
   NOT use them (it grafts to a candidate path and asserts v5 md5 unchanged), and
   `run_gauntlet.ps1` only swaps *report JSONs* (with restore). But if you ever fall back to
   `python models/train_model_v5.py --stage calib|adv`, it OVERWRITES
   `models/trained/zerotrust_ai_v5.{h5,tflite}` + `training_report_v5.json` +
   `confusion_matrix_v5.png` + two robustness PNGs, and `--stage adv` exports the LAST epoch.
   Wrap any such step in backup + `trap restore EXIT`, and the trap MUST also
   `git checkout -- models/trained/zerotrust_ai_v5.tflite` (a `cp` of the h5 backup does NOT
   cover the tflite). **For THIS plan you should not need those stages at all.**
2. **NEVER pair a trailing `&` with the Bash tool's `run_in_background`.** It orphans the job,
   which gets killed mid-run while the wrapper still reports "exit 0" and the EXIT trap never
   fires — silently leaving artifacts clobbered. Use `run_in_background` alone.
3. **Treat "exit 0" as insufficient.** After ANY build/screen/gauntlet step, re-run the md5 guard
   on both v5 files AND `git status`. Verify, don't assume.
4. **The AM-CPA gate hangs if backgrounded from a cold TF import.** Run it in the FOREGROUND
   inline (`python -c "...run_gate(...)"`). Do not background it, do not add `&`.
5. **`verify_v5_gates.py` / `verify_g10_pjdl_closure.py` take NO `--model`.** They read hardcoded
   `*_v5.json` report names. The only correct way to run them against a candidate is via
   `run_gauntlet.ps1`, which regenerates the reports, swaps them into the v5 names, runs verify,
   then restores. Don't hand-edit report files.
6. **AM-CPA bars: use the code, not the prompt's recollection.** Blockers are AM-2 depth-0.10
   ≥ 0.50 and AM-1 depth-0.18 ≥ 0.90 (per `eval_amcpa_gate.py`). This plan additionally holds
   depth-0.10 ≥ 0.90 as a *no-regression* floor by user decision — that is the kill line.
7. **NO benchmark gaming, ever.** Do not touch an eval-side generator (`amcpa_family.py` and the
   other `*_eval`/`*_specificity` generators), do not redefine a metric, do not loosen a bar.
   Hard-negative mining adds to the *training-side* negative pool only (`Fbn`/`Fbn_clean` in
   `build_v6_raw88.py`) — allowed; the eval AM-CPA family stays disjoint (different params/seeds).
8. **`amcpa_family.py` must never be imported by the training path** (`train_model_v5.py` asserts
   this). Keep the eval/train split intact.
9. **PGD/G3 is temperature-sensitive; acc8 and p-e are not.** Any G3 number must come from the
   real gate path (`evaluate_robustness.py` after the graft), not an offline probe. For THIS plan
   G3 is measured by `run_gauntlet.ps1` → `verify_v5_gates` (the real path).
10. **Determinism:** fixed seeds (build `SEED=20260720`; eval seeds baked into each script).
    Never re-run "for variance." p-e is seed-fragile (0.897 ± 0.025) — Δ below ~0.025 is noise.
11. **StopGradient serialization:** it is a *registered* custom layer (`core/ai_defense/sg_layer.py`),
    imported by `inference_engine.py` + `art_wrapper.py` so bare `load_model()` works. Never
    replace it with a Python-`Lambda` — Keras 3 `safe_mode` rejects that (was the first gauntlet
    blocker historically).
12. **If genuinely stuck on a critical error, dispatch ONE Opus 4.8 (high) subagent** with a
    sharp, self-contained problem statement, get the fix, apply it — do not thrash or re-plan.

---

## VERIFICATION (end-to-end acceptance for Workstream A)
A candidate is promotable ONLY when ALL of these are true, evidenced by the named artifacts:
- `deployment_readiness_<tag>.json`: benign row 0 = `[399,0,0,1,0,0,0,0,0]` (0 UNKNOWN fires);
  `single_trace_accuracy ≥ 0.9978`; NO_ATTACK recall ≥ 0.9975.
- `run_gauntlet.ps1 -Candidate <best> -Tag <tag>` → `VERIFY_V5_GATES EXIT: 0` and
  `VERIFY_G10_EXIT: 0` (10/10 + 12/12).
- `amcpa_gate_<tag>.json`: `all_blockers_pass=true`, `am3_stretch_pass=true`, depth-0.10 ≥ 0.90,
  depth-0.18 = 1.0, AM-5 ≤ 0.02.
- Real-silicon recheck: domain-matched benign FP ≤ 1.09%, DPA campaign detected, switching-stress
  FP 0.
- v5 `.h5` md5 = `ed267812…`, `.tflite` md5 = `faf9e423…`, `git status` shows no v1–v5 artifact
  changes.
- Then: **present evidence + STOP at the user sign-off gate.** Never self-promote.

---

The optional ep2 stronger-base work is separate and lower priority — see
`EP2_G3_CLOSURE_PROMPT.md`; do NOT touch it as part of this plan.

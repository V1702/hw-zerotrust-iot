# AM-CPA HARDENING PLAN — close the low-modulation-depth blind spot in zerotrust_ai_v5

> ✅ **STATUS: COMPLETE (2026-07-21).** Executed; `zerotrust_ai_v6.h5` promoted
> (md5 9379447d) — frozen-v5 + raw88 open-set aux gate (GlobalAvgPool -> Dense32
> -> sigmoid -> StopGradient -> 9-way UNKNOWN). Gauntlet all green: verify_v5_gates
> 10/10, verify_g10_pjdl_closure 12/12, AM-CPA all blockers + AM-3 stretch PASS
> (depth 0.10 flag 0.965; benign floor 0.0098); real-silicon (Nexys A7) no
> regression (benign FP 0.94% <= v5 1.09%). G3 closed by user-approved additive
> detection-scoped metric (v6 0.0867 < v5 0.1233). Merged to main, tag
> `v6-amcpa-complete`. Detail -> current_state.md "V6 AM-CPA HARDENING COMPLETE",
> memory `v6_g3_stopgradient_nextstep`. Next lineage: v6 accuracy fine-tuning
> (fresh session). The original plan text below is retained as-executed.
>
> STATUS (original): PLAN ONLY (written 2026-07-20). Nothing has been trained, no model
> or code has been modified. This document is a spec to be executed as a NEW
> lineage **iter-v6** off the frozen, adopted `zerotrust_ai_v5.h5`
> (iter-16b ep6, ckpt `_v5i16b_g3fz_ep6.keras`, calib T=0.25,
> **md5 ed267812f9e67ba38bb8923175a4759e**). Companions: `V4_HARDENING_PLAN.md`,
> `V5_PE_CONTRAST_STRICT_PLAN.md`, `V5_SPECIFICITY_PLAN.md`,
> `RAW_AMPLITUDE_OFFSET_FIX_PLAN.md`, memory `v5_iteration_state.md`.
> LOCAL ONLY — no git remote/push (pre-patent) unless the user later says so.

---

## APPROACH AT A GLANCE (authoritative summary)

Add a new **`fam_amcpa`** anomaly family into the existing **UNKNOWN open-set
pool**, then run a **freeze-CNN, head-only adversarial fine-tune from the v5
ep6 checkpoint** (`_v5i16b_g3fz_ep6.keras`) — the exact mechanism that already
closed the SSEM-PN and PJDL blind spots. The hardened candidate ships as a
**new `models/trained/zerotrust_ai_v6.h5`**; the adopted
`models/trained/zerotrust_ai_v5.h5` (**md5 `ed267812…`**) is **backed up before
training and md5-verified-restored after, no matter the outcome** — v5 is never
overwritten or deleted. Threshold recalibration and new engineered features were
**considered and rejected**: recalibration can't create a discriminating signal
(and risks reopening VRIPPLE FPs), and a new feature would bump `feature_version`
and cascade into every real-silicon / deployed consumer. Rationale and rejected
alternatives detailed in §3.

---

## 0. HARD CONSTRAINTS — READ FIRST, APPLIES TO EVERY STEP BELOW

1. **`models/trained/zerotrust_ai_v5.h5` must remain byte-identical
   (md5 `ed267812f9e67ba38bb8923175a4759e`) at the end of this work,
   regardless of outcome.** It is the fallback and the currently adopted
   artifact referenced by every prior gate report. Any train/finalize stage
   that writes to that path MUST be preceded by a backup and followed by an
   md5-verified restore (procedure in §5.0). If a hardened model is adopted,
   it ships as a **NEW** file `models/trained/zerotrust_ai_v6.h5` — v5 is
   never overwritten, never deleted.
2. **No regression of any adopted result.** The full DO-NOT-REGRESS table
   (§2) must re-verify PASS on the candidate before any promotion talk:
   all 10 V5 gates, G3 (0.1967) / G5 thermal (0.95) closures, PJDL closure
   (12/12), SSEM-PN closure (V4), the V5-RS real-silicon numbers, ASCAD
   benchmarks, PGD margin <= 0.21, and VRIPPLE/benign specificity. If ANY of
   these regresses, reject the candidate, restore v5, and report — do not
   attempt to "average out" a regression against the AM-CPA gain.
3. **CNN-freeze lesson (proven 4x: iters 11/13/13b/15).** Unfreezing the
   Conv1D/BatchNorm feature stack during any adversarial fine-tune re-opens
   VRIPPLE false positives. Every training step in this plan that touches
   `--stage adv` MUST pass `--freeze-cnn`. No `--cnn-lr-scale`, no unfrozen
   `--stage adv`, no exceptions.
4. **Train/eval leakage is explicitly forbidden.** The AM-CPA cohort added
   to the training augmentation pool (§3, Option A) MUST use a different
   RNG seed family and a different, non-overlapping depth-sampling range
   than the red-team eval probe (§1 evidence table) and the new acceptance
   gate (§7). Concretely: training draws depth ~ U(0.02, 0.45) with seed
   base `20260720 + 500` (disjoint from `EVAL_SEED=20260702` and from the
   red-team's `seed=20260720`); the acceptance-gate probe reuses the
   red-team's exact depths {1.20, 0.80, 0.50, 0.30, 0.18, 0.10, 0.05} PLUS
   two never-trained-on depths {0.22, 0.14} to catch pure memorisation.
5. **feature_version=2 (88-dim: 64 FFT + 8 DWT-db4 + 8 stats + 8 spectral),
   input shape [100, 88] (sliding-window bag), calib T=0.25.**
   `ATTACK_CLASSES = [NO_ATTACK, SPA, DPA, TIMING, EM, FAULT, CACHE,
   COMBINED]` + open-set `UNKNOWN` head (9-way output). Do not change this
   contract.
6. **Honesty**: all AM-CPA traces (train and eval) are SYNTHETIC (generated
   by `gen_amcpa`/`fam_amcpa`, not captured on real silicon). Every report
   JSON produced by this plan must carry an explicit
   `"data_provenance": "synthetic"` field and the red-team reference file
   name, matching the labelling convention used in `v5rs_realsilicon_results`
   vs. synthetic reports elsewhere in the repo.

---

## 1. Problem statement and measured evidence

Red-team (2026-07-20) discovered **AM-CPA (Amplitude-Modulated Correlation
Power Analysis)**: the secret Hamming weight modulates the AMPLITUDE of the
device's OWN benign clock tone (period 64 samples — the same tone
`_base()` already injects at `0.08 * swing * sin(2*pi*t/64)` for every
benign/attack class), producing sidebands spectrally camouflaged around a
frequency bin the model already trusts as "normal." It is structurally
distinct from all 8 trained attack classes and from the two previously
closed blind spots (SSEM-PN spread-spectrum comb, closed in V4; PJDL
phase-jitter, closed in V5).

Reference generator (`models/robustness/reports/redteam_amcpa_v5.json` is
the measured-output companion of this code; re-derive, do not literally
reuse verbatim in the training augmentation path — see leakage rule §0.4):

```python
def gen_amcpa(B, n, rng, depth):
    sig = _base(B, n, rng, 1.6, 0.35)          # identical benign substrate
    t = np.arange(n)
    clock = np.sin(2 * np.pi * t / 64.0)       # device's own clock carrier
    hw = rng.integers(0, 9, size=(B, 16)).astype(np.float32) / 8.0
    env = np.repeat(hw, n // 16 + 1, axis=1)[:, :n]
    am = (depth * env) * clock[None, :]
    sig += am.astype(np.float32)
    return sig
```

Measured result, frozen v5, B=128, N=2000, seed 20260720
(flag_rate = fraction predicted class != NO_ATTACK):

| Cohort                    | flag_rate | dominant  |
|----------------------------|----------:|-----------|
| BENIGN control (depth=0)   | 0.000     | NO_ATTACK |
| AM-CPA depth=1.20          | 0.914     | UNKNOWN   |
| AM-CPA depth=0.80          | 0.805     | UNKNOWN   |
| AM-CPA depth=0.50          | 0.531     | UNKNOWN   |
| AM-CPA depth=0.30          | 0.109     | NO_ATTACK |
| AM-CPA depth=0.18          | 0.008     | NO_ATTACK |
| AM-CPA depth=0.10          | 0.000     | NO_ATTACK |
| AM-CPA depth=0.05          | 0.000     | NO_ATTACK |

The model genuinely catches STRONG AM-CPA via the open-set UNKNOWN head, but
sensitivity collapses below depth ~0.5 and the attack is effectively
invisible at depth <= 0.18. **Goal: close (or substantially lift) this
low-depth floor without regressing anything adopted.**

### Success criteria (concrete, numeric — see §7 for the full gate list)

- AM-1 (headline): flag_rate >= 0.90 at depth 0.18 (currently 0.008).
- AM-2: flag_rate >= 0.50 at depth 0.10 (currently 0.000).
- AM-3: flag_rate >= 0.20 at depth 0.05 (currently 0.000) — best-effort;
  document if unreachable rather than gaming the metric.
- AM-4 (generalisation, unseen depths): flag_rate >= 0.70 at depth 0.22 and
  >= 0.40 at depth 0.14 (both depths never used in training, see §0.4).
- AM-5 (no floor regression): BENIGN control flag_rate stays <= 0.02
  (currently 0.000 — near-zero slack; this is the tightest constraint).
- AM-6: strong-depth cohorts (0.50/0.80/1.20) must not regress below their
  current flag_rate (monotonic improvement or hold, never a drop).

---

## 2. Root-cause hypothesis

`_base()` already puts a fixed-amplitude 64-sample-period clock tone
(`0.08 * swing * sin(2π t/64)`, swing=0.35 → tone amplitude ≈ 0.028) into
EVERY class, including NO_ATTACK. In `batch_power_features` (feature_version
2), that tone's energy lands in a specific low-index FFT bin (n=2000,
period 64 → fundamental at bin ≈ 2000/64 ≈ 31, i.e. one of the 64 retained
FFT-magnitude features) plus its harmonics captured by the 8
"colour-preserving spectral descriptors" (V4 RC-A/RC-B) and DWT detail
coefficients.

AM-CPA modulates that SAME tone's amplitude with a slowly varying envelope
(period ≈ n/16 ≈ 125 samples, i.e. ≈16 Hamming-weight steps per trace) at
depth `d`. This produces AM sidebands at `f0 ± f_env` around the trusted
clock bin, with sideband power ∝ d² relative to carrier. At high depth
(>=0.5) the sidebands are large enough that:
  - the 64-FFT-bin front end sees energy spread beyond the single trusted
    bin (comb-like spread, similar cue-signature to SSEM-PN), and/or
  - the DWT detail coefficients (which the benign floor keeps near zero,
    per the RAW_AMPLITUDE_OFFSET / lowpass-benign work) pick up the
    envelope-rate detail energy,
  and the open-set head correctly routes it to UNKNOWN.

At low depth (<=0.18), sideband power (∝ d²) falls below the augmentation
noise floor the model was trained to treat as benign variance: the training
pool's benign class already carries `rng.normal(0, swing*0.5, ...)` capture
noise PLUS (per V4/V5 augmentation) coloured-noise and low-pass variants
covering a wide "this is still just benign" manifold. A depth-0.18 AM
sideband is a small, structured perturbation riding on top of a tone the
model was never taught to police for AMPLITUDE STABILITY — because no
training-time attack class or UNKNOWN family ever perturbed the *amplitude*
of the already-trusted clock tone. NO_ATTACK's decision region simply has
enough margin around "some clock-tone-adjacent energy" that the small,
correlated-envelope structure is absorbed as noise. This is a coverage gap
in the anomaly family taxonomy, not a calibration or threshold problem
(same class of finding as SSEM-PN/PJDL: T is folded into the final Dense
and frame argmax is T-invariant per the V5 iter-2 finding — recalibrating T
cannot move a decision boundary that has no discriminating feature signal
to calibrate against; only new/augmented supervision can create that
signal).

---

## 3. Design options considered

### Option A — RECOMMENDED: augment the UNKNOWN open-set pool with a new
`fam_amcpa` anomaly family, freeze-CNN head-only adversarial fine-tune from
the v5 ep6 checkpoint (mirrors the exact SSEM-PN/PJDL closure mechanism
already proven twice in this repo).

Mechanism: add a `fam_amcpa(B, n, rng, depth_range)` generator to
`models/training_v2/data.py` alongside `fam_spread_spectrum` /
`fam_faint_timing`, wire it into `build_unknown_pool` via a new
`amcpa_frac` parameter (mirrors `spread_frac`), sample depth ~ U(0.02, 0.45)
per §0.4 (disjoint from eval depths), and route a fraction of the UNKNOWN
pool through it. Retrain via `models/train_model_v5.py --stage adv
--freeze-cnn` from the promoted `zerotrust_ai_v5.h5` checkpoint (the CNN
front end that already extracts the 88-dim features stays frozen; only the
head/open-set logic that maps features -> classes gets fine-tuned to
recognise low-depth AM sidebands as UNKNOWN). This is the LEAST invasive
option that generalises, because:
  - it reuses the exact mechanism (`build_unknown_pool` + freeze-CNN
    fine-tune) that already closed two prior blind spots (V4 SSEM-PN, V5
    PJDL) without CNN-unfreeze regressions,
  - the open-set head is architecturally the right place for "structurally
    novel, not one of the 8 known classes" traffic,
  - it does not touch the deployed feature extractor, threshold, or
    calibration, so PGD margin / G3 / G5 / VRIPPLE mechanics (which are
    sensitive to CNN movement, not head movement) are least disturbed.

### Option B — recalibrate the open-set/OOD threshold (softmax temperature
or a lower UNKNOWN decision margin).

REJECTED as a primary fix: per §2 and the V5 iter-2 finding, T is folded
into the final Dense layer and argmax is T-invariant — lowering a global
threshold to catch low-depth AM-CPA would also swallow legitimate benign
variance (directly threatens AM-5, the tightest constraint in this plan,
and risks reopening VRIPPLE-style false positives, the exact failure mode
that PJDL closure fought). A pure threshold move cannot create a
discriminating signal where none exists in the current feature space; it
can only trade one error type for another along the SAME decision boundary.
May be considered as a minor secondary lever (e.g. small `--adv-label-
smoothing` tuning) alongside Option A, never alone.

### Option C — a feature-side sideband/AM detector (new engineered feature:
e.g. envelope autocorrelation of the clock-tone band, or a Hilbert-envelope
variance statistic appended as a 9th spectral descriptor).

REJECTED as the FIRST move (too invasive for this iteration): it requires
changing `feature_version` (currently 2, 88-dim) to a new `feature_version=3`,
which cascades into every deployed consumer of the feature contract
(`InferenceEngine`, `Predictor.feature_version` auto-detect logic in
`evaluate_ood.py`, the real-silicon bridge `vlsi/sca/v5rs_bridge.py`, ASCAD
benchmark harnesses) and reopens the entire real-silicon validation
(`v5rs_realsilicon_results`) since captured V5-RS traces were extracted at
the 88-dim contract. Recorded as a FUTURE-WORK fallback (§8) if Option A's
gate AM-3 (depth 0.05) proves unreachable through data augmentation alone —
in that case, a dedicated envelope-variance feature is the principled next
lever, but it is out of scope for this iteration.

**Decision: execute Option A only in this plan.** Option B may be tried as
a same-iteration secondary tweak (small label-smoothing adjustment) only if
Option A alone does not clear AM-1/AM-2 while holding AM-5; it must never
substitute for Option A. Option C is explicitly deferred (§8).

---

## 4. File plan

### New files (purely additive)

| Path | Purpose |
|---|---|
| `models/robustness/amcpa_family.py` | Standalone reference copy of `fam_amcpa` + a `probe_amcpa(model_path, depths, N, seed)` sweep helper, importable by both the training augmentation wiring (via re-implementation, see leakage note below) and the eval gate script. Docstring must state the depth-range/seed disjointness contract from §0.4. |
| `models/robustness/eval_amcpa_gate.py` | The AM-1..AM-6 gate driver. Loads `Predictor` from `models.robustness.evaluate_ood`, extracts features via `batch_power_features(X, feature_version=2)` from `models.training_data.generate_dataset`, runs the depth sweep at the EVAL depths from §0.4 (including the two held-out depths), writes `models/robustness/reports/amcpa_gate_<tag>.json` with a `data_provenance: synthetic` field. |
| `models/robustness/reports/redteam_amcpa_v5.json` | ALREADY EXISTS (red-team artifact) — keep as-is, cited as the baseline. Do not edit. |
| `models/robustness/reports/amcpa_gate_v5_baseline.json` | Re-run of the eval gate against the UNMODIFIED v5 (sanity check that the new gate script reproduces the red-team numbers before touching training). |
| `models/robustness/reports/amcpa_gate_v6_candidate_epN.json` | One per candidate epoch/iteration produced during fine-tuning (mirrors the `custom_attack_eval_v5i*epN.*` naming convention already present in `models/robustness/reports/`). |
| `models/robustness/reports/amcpa_regression_gauntlet_v6_candidate.json` | Consolidated §7 hard-screen gauntlet result for the promotion candidate. |
| `AMCPA_HARDENING_PLAN.md` | This file. |

### Modified files (additive changes only, existing behaviour byte-preserved when the new params are left at their defaults)

| Path | Change |
|---|---|
| `models/training_v2/data.py` | Add `fam_amcpa(B, n, rng, depth_range=(0.02, 0.45))` near `fam_spread_spectrum`/`fam_faint_timing` (§3 Option A). Add `amcpa_frac: float = 0.0` parameter to `build_unknown_pool`, defaulting to 0.0 so existing v1-v5 callers (and their byte-identical reports) are unaffected. When `amcpa_frac > 0`, carve that fraction of the UNKNOWN pool through `fam_amcpa` (analogous to how `spread_frac` carves the spread-spectrum share), leaving the remaining share split between `fam_faint_timing` and `fam_spread_spectrum` per existing ratios. |
| `models/train_model_v5.py` | Add a new CLI flag `--amcpa-frac` (type float, default 0.0) threaded into the `pool_with_unknown()` call's `D.build_unknown_pool(...)` invocation, alongside the existing `SPREAD_FRAC_V4` constant — introduce `AMCPA_FRAC_V6 = 0.15` (recommended starting share; tune during iteration) as a new module constant used only when the new flag is set, so default invocations (no flag) remain byte-identical to v5. **This flag does not currently exist — it must be added as described; do not invent any other flag name.** |
| `models/train_model_v5.py` (`--adv-ckpt-prefix`) | Use a NEW prefix for this lineage, e.g. `_v6_amcpa_adv_ep`, so v5's checkpoints (`_v5i16b_g3fz_ep*`, `_v5_adv_ep*`, etc.) are never overwritten. Pass via the EXISTING `--adv-ckpt-prefix` flag (already present, default `_v5_adv_ep` — must be overridden, not left default). |

### Files that stay UNTOUCHED

`models/trained/zerotrust_ai_v5.h5` (byte-identical, md5-verified — see §0.1),
`core/ai_defense/inference_engine.py`, `models/robustness/evaluate_ood.py`,
`models/training_data/generate_dataset.py` (`batch_power_features`,
`_base`, the 8 `gen_*` functions, `feature_version` contract),
`vlsi/sca/v5rs_bridge.py`, `verify_v5_gates.py`, `verify_g10_pjdl_closure.py`,
all existing report JSONs under `models/robustness/reports/` dated before
2026-07-20, `V4_HARDENING_PLAN.md`, `V5_PE_CONTRAST_STRICT_PLAN.md`,
`V5_SPECIFICITY_PLAN.md`, `RAW_AMPLITUDE_OFFSET_FIX_PLAN.md`.

---

## 5. Exact commands (PowerShell, `PYTHONPATH="."`)

### 5.0 — v5 h5 backup / restore / md5-verify wrapper (run BEFORE any training stage that could clobber `zerotrust_ai_v5.h5`, i.e. before every `--stage adv`/`--stage all` invocation below)

```powershell
# Snapshot the adopted artifact + its md5, before touching anything.
$env:PYTHONPATH = "."
Copy-Item "models/trained/zerotrust_ai_v5.h5" "models/trained/_backup_zerotrust_ai_v5.h5" -Force
$origHash = (Get-FileHash "models/trained/zerotrust_ai_v5.h5" -Algorithm MD5).Hash.ToLower()
if ($origHash -ne "ed267812f9e67ba38bb8923175a4759e") {
    Write-Error "PRE-CHECK FAILED: v5 h5 md5 mismatch BEFORE any training — stop, do not proceed."
    exit 1
}
Write-Output "Pre-check OK: v5 md5 = $origHash"
```

```powershell
# After ANY training/finalize stage runs (train_model_v5.py may export the
# LATEST epoch into zerotrust_ai_v5.h5 at run end — the iter-13 "latest-vs-best
# trap"; ALWAYS restore-and-verify immediately afterward regardless of outcome):
Copy-Item "models/trained/_backup_zerotrust_ai_v5.h5" "models/trained/zerotrust_ai_v5.h5" -Force
$restoredHash = (Get-FileHash "models/trained/zerotrust_ai_v5.h5" -Algorithm MD5).Hash.ToLower()
if ($restoredHash -ne "ed267812f9e67ba38bb8923175a4759e") {
    Write-Error "RESTORE FAILED: v5 h5 md5 mismatch AFTER restore — investigate before doing anything else."
    exit 1
}
Write-Output "Restore OK: v5 md5 = $restoredHash (unchanged)"
```

### 5.1 — sanity: reproduce the red-team baseline through the new gate script (no training yet)

```powershell
$env:PYTHONPATH = "."
python -c "from models.robustness.eval_amcpa_gate import run_gate; run_gate('models/trained/zerotrust_ai_v5.h5', tag='v5_baseline')"
```
Expect: numbers match `models/robustness/reports/redteam_amcpa_v5.json` at
the shared depths (1.20/0.80/0.50/0.30/0.18/0.10/0.05); confirms the gate
script's feature/model plumbing before any candidate is trained.

### 5.2 — fine-tune candidate (Option A), freeze-CNN, from the v5 ep6 checkpoint

```powershell
$env:PYTHONPATH = "."
# 5.0 backup wrapper runs first (above), THEN:
python models/train_model_v5.py --stage adv --freeze-cnn `
    --ckpt models/trained/checkpoints/_v5i16b_g3fz_ep6.keras `
    --adv-ckpt-prefix _v6_amcpa_adv_ep `
    --amcpa-frac 0.15 `
    --adv-epochs 5 --adv-lr 1e-4 --adv-label-smoothing 0.05 `
    --seed 20260720
# 5.0 restore-and-verify wrapper runs immediately after (protects v5.h5)
```
NOTE: `--ckpt` (checkpoint to resume from) and the exact stored checkpoint
filename for iter-16b ep6 must be confirmed against
`models/trained/checkpoints/` (or wherever `train_model_v5.py`'s `--stage
adv` resume path reads from) before running — cite the real path, do not
assume; if the ep6 checkpoint `.keras` file is not present on disk (only
the finalized/promoted `.h5` is), the plan must instead resume from
`zerotrust_ai_v5.h5` directly via whatever load path `--stage adv` supports
for an `.h5` source, and this discrepancy must be resolved and recorded
before executing.

### 5.3 — per-epoch gate sweep (inline, NOT backgrounded — see runtime gotcha below)

```powershell
$env:PYTHONPATH = "."
python -c "from models.robustness.eval_amcpa_gate import run_gate; run_gate('models/trained/checkpoints/_v6_amcpa_adv_ep5.keras', tag='v6_candidate_ep5')"
```

### 5.4 — full regression gauntlet (§7) against the best candidate epoch, BEFORE any promotion talk

```powershell
$env:PYTHONPATH = "."
python verify_v5_gates.py --model models/trained/checkpoints/_v6_amcpa_adv_ep5.keras
python verify_g10_pjdl_closure.py --model models/trained/checkpoints/_v6_amcpa_adv_ep5.keras
python -c "from models.robustness.eval_amcpa_gate import run_gate; run_gate('models/trained/checkpoints/_v6_amcpa_adv_ep5.keras', tag='v6_candidate_gauntlet')"
# plus whatever exact invocation each existing gate script exposes for
# SSEM-PN, PGD margin, ASCAD, and VRIPPLE/benign-FP re-checks — confirm the
# real script names/flags at execution time (see §7 note on unresolved
# script paths).
```
**Note on `verify_v5_gates.py` / `verify_g10_pjdl_closure.py` accepting a
`--model` override**: confirm this flag exists before relying on it; if
these scripts hardcode `models/trained/zerotrust_ai_v5.h5` internally
rather than accepting a path argument, the gauntlet must instead
temporarily point them at the candidate by copying the candidate to a
scratch path OUTSIDE `models/trained/zerotrust_ai_v5.h5` (never overwrite
v5) and adjusting the script's target constant only in a disposable/throw-
away invocation — this must be resolved during §6 step 1, not assumed.

### 5.5 — promotion (only after §7 gauntlet is 100% PASS)

```powershell
Copy-Item "models/trained/checkpoints/_v6_amcpa_adv_ep5.keras" "models/trained/zerotrust_ai_v6.h5" -Force
Get-FileHash "models/trained/zerotrust_ai_v6.h5" -Algorithm MD5
# v5.h5 remains untouched throughout — re-verify its md5 one final time:
Get-FileHash "models/trained/zerotrust_ai_v5.h5" -Algorithm MD5   # must equal ed267812f9e67ba38bb8923175a4759e
```

### Runtime gotcha

Run TF eval sweeps INLINE via `python -c "..."`, not via `Bash
run_in_background` — cold TF import combined with backgrounding has caused
hangs in this repo before. A warm inline sweep of 8 depths (the full
depth-sweep gate) completes in ~13s once TF is already warm in the shell.
Model load pattern: `Predictor('models/trained/....h5')` from
`models.robustness.evaluate_ood`; features via
`batch_power_features(X, feature_version)` from
`models.training_data.generate_dataset`.

---

## 6. No-go / hard-screen gauntlet — run BEFORE adopting anything

Order of operations (each step gates the next; stop and restore v5 on any
failure):

1. **Resolve script interfaces first**: confirm whether `verify_v5_gates.py`
   and `verify_g10_pjdl_closure.py` accept a model-path override, and
   confirm the exact on-disk location of the iter-16b ep6 `.keras`
   checkpoint (§5.2 note). Do not proceed past this step on assumptions.
2. Run §5.0 backup + pre-check.
3. Train the candidate (§5.2), immediately followed by §5.0 restore-and-
   verify of `zerotrust_ai_v5.h5`.
4. Run the AM-CPA gate sweep (§5.3) per candidate epoch; pick the epoch(s)
   that clear AM-1/AM-2/AM-4/AM-5 (§7) — if none do within 5 epochs, widen
   `--amcpa-frac` or add 5 more epochs before declaring Option A exhausted.
5. On the best candidate, run the FULL gauntlet (§5.4):
   - all 10 V5 gates (`verify_v5_gates.py`) — must be all_pass.
   - G3 (0.1967) and G5 thermal (0.95) closures — must hold or improve.
   - PJDL closure (`verify_g10_pjdl_closure.py`) — must stay 12/12.
   - SSEM-PN closure (V4 regression check) — must hold.
   - Real-silicon V5-RS numbers (domain-matched benign FP ~1.09%, DPA
     recall ~0.99, switching-stress FP 0) — re-run
     `vlsi/sca/v5rs_bridge.py` (or its documented invocation) against the
     candidate if it accepts a model path; if it is hardwired to
     `zerotrust_ai_v5.h5`, this check can only be performed AFTER promotion
     to `zerotrust_ai_v6.h5` and updating the invocation — record this
     ordering constraint explicitly in the execution log.
   - ASCAD benchmark re-run — must hold.
   - PGD robustness margin — must stay <= 0.21.
   - Benign specificity / VRIPPLE false-positive rate — must not degrade
     from its currently adopted value.
   - New AM-CPA depth-sweep gate (AM-1..AM-6, §7) — must PASS.
6. Any single regression anywhere in step 5 => REJECT the candidate,
   restore v5 (already byte-identical per the wrapper, but re-verify md5
   one more time), write a rejection note into
   `models/robustness/reports/amcpa_regression_gauntlet_v6_candidate.json`
   with the specific failing gate(s), and report to the user. Do NOT
   silently retry with weaker gates — return to §3 and either retune
   `--amcpa-frac`/epochs or escalate to Option B as a secondary lever.
7. Only if ALL of step 5 passes: promote per §5.5, update
   `models/robustness/reports/` with the final gauntlet JSON, and update
   memory/`current_state.md`-equivalent tracking (per repo convention) to
   record `zerotrust_ai_v6` as adopted alongside (not replacing) v5.

---

## 7. Acceptance gates (numbered)

- **AM-1**: flag_rate >= 0.90 at depth 0.18 (baseline v5: 0.008).
- **AM-2**: flag_rate >= 0.50 at depth 0.10 (baseline v5: 0.000).
- **AM-3** (best-effort, not a hard blocker for promotion — document if
  unreachable): flag_rate >= 0.20 at depth 0.05 (baseline v5: 0.000).
- **AM-4** (generalisation / anti-memorisation, held-out depths not present
  in the training augmentation range boundary): flag_rate >= 0.70 at depth
  0.22 and >= 0.40 at depth 0.14.
- **AM-5** (floor — tightest constraint): BENIGN control flag_rate <= 0.02
  (baseline v5: 0.000).
- **AM-6** (no regression at already-caught depths): flag_rate at 0.50/0.80/
  1.20 must be >= the corresponding v5 baseline value (0.531/0.805/0.914).
- **AM-7** (full gauntlet, §6 step 5): ALL pre-existing gates (10 V5 gates,
  G3, G5, PJDL 12/12, SSEM-PN, ASCAD, PGD margin <=0.21, VRIPPLE/benign FP,
  real-silicon V5-RS numbers) PASS with no degradation versus their
  currently recorded adopted values.
- **AM-8** (artifact integrity): `zerotrust_ai_v5.h5` md5 ==
  `ed267812f9e67ba38bb8923175a4759e` at every checkpoint in this plan's
  execution, verified immediately after every training/finalize invocation.
- **AM-9** (honesty): every new report JSON under
  `models/robustness/reports/` produced by this plan carries
  `"data_provenance": "synthetic"` and cites `redteam_amcpa_v5.json` as the
  baseline reference.

AM-1, AM-2, AM-4, AM-5, AM-6, AM-7, AM-8, AM-9 are hard blockers for
promotion. AM-3 is a stretch goal — record its actual value regardless of
whether it clears 0.20, and if it does not, note Option C (§8) as the
principled next step rather than forcing it via a gate-gaming change (e.g.
inflating BENIGN flag_rate, which would itself trip AM-5).

---

## 8. Rollback procedure

1. If any gauntlet step fails at any point: run the §5.0 restore-and-verify
   block. This is idempotent and safe to run multiple times.
2. Delete or archive (do not silently overwrite) any half-trained
   `_v6_amcpa_adv_ep*.keras` checkpoints that failed the gauntlet — keep
   them under `models/trained/checkpoints/rejected/` if useful for later
   diagnosis, or remove them if disk space matters; either way they must
   never be copied to `models/trained/zerotrust_ai_v5.h5` or
   `models/trained/zerotrust_ai_v6.h5`.
3. Confirm final state: `Get-FileHash models/trained/zerotrust_ai_v5.h5
   -Algorithm MD5` == `ed267812f9e67ba38bb8923175a4759e`; no
   `zerotrust_ai_v6.h5` exists unless it passed the FULL gauntlet in §6/§7.
4. Report to the user: which gate(s) failed, the actual numbers, and
   whether Option B (secondary label-smoothing tweak) or Option C (deferred
   feature-side detector, §3) is recommended as the next iteration.

---

## 9. Honesty / labelling section

- All AM-CPA traces used anywhere in this plan (training augmentation pool
  and the acceptance-gate probe) are **SYNTHETIC**, generated by
  `fam_amcpa`/`gen_amcpa`-style code — never captured on real silicon. No
  claim in any resulting report, patent draft, or paper section may imply
  real-silicon AM-CPA validation from this work alone.
- If a future phase captures real AM-CPA traces (e.g. on the Nexys A7-50T
  per `plan_silicon_validation_a7`), that data must be clearly separated
  and labelled `"data_provenance": "real_silicon"` in its own report file,
  never merged into the synthetic reports produced by this plan.
- The red-team baseline (`redteam_amcpa_v5.json`) is itself synthetic and
  must continue to be cited as such.

---

## 10. Open assumptions / unknowns not resolvable from the repo as read

These must be confirmed by whoever executes this plan, BEFORE §5.2 (do not
guess):

1. **Exact on-disk path of the iter-16b ep6 checkpoint** (`_v5i16b_g3fz_ep6
   .keras` or equivalent) that `--stage adv --ckpt <path>` should resume
   from. Only `models/trained/zerotrust_ai_v5.h5` (the finalized/promoted
   artifact) was directly confirmed in this planning pass; the raw
   checkpoint directory contents were not enumerated.
2. **Whether `verify_v5_gates.py` and `verify_g10_pjdl_closure.py` accept a
   `--model`/model-path CLI override**, or are hardwired to
   `models/trained/zerotrust_ai_v5.h5`. This determines whether the §6
   gauntlet can run directly against the candidate checkpoint or must wait
   until after a (reversible, gauntlet-gated) promotion to
   `zerotrust_ai_v6.h5`.
3. **Whether `vlsi/sca/v5rs_bridge.py` accepts a model-path parameter** for
   the real-silicon V5-RS regression re-check, or is hardwired similarly.
4. **The `--amcpa-frac` CLI flag and `AMCPA_FRAC_V6` constant do not exist
   yet in `models/train_model_v5.py` / `models/training_v2/data.py`** — they
   are proposed additions in this plan (§4), not currently-available flags.
   Confirm no naming collision with any in-flight work before adding.
5. **Whether the existing `models/robustness/reports/` naming convention
   has an established suffix pattern for "gate" vs. "eval" reports** beyond
   what was observed (`custom_attack_eval_v5i*ep*.json`) — this plan
   proposes `amcpa_gate_*.json`; rename to match repo convention exactly if
   a more specific pattern is discovered at execution time.

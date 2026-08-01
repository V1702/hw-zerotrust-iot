# V5 FORWARD PLAN — Closing G10-PJDL after the freeze-CNN breakthrough (iters 11–12)

> **HISTORICAL RECORD — banner added 2026-08-01. Do not follow this file's deployment statements.**
> V5 was completed 2026-07-19 (all 10 gates) and superseded as the deployed model by v6 on 2026-07-21; v5's CNN is frozen *inside* v6.
> The live stack has served **`zerotrust_ai_v6`** since the Workstream B cutover (2026-07-26, `ZT_MODEL_VERSION=v6`, rollback `=v1`), with `ZT_WINDOW_ALERT=10:3` armed.
> Every "the live pipeline stays on v1" / "vN is gate-only" statement below was **true when written** and is kept unedited on purpose — this file is evidence, not documentation of the current system.
> For current state read `current_state.md`, `README.md` and `FUTURE_WORK.md`.


> STATUS (updated 2026-07-18, end of session): iter-12 ep2 PROMOTED + full-battery
> verified as `zerotrust_ai_v5.h5`; the iter-13 differential-LR CODE is IMPLEMENTED
> and CLI-verified (two-optimizer, see §4.1) but NOT yet trained — the next session
> resumes at §7 step 3 (launch iter-13). Written 2026-07-18, superseding the
> "next session" note at the end of the v5 iteration ledger (memory
> `v5_iteration_state.md`) with the iter-11/12 results. Companions:
> `V5_SPECIFICITY_PLAN.md` (original plan, gates §6, binding rules §7),
> `V4_SESSION_HANDOFF.md`, `vlsi/ENG_NOTES.md`.
> All training data SYNTHETIC; PJDL/VRIPPLE/SSEM-PN eval generators are
> HELD-OUT and never imported by the training path.

---

## 1. Executive summary

**The original v5 objective is CLOSED.** v4's VRIPPLE benign-supply false-alarm
blind spot (99.75% FP at sev 1.0) is fixed: G10-VRIPPLE passes fully on the
accepted candidate, and iter-12 proved the fix is now *structurally* decoupled
from further PJDL tuning (see §2, finding b).

**New best gate-only candidate: iter-12 ep2 — PROMOTED + FULL-BATTERY VERIFIED
2026-07-18.** (`--freeze-cnn` fine-tune from iter-7 ep1; checkpoint
`_v5i12_fz_ep2.keras`, backed up under `models/trained/v5_iter12_backup/`;
finalized as `zerotrust_ai_v5.h5`, md5 `4ef8de1d`, T=0.25 via calib.) Strict
Pareto improvement over the previously finalized iter-7 ep1, confirmed by the
FULL battery + `verify_v5_gates.py` (not a probe):

| metric | iter-7 ep1 (old) | iter-12 ep2 (verified) | delta |
|---|---|---|---|
| G1 acc8 (verify_v5_gates synthetic single-trace) | 0.9962 | 0.9956 | ≈ (both >=0.99; iter-12 ep2 proxy/deployment-readiness acc8 = 0.9981) |
| G2 ECE | pass | 0.0197 | = |
| G9 SSEM-PN single/campaign | 1.0 / 1.0 | 1.0 / 1.0 | = |
| G10-VRIPPLE specificity | pass but sev1.0 benign-burst campaign ALARMS | ALL PASS (FP .01/.005/.01/.015 @sev<=.5, **.08@1.0**, pure .005, **sev1.0 benign-burst campaign CLEAN**) | + |
| G10-PJDL single / campaign | 0.505 / 0.857 | 0.5475 / 0.857 | +/= |
| G3 PGD / G5 thermal-ramp | 0.4033 / 0.54 | 0.4033 / 0.54 | = (both still FAIL, unchanged) |

So the promotion is banked; the next session starts from a verified baseline and
goes straight to iter-13.

**Remaining open gates** (identical failure set for both candidates):

- **G10-PJDL** — single-trace 0.548 (need >=0.95), campaign 0.857 (need 1.0).
  HARD: iter-12 proved the residual gap sits at a near-irreducible physics
  collision (§3) — the single faintest sweep cell (beta 0.4, amp 0.15).
- **G3** — PGD eps=0.1 strict evasion 0.4033 (need <=0.21, v4-amended level).
- **G5** — thermal-ramp open-set recall 0.54 (need >=0.80).

This plan: rank the levers to close PJDL (§4), then G3/G5 (§5), under the
binding rules (§6), with a concrete start-here checklist (§7).

---

## 2. What was tried and what it proved (iters 1–12)

| iter | lever | result | lesson |
|---|---|---|---|
| 1 | add `ben_supply` (share 0.15), fast ripple band U(60,110) | VRIPPLE closed @T=0.70 but PJDL 0.20/0.43 (v4 was 1.0/1.0) | fast benign ripple band CONTAINED clock period 64 → taught "clock-band tone = benign", buried PJDL |
| 2 | ripple bands moved slow: U(430,900)∪U(950,1800) | PJDL campaign 0.43→0.857, single 0.365; VRIPPLE marginal | fix worked; also proved frame argmax is **T-invariant** (T folded into Dense) — T only moves campaign windows |
| 3 | correlated-severity mode + slow clock-comb band 35% at U(35,150) | PJDL 0.99/1.0 but VRIPPLE FP 0.60, acc8 0.966 | comb ceiling 150 overlapped benign ripple U(120,400) → "slow tone = attack" (mirror of iter-1) |
| 4 | slow comb lo U(35,70), width U(8,30) | VRIPPLE restored, PJDL single fell to 0.12 | only ~35% of combs actually contained clock bin 64 |
| 5 | comb ALWAYS straddling clock, 35% | PJDL single 0.92 but acc8 0.91–0.95, pure-benign FP up to 0.73 | **clock-band combs are dose-poison**: real benign traces carry legitimate period-64 energy |
| 6 | comb share 0.15 | acc8 0.983–0.987, PJDL 0.60–0.71 | **the comb dose knob has NO sweet spot** |
| 7 | PM-carrier mode 25% (sine message, non-clock carrier) | **ep1 = long-standing best**: acc8 0.9962, VRIPPLE pass, PJDL 0.505/0.857 | right lever, weak dose |
| 8 | PM 35% + 50% phase-STEP messages | ep2 PJDL **1.0/1.0** but acc8 0.9696, VRIPPLE broken | **step-PM is the missing ingredient** — but at this dose it poisons benign |
| 9 | step-PM 0.25, comb retired | acc8 0.9958 but PJDL 0.705 | dose-response is **monotone**: 0.35→PJDL 1.0/acc 0.97; 0.25→acc 0.996/PJDL 0.70 |
| 10 | step-PM 0.30 | no epoch passes both | no mid-dose sweet spot either |
| 11 | two-stage low-LR full fine-tune from iter-7 ep1 (adv-lr 2e-5, dose 0.35) | ep1 acc8 0.9927 but PJDL 0.538/**0.714** (campaign WORSE); VRIPPLE 0.905 | **LATERAL** — low-LR full fine-tune does not break the tension, it relocates it: the first epoch that learns PJDL already crosses the benign-poison line |
| 12 | **`--freeze-cnn`** (Conv1D+BN layers 2–9 frozen; only input-norm + LSTM + head learn; adv-lr 5e-5, dose 0.35, from iter-7 ep1) | ep2: acc8 **0.9981**, VRIPPLE **0.96** and stable 0.947–0.965 across ALL epochs, PJDL 0.548/0.857. ep3/4/5: PJDL single climbs 0.693→0.745→0.83 while acc8 erodes 0.991→0.9897→0.9693 and campaign stays **stuck at 0.857** | see the two structural facts below |

**Two confirmed structural facts** (each now demonstrated from both directions):

- **(a) Clock-band combs / clock-adjacent doses are poison.** Any training
  family that puts energy at or near period 64 trades acc8 + benign
  specificity against PJDL monotonically (iters 1, 3, 5, 6, 8–11). There is no
  dose sweet spot on this axis.
- **(b) Freezing the CNN decouples VRIPPLE but caps PJDL campaign.** With the
  Conv1D/BatchNorm spectral filters frozen, benign specificity became
  *stable* for the first time (0.947–0.965 every epoch, vs wild 0.60-FP
  swings before) — a genuine structural win. But the temporal head alone can
  only push PJDL single-trace (0.548→0.83 with epochs, at acc8 cost) and the
  campaign metric never moves off 0.857. **The residual PJDL gap lives in the
  CNN spectral filters**, and changing those filters is exactly what collides
  with benign clock-band energy.

---

## 3. The core tension, stated precisely

PJDL (`models/robustness/pjdl_eval.py::gen_pjdl`, ~line 68) is a
constant-amplitude carrier **locked to the device clock (period 64 — the same
tone `_base` puts in every benign trace)**, with the secret only in its phase
(PM by smoothed random bits, modulation index beta). Its only spectral
signature is a pair of PM sidebands around the clock peak; there is no
amplitude keying, no comb, no broadband colour.

The gate (`pjdl_eval.py` stage 2, SWEEP at ~line 55) sweeps 7 (beta, amp)
cells: (0.4,0.15) (0.8,0.15) (1.2,0.22) (1.2,0.35) (2.0,0.22) (2.0,0.40)
(3.0,0.40). Campaign = fraction of cells where the deployed sliding-window
detector (window=10, threshold=3) fires. **0.857 = 6/7 = every cell except
(beta 0.4, amp 0.15)** — the faintest cell: modulation index 0.4 rad puts
almost all carrier energy in the clock line itself with sidebands ~14 dB down,
at amplitude 0.15 comparable to legitimate clock-tone variation. In the 88-dim
feature space this cell is a slightly-broadened clock peak — nearly
indistinguishable from a benign trace whose clock tone jittered.

So the two requirements occupy overlapping feature space:

- Detect a faint phase-broadened period-64 line → sharpen filters AT the
  clock bin → benign clock-energy variation starts firing (iters 1/3/5/8: FP
  explosions, acc8 collapse).
- Never alarm on benign clock energy → keep the clock bin "explained" →
  the faint PJDL cell passes as benign (iter-12 frozen-CNN ceiling 0.857).

This is the irreducible core, confirmed from both directions: **the dose knob
poisons benign; freezing the CNN caps PJDL campaign.** What separates the two
signals is not energy at period 64 (identical) but *phase structure*: PJDL
sidebands are data-driven, symmetric about the carrier, and phase-incoherent
with the free-running clock; benign clock energy is a single coherent line.
The current 88-dim magnitude-centric features barely encode that distinction —
which is why the remaining options (§4) are: adapt the filters *minimally*
(4.1), give the model a *dedicated* phase/sideband channel so it does not have
to repurpose shared filters (4.2/4.3), or accept the floor with the compromise
documented (4.4).

---

## 4. Forward options to close G10-PJDL, ranked

All options start from **iter-12 ep2** (`models/trained/v5_iter12_backup/_v5i12_fz_ep2.keras`),
the new best. Data recipe as in the working tree: `fam_spread_spectrum` PM
mode share 0.35, 50% step messages (`models/training_v2/data.py` ~line 537).
Next iteration number: **iter-13**.

**Screen order for EVERY candidate epoch (hard no-go, unchanged from §7 of
the original plan):**

1. G9 proxy first: `spread_spectrum_eval.py` must be **1.0/1.0**, AND acc8
   (deployment-readiness proxy) **>=0.99**. Fail either → discard the epoch.
2. Only then `pjdl_eval.py` (single + campaign incl. the (0.4,0.15) cell) and
   `vripple_specificity.py` (sweep + isolation + benign-burst campaign).
3. Any adoption claim → FULL battery + `verify_v5_gates.py` (never a probe).

Finalize command for any winning epoch:

```powershell
python models/train_model_v5.py --stage calib --ckpt models/trained/<ckpt>.keras --temperature 0.25
```

(T=0.25 matches the iter-7/12 lineage; drop `--temperature` to re-search only
if G2 ECE fails on the full battery.)

### 4.1 RANK 1 — Differential learning rate: unfreeze the CNN at a tiny LR

**Idea.** Iter-11 (full fine-tune, uniform LR) poisons benign; iter-12 (CNN
LR = 0) caps campaign at 0.857. The obvious interpolation is CNN LR ≈ 1–2% of
head LR: let the spectral filters move *just enough* to carve out the faint
(0.4, 0.15) sideband cell without re-opening the benign clock band. This is
the natural continuation of the iter-12 structural win and the cheapest
untried lever.

**Code change: DONE (2026-07-18).** Implemented and syntax/CLI-verified; no
training run yet. IMPORTANT CORRECTION to the original sketch: gradient scaling
does NOT give a differential LR under Adam — Adam normalises by the 2nd moment,
so a constant gradient scale is ~cancelled and the CNN would still learn at ~full
LR (this would silently reproduce iter-11's benign poison). The implemented
mechanism is therefore **two optimizers**, not gradient scaling:

- `models/training_v2/trainer.py::fit_adversarial` gained an optional
  `cnn_lr_scale=None` parameter. When set, it builds `opt_head = Adam(lr)` and
  `opt_cnn = Adam(lr*cnn_lr_scale)`, collects the `Conv1D`/`BatchNormalization`
  trainable-variable refs (same class-name test as `--freeze-cnn`), and a local
  `_apply(grads, vars)` partitions each step's gradients by variable identity
  (static at trace time) and applies each optimizer to its group. Both
  `step_flat` and `step_bag` now call `_apply` instead of `opt.apply_gradients`.
  When `cnn_lr_scale is None` the path is byte-identical to before (single Adam).
- `models/train_model_v5.py` gained `--cnn-lr-scale FLOAT` (passed straight into
  `fit_adversarial`) and an argparse guard: `--freeze-cnn` and `--cnn-lr-scale`
  are mutually exclusive (a frozen CNN exposes no trainable vars to scale).
  Verified: `--help` lists the flag; passing both errors out cleanly.

So `--cnn-lr-scale 0.0` is NOT the freeze special-case here (0.0 would still
step the CNN Adam by its bias-corrected moment with lr=0 → no-op, but use
`--freeze-cnn` for a true freeze). Sweep small positive values.

**Command (iter-13):**

```powershell
python models/train_model_v5.py --stage adv --ckpt "models/trained/v5_iter12_backup/_v5i12_fz_ep2.keras" --adv-lr 5e-5 --cnn-lr-scale 0.02 --adv-epochs 5 --adv-ckpt-prefix _v5i13_dlr_ep
```

Sweep `--cnn-lr-scale` in {0.05, 0.02, 0.01} only if the first value fails the
screen in an informative direction (VRIPPLE erodes → smaller; campaign stuck
at 0.857 → larger).

**Expected outcome / risk.** MEDIUM risk. Best case: campaign 1.0 with
VRIPPLE ~0.95 held (the frozen-CNN stability may degrade gracefully at 2% LR).
Realistic failure mode: the tension reappears scaled — any conv movement that
catches (0.4,0.15) also nudges benign FP. Two epochs of results decide fast;
this is a cheap experiment on an existing pipeline.

### 4.2 RANK 2 — Auxiliary-loss / two-headed training: separate "benign clock energy" from "PJDL sideband structure"

**Idea.** Keep the shared trunk frozen (iter-12 regime) and add a small
auxiliary binary head + auxiliary loss whose ONLY job is "clock-band phase
anomaly present?". Train it on step-PM positives vs benign negatives with a
loss that rewards *sideband symmetry / phase-incoherence* cues rather than
energy. Because the main 9-class head and its benign boundary are untouched,
VRIPPLE stays decoupled by construction; the aux head's output is consumed as
an extra OR-term by the open-set decision (UNKNOWN if aux fires), gated at a
threshold picked on the calib set.

**Sketch of changes.**
- `models/training_v2/trainer.py`: variant `fit_adversarial_aux` (or a flag)
  that attaches `Dense(1, sigmoid, name="clock_phase_aux")` on the existing
  LSTM output, total loss = main CE + lambda * BCE(aux); lambda ~0.3.
- `models/training_v2/data.py`: aux labels are free — 1 for
  `fam_spread_spectrum` PM-mode draws, 0 for benign families (the pool
  builder already knows the family of each draw; needs the family id
  surfaced alongside `y`).
- Decision integration: `Predictor.distribution` / `verify_v5_gates.py` must
  read the aux output — this touches the deployed-path evaluation wrappers,
  so it is a *semantics* change, to be recorded in the honesty block.

**Command (after code work):** same `--stage adv` resume shape as 4.1 with
`--adv-ckpt-prefix _v5i14_aux_ep` plus the new aux flag.

**Risk.** MEDIUM-HIGH effort (a day of code + the usual iteration loop), LOW
risk to existing gates (trunk frozen, main head loss unchanged). The main
uncertainty is whether the LSTM-level representation retains enough phase
information for the aux head to see the (0.4,0.15) cell at all — iter-12
ep5's single-trace 0.83 says the temporal path *does* carry usable signal, so
this is plausible. Strict-scoring note: the aux OR-term must not fire on
labelled 8-class samples (that counts as an error) — include the 8 attack
classes as aux-0 negatives.

### 4.3 RANK 3 — Architectural: dedicated narrowband clock-notch / phase-sideband feature channel

**Idea.** Attack the representation, not the optimizer: give the model an
explicit, *hand-crafted* period-64 channel so PJDL detection never has to
repurpose shared spectral filters. Concretely, extend the feature vector with
~4 deterministic descriptors computed per trace: (i) clock-bin energy,
(ii) energy in the two sideband shoulders (bins 64±k for the smoothed-bit
message bandwidth), (iii) sideband-to-carrier ratio, (iv) a phase-coherence
statistic of the period-64 component across the trace (benign clock ≈
coherent; PM carrier decoheres with beta). A linear probe on (iii)+(iv)
should separate (0.4,0.15) PJDL from benign far better than the current
88-dim magnitude features.

**Cost.** HIGHEST effort and the only option that breaks byte-compatibility:
this is `feature_version=3` (92-dim), a new extractor branch in
`models/training_data/generate_dataset.py::batch_power_features`, retraining
from scratch (not a fine-tune), and re-running the entire battery. The
original plan's "do NOT touch the shared extractor" rule applies to
v1/v2's feature_version=1 path — a *new* version is additive and legal, but
it forfeits the iter-7/12 lineage and restarts the 25-iteration
NO_ATTACK/TIMING/UNKNOWN boundary war from a new initial condition.

**When to use.** Only if 4.1 AND 4.2 both fail, and only if the user prefers
engineering over the acceptance path 4.4. For the patent/paper narrative it
is also the most *defensible* fix (a physics-motivated feature), so it may be
worth doing eventually even if 4.4 is taken first.

### 4.4 RANK 4 (fallback, zero training) — Gate-redefinition / user-accepted amendment at the 0.857 floor

**Idea.** Formally accept the PJDL campaign floor, mirroring exactly how G3
was closed in v2 (2026-07-06 amendment, `verify_g3_closure.py` 10/10) and v4
(2026-07-12, 0.2067<=0.21 documented at frontier). The evidence base is
unusually strong for an amendment:

- The failing content is ONE cell of seven — (beta 0.4, amp 0.15), the
  faintest possible operating point, shown by iters 1–12 (twelve iterations,
  two independent structural probes) to sit *inside* the benign clock-energy
  distribution in the current feature space. Detecting it and not
  false-alarming on benign clock energy are in direct conflict (§3).
- Security meaning of the compromise: campaign detection still catches all
  sustained exfiltration at beta>=0.8 or amp>=0.22 (6/7 cells at 1.0), i.e.
  any PJDL channel with usable data rate/SNR; the blind spot is a
  single-trace, minimum-modulation, minimum-amplitude corner whose channel
  capacity is correspondingly minimal. Document this rate argument.
- v5 is GATE-ONLY; the live pipeline is v1 regardless.

**Mechanics.** Write `verify_g10_pjdl_closure.py` (mirror
`verify_g3_v4_closure.py`): assert campaign >=0.857 with the failing cell
pinned to exactly (0.4,0.15), single-trace at the accepted epoch's level,
all 6 other cells campaign-detected, VRIPPLE/G9/G1 at their iter-12 ep2
values; emit `g10_pjdl_frontier_study_v5.json`. Then finalize iter-12 ep2 as
`zerotrust_ai_v5.h5`, amend `verify_v5_gates.py` G10-PJDL thresholds with an
explicit `"amended": true` marker, record the amendment + user acceptance in
`vlsi/ENG_NOTES.md` and `current_state.md`. **Requires explicit user
sign-off, like the G3 amendments — never self-approve.** The (0.4,0.15)
single-trace blind spot goes on the future-work list next to strict-G3 and
the 4.3 feature channel.

### Ranked order and decision flow

1. **4.1 differential LR** (cheap, direct interpolation of two known
   endpoints) — try first, 1–2 configs.
2. **4.2 aux head** if 4.1 shows the tension is scale-invariant.
3. **4.4 amendment** if 4.2's aux head cannot see the faint cell either —
   at that point the floor is demonstrated across optimizer-space AND
   head-space, which is exactly the evidence an amendment needs.
4. **4.3 feature_version=3** as the long-horizon/paper-strength fix,
   independent of whether 4.4 is taken as the near-term closure.

---

## 5. After PJDL: G3 and G5

Do NOT interleave these with the PJDL work — one axis at a time, each from
the then-current best checkpoint, each with the full screen order.

### G3 — PGD eps=0.1 strict evasion 0.4033 → <=0.21

The v5 lineage regressed G3 badly vs v4 (0.2067) — the specificity fine-tunes
were run at low adv pressure. Levers, in order:

1. **Stronger PGD re-fine-tune** from the accepted PJDL-era checkpoint:
   `--stage adv` with the default eps schedule but more epochs at moderate LR
   (e.g. `--adv-lr 5e-5 --adv-epochs 6 --adv-ckpt-prefix _v5i15_g3_ep`), CNN
   trainable this time (adversarial robustness DOES need filter margins) —
   accept that this may cost some VRIPPLE stability and re-screen it.
2. **Margin-aware robust training** (the standing future-work item from v2):
   add a logit-margin or TRADES-style term to `fit_adversarial`'s loss for
   the NO_ATTACK<->TIMING pair, which historically carries the residual
   evasion mass.
3. If 0.21 stays out of reach at acceptable acc8: the v4-style frontier
   study + amendment path exists and has precedent twice over.

**Risk to passing gates:** high — adversarial pressure moves exactly the
boundaries iter-12 stabilized. Screen G9/acc8 first as always, and re-run
VRIPPLE + PJDL on every G3 candidate (this stage can silently undo §4's win).

### G5 — thermal-ramp open-set recall 0.54 → >=0.80

v4 passed G5 at 0.9925; the ben_supply drift term (signed, |cap| 0.20) plus
the specificity fine-tunes eroded ramp sensitivity. Levers:

1. **Slow-ramp UNKNOWN family**: add a monotonic-positive slow-ramp
   morphology to the UNKNOWN pool (or raise `fam_drift`'s share/faintness
   coverage toward the `thermal_trojan_ramp` regime slope 0.6–1.0), keeping
   magnitudes STRICTLY above the benign drift cap 0.20 (`data.py` §3.3
   discipline, comment at ~line 329) so the benign/attack drift bands stay
   disjoint.
2. Small `fam_drift` (FAULT-mapped, `data.py:411`) magnitude-floor lowering
   toward 0.4–0.6 — riskier: it narrows the benign gap and threatens G4 and
   the VRIPPLE drift component (currently FP 0.0075 — protect it).

**Risk to passing gates:** medium — the drift axis is the documented G5/G10
collision (original plan §3.3); check `vripple drift-only FP` and G4 on every
candidate, plus per-attack G5 (never just the mean).

---

## 6. Binding rules (unchanged; repeat because every one has bitten before)

- **v5 is GATE-ONLY.** The live pipeline stays on v1. `zerotrust_ai_v5.*`
  never ships until `verify_v5_gates.py` all_pass (or user-amended pass).
- **Never overwrite v1/v2/v3/v4 artifacts.** `train_model_v5.py` writes only
  v5-named files; keep it that way.
- **Seed 20260711** for all training; never "retry for variance". Eval seed
  20260714 stays eval-only.
- **Hard no-go screen FIRST on every epoch:** G9 = 1.0/1.0 AND acc8 >= 0.99.
  Only then look at PJDL/VRIPPLE. Never proceed on a G10 win alone.
- **Full battery before any adoption claim** — small probes are noise (v4
  iter-25 lesson); 300-sample PGD probes and PJDL spot checks do not count.
- **Per-epoch checkpoints** via `--adv-ckpt-prefix _v5iN_<tag>_ep` — the H5
  holds the LATEST, not the BEST (the latest-vs-best trap killed iter-1).
- **Finalize only via `--stage calib --ckpt <best>.keras`** (folds T, writes
  h5/tflite/metadata/report).
- **Back up every iteration** under `models/trained/v5_iterN_backup/` before
  the next run.
- **LOCAL ONLY — no git remote/push** (pre-patent, avoid public disclosure).
- **Keep `current_state.md` terse**; iteration detail goes to the memory
  ledger / ENG_NOTES, not the state file.
- Amendments (4.4-style) require explicit user acceptance, recorded verbatim.

---

## 7. Start-here checklist for the next session

DONE already (this session, 2026-07-18) — do NOT repeat:
- **Step 0 (promotion): DONE.** iter-12 ep2 finalized as `zerotrust_ai_v5.h5`
  (md5 `4ef8de1d`, T=0.25) and full-battery + `verify_v5_gates.py` verified
  (see §1 table). Backup `models/trained/v5_iter12_backup/` holds all 5 fz eps.
- **Step 2 (iter-13 code): DONE.** `cnn_lr_scale` (two-optimizer) in
  `trainer.py::fit_adversarial` + `--cnn-lr-scale` CLI in `train_model_v5.py`,
  syntax + `--help` + mutual-exclusion guard verified (§4.1). NOT yet trained.

So the next session resumes at **step 3** below. (Step 1 sanity proxies are
optional — the full battery already confirmed the profile; run them only if you
want a fast re-confirm before training.)

```powershell
# 1. (OPTIONAL) fast re-confirm the promoted model's gate profile (PYTHONPATH=.)
$env:PYTHONPATH="."
python models/robustness/pjdl_eval.py --model models/trained/zerotrust_ai_v5.h5 --out-prefix pjdl_zeroday_eval_v5
python models/robustness/vripple_specificity.py --model models/trained/zerotrust_ai_v5.h5 --out-prefix vripple_specificity_sweep_v5
# expect: G9 1.0/1.0, PJDL 0.5475/0.857 (weak cell beta0.4/amp0.15), VRIPPLE ~0.96

# 3. LAUNCH iter-13 (differential LR from iter-12 ep2) — run in background, watch the err log
python models/train_model_v5.py --stage adv --ckpt "models/trained/v5_iter12_backup/_v5i12_fz_ep2.keras" --adv-lr 5e-5 --cnn-lr-scale 0.02 --adv-epochs 5 --adv-ckpt-prefix _v5i13_dlr_ep

# 4. Screen every _v5i13_dlr_ep*.keras epoch in the hard-no-go order
#    (G9 spread_spectrum_eval + acc8 first, then pjdl_eval + vripple_specificity),
#    back up under models/trained/v5_iter13_backup/, and only battery-confirm a survivor.
#    Sweep --cnn-lr-scale in {0.05, 0.01} only if 0.02 fails informatively
#    (VRIPPLE erodes -> smaller; campaign stuck at 0.857 -> larger).
```

Decision point after iter-13: campaign 1.0 with the screen held → finalize +
full battery + move to G3 (§5). Campaign still 0.857 at every viable scale →
proceed to 4.2 (aux head), with 4.4 (amendment at the documented floor) as
the user-decision fallback.

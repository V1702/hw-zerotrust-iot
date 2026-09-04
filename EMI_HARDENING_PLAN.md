# EMI HARDENING PLAN — the fast-band benign false-alarm gap

> ## ✅ EXECUTED AND **CLOSED NEGATIVE** 2026-09-05 → `EMI_HARDENING_RESULT.md`
>
> Gate 0 passed (real-silicon control holds exactly, 0.480 %). **G1 was built and run and
> moved the false-alarm rate by ~0.00**, and the reason is that this plan — and Gate 0's
> attribution table below — **blamed the wrong head**. `UNKNOWN` is the model's own 9th
> open-set class, not an aux-gate signature; measured directly, the aux gate fires on
> **1–5.5 %** of these traces while 99–100 % route to `UNKNOWN`. The false alarm is ~100 %
> **frozen-v5-base**, which no aux-head fine-tune can reach and which standing constraint
> forbids retraining. G3's notch was also measured: **inert on the aggressor, and it destroyed
> EM recall (0.993 → 0.207)**. Nothing promoted; no deployed md5 moved.
>
> **Do not re-open.** The read-this-first list is `EMI_HARDENING_RESULT.md` §7.

**Status: EXECUTED 2026-09-05, CLOSED NEGATIVE. Retained as the record of what was planned,
including the two predictions execution falsified.**
Opened 2026-09-04 by the v6 red-team remediation (`PROMOTION_AND_GEMINI_RESPONSE.md` §4).

## Kickoff prompt (paste this to resume)

> Execute `EMI_HARDENING_PLAN.md`. Gate 0 first: reproduce the fast-band FP table below and
> confirm the real-silicon control is still 0. Then G1..G4 in order. Do not retrain the base
> CNN, do not widen the benign tone set, and stop at the sign-off gate — promote nothing.

---

## 1. The finding, in one line

v6's benign false-alarm rate is **selective in the PERIOD of a periodic burst**, and the bad
band is exactly where a real SPI or I2C clock lands on a 100 MHz-sampled trace.

Measured, benign-only cohort, amplitude 0.35, burst width 3 samples, n = 300 traces/cell.
`off` / `on` are 10:3-consensus FP with `ZT_DESPECKLE` unset / `6:2`; `_tr` is per-trace.

| burst period (samples) | 7 | 9 | 12 | 32 | 64 | 128 | 512 |
|---|---|---|---|---|---|---|---|
| **consensus FP, despeckle OFF** | 0.990 | 0.867 | 0.987 | 0.640 | 0.030 | 0.000 | 0.000 |
| consensus FP, `ZT_DESPECKLE=6:2` | 0.990 | 0.867 | 0.977 | 0.690 | 0.030 | 0.000 | 0.000 |
| per-trace FP, despeckle OFF | 0.927 | 0.420 | 0.567 | 0.307 | 0.033 | 0.007 | 0.003 |

Source: `red_team_v6_emi_sweep.py` -> `red_team_v6_emi_sweep_results.json`.

### What this is NOT

* **Not the Gemini audit's claim.** That report asserted 98.5 % FP at a stated shape; at that
  shape it measures **0.0 %**. The number is wrong. The *phenomenon* is real, and it is only
  visible once period is swept — which is why it survived the original audit.
* **Not fixable by despeckling.** The `on` row is the `off` row. The run-length-guarded Hampel
  filter repairs **sparse impulses**; a dense periodic burst train raises the MAD sigma along
  with itself, so the outlier test stops firing. At period 32 despeckle is mildly **worse**
  (0.640 -> 0.690). Do not re-try this.
* **Not observed on real silicon.** Every number above is synthetic. The real Nexys A7-50T
  benign campaign runs at **0.480 % of windows** (2 pages per 94 captures) and none of that
  residue is EMI-shaped. *(An earlier draft cited "0/183 offline, 0/123 live" here; that is
  the triage BAND's inertness from §4.8 — a different measurement, corrected during
  execution.)* This is the single most important caveat in this document and it cuts both
  ways — it is why the issue is not urgent, and it is why the fix cannot be validated on the
  board we have.

## 2. Why it is worth doing anyway

The standing end goal is an **autonomous** deployment, where FP rate is the gating property
because no human absorbs a false page. A benign periodic aggressor at 1–15 MHz is the most
ordinary thing on an IoT board. That the current board never produced one is a fact about
**that board's activity**, not about the detector.

This is the first evidence-backed retrain case since the v7 programme closed NO-GO. It is
different in kind from v7: v7 aimed at **AM-CPA depth**, which is an aux **head-class** limit
that no base retrain can move (`v7_program_closed_nogo`, `s7_fp_accuracy_closed`). This aims
at **benign specificity**, which is a training-distribution property and is exactly what a
retrain can move.

## 3. The hypothesis

The 88-dim feature vector's first 64 bins are a **peak-normalised** FFT. A narrow burst train
with period p puts a comb of strong harmonics at multiples of `fs/p`. For small p those
harmonics land in the high bins that the attack corpus only ever populates during EM/DPA
leakage, and peak-normalisation then suppresses the benign body of the spectrum. The model has
simply never seen a **benign** trace shaped like that.

## 4. The plan

### Gate 0 — reproduce, and check the control (READ-ONLY, no training)
1. Re-run `red_team_v6_emi_sweep.py`; the table in §1 must reproduce within sampling noise.
2. Re-run the real-silicon benign cohort. **CORRECTED 2026-09-05, during execution:** this
   step originally said "0/183", but that figure is the **triage BAND's** inertness (§4.8) —
   a different measurement on a different question. The right control is the committed **P2
   benign campaign**: real Nexys A7-50T captures served through the DEPLOYED path, whose
   window FP is **0.480 %** (0.073 % with warm-up exclusion), 2 pages per 94 captures. *If it
   has moved, this plan is wrong about urgency and stops for a re-brief.*
3. Sweep **amplitude** and **width** at the three worst periods, so the fix is aimed at an
   envelope rather than at one cell.
4. **Positive control, mandatory:** the same sweep on an attack cohort. If a mitigation moves
   benign FP down and attack recall with it, it is not a fix. A zero needs a positive control.

### G1 — co-train benign with fast periodic bursts
Add a benign generator emitting burst trains over **period 5–32**, amplitude and width swept,
to the *benign* class only. Retrain the **aux gate head only**, frozen base — the same
freeze-and-fine-tune move that closed G3 and G5 for v5.

> **TRAP, from `redteam_v6_do_not_retry`: do NOT widen the benign TONE set.** That was tried
> and it **kills PJDL detection**. Bursts are not tones; keep them distinct, and re-run PJDL
> 12/12 as a blocker, not as a nice-to-have.

### G2 — the blockers this must not break
A candidate is rejected outright unless **all** of:
* `verify_v5_gates` **10/10**;
* PJDL **12/12**;
* AM-CPA all-blockers + stretch, at the **deployed 10:3 consensus** rung, not argmax
  (`markov_closed_wrong_rung` — measuring at the wrong rung is how this project has been
  wrong before);
* real-silicon benign FP **no regression** (0.011 domain-matched);
* full suite green ALONE.

### G3 — the honest alternative, costed before G1 is believed
A **spectral notch / comb-reject front-end** is cheaper than a retrain and needs no new data.
It is almost certainly the WRONG answer here and it is written down so it is rejected on
evidence: any serving-side front-end breaks the **streaming-vs-batch byte-equivalence
contract** unless `batch_power_features` gets it too — the exact reason `ZT_DESPECKLE` and
`ZT_RAW_FRONTEND` are both held. If G3 is pursued, it must land on **both** paths in one
commit, with an equivalence test.

### G4 — sign-off gate
Report and **stop**. Promote nothing. Deployment is batched (`deployment_batched_at_end`);
"done, not promoted" is the intended terminal state.

## 5. Stuck protocol

* **If G1 cannot beat the band without losing PJDL or AM-CPA**, that is a **finding**, not a
  failure: it would say the fast-band comb is inseparable from the leakage signature in this
  feature space. Record it as a negative result with the frontier measured, close the item,
  and do not re-open it. Precedent: `v5_pe_frontier_negative_result`.
* **If 3 iterations pass with no movement**, stop and re-brief rather than continuing to tune.
  Compute is ~1.8 h/iteration and is not the obstacle; the feature space may be.

## 6. Standing constraints (inherited, non-negotiable)

Never run `train_model_v5.py` in any form. Never fp16 the v6 aux gate. Retune no threshold,
band or rung, and relax no test. Modify nothing under `models/trained/` or `certs/` outside a
deliberate, reported promotion; **if any deployed md5 moves, STOP and report**. Label
synthetic vs real on every number.

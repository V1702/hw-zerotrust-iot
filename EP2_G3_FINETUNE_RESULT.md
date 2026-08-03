# EP2 G3 FINE-TUNE — RESULT

Closes `EP2_G3_FINETUNE_PLAN.md` (commit `e97e690`), FUTURE_WORK **§3.1 remainder**, the last
open base-model lead. Executed 2026-08-03. **NOTHING PROMOTED** — per §1 of the plan, this
item stops at "measured, not adopted", and it did.

**All cohorts in this document are SYNTHETIC** (generator-side eval, `eval_seed 20260702`,
`per_class 400`), except where a real-silicon number is explicitly labelled REAL. No real
trace was used here.

---

## 1. Headline — the fine-tune was not run, because there was nothing to recover

**`_v5i16b_g3fz_ep2` does not fail G3. It passes it, and it passes all ten gates plus PJDL
12/12, unmodified.** The 0.0067 miss the lead was built on is an artefact of comparing a
**pre-amendment** report against the **post-amendment** bar, with an eval-seed mismatch on
top. Measured on the gate as it exists in committed code:

| | deployed ep6 | ep2 |
|---|---|---|
| **G3 PGD@0.1, detection-scoped — the key `verify_v5_gates.py:104` reads** | 0.1233 | **0.1100 PASS** |
| G3 PGD@0.1, legacy any-misclass key (not the gate) | 0.2267 | 0.2167 |

Both at `eval_seed 20260702`. On the gate's own metric ep2 is **better** than the deployed
model, with 0.10 of margin against the ≤0.21 bar rather than a 0.0067 deficit.

**No bar was changed, no metric was redefined, no eval generator was touched.** 0.21 is
untouched. The detection-scoped key is the user-accepted amendment of 2026-07-21, already in
committed code, applied identically to both models. The legacy key is reported alongside
everywhere, and on it ep2 still reads 0.2167 > 0.21.

## 2. Why the lead was wrong — two independent defects in one table

The plan's §0 table (inherited from `vlsi/ENG_NOTES.md`, "REAL-GATE RE-SCREEN OF THE TOP 2")
compares `ep6 0.1967 PASS` against `ep2 0.2167 FAIL`. Both halves are unsound:

1. **Seed mismatch.** ep6's 0.1967 came from `robustness_v5i16bep6_offline.json`, `eval_seed`
   **20260714**. ep2's 0.2167 came from `robustness_v5i16bep2X_offline.json`, `eval_seed`
   **20260702**. At the *common* seed 20260702 on the legacy key, ep6 reads **0.2267** — i.e.
   worse than ep2's 0.2167, and itself over the 0.21 bar. The direction of the comparison
   reverses. (The plan's own note that acc8 is "on the `robustness_*_offline.json` scale,
   eval_seed 20260702" is true for acc8 and *not* true for the PGD figures in the same row.)
2. **Stale metric.** Both figures predate the 2026-07-21 detection-scoping amendment and are
   on the legacy `evasion_success_rate` key. The gate has read
   `evasion_success_rate_detection` ever since. ep2's stored report carries `null` for it —
   **ep2's number against the actual gate had never been measured** until E1.

The gap between the two keys is the open-set head: ~10.7% of ep2's "evasions" are perturbed
samples routed to UNKNOWN, which the amendment counts as detections rather than misses. ep6
gets exactly the same treatment (0.2267 → 0.1233).

## 3. E1 — reproduction on the real gate path

`vlsi/sca/ep2_screen.py`, the ENG_NOTES recipe verbatim: `--stage calib --temperature 0.25`,
then `spread_spectrum_eval` / `pjdl_eval` / `vripple_specificity` / `evaluate_robustness`.

| metric | plan §0 says | E1 measured | |
|---|---|---|---|
| acc8 | 0.9991 | 0.9991 | exact |
| p-e VRIPPLE | 0.9250 | 0.9250 | exact |
| PJDL single-trace | 0.7150 | 0.7150 | exact |
| PJDL campaign | — | 0.8571 | |
| G9 single / campaign | 1.0000 | 1.0000 / 1.0000 (400/400) | exact |
| PGD@0.1 legacy | 0.2167 | 0.2167 | exact |
| PGD@0.1 detection | never measured | **0.1100** | new |

The lead reproduces exactly on all five stated axes. The sixth number is the one that matters
and it had no prior value to reproduce against.

## 4. E2 — satisfied at zero epochs, deliberately not run

Gate E2 as written: *"a checkpoint exists with G3 ≤ 0.21 **and** no regression below deployed
ep6 on the other four."* ep2 satisfies that condition **unmodified**: G3 0.1100 ≤ 0.21, and
acc8 / p-e / PJDL / G9 are all ≥ ep6.

The freeze-CNN head-only PGD fine-tune was therefore **not executed**. It existed to buy back
0.0067 of margin that is not missing; running it could only have spent the three gains to fix
a non-problem, which is precisely the Pareto walk-back the plan pre-registered. This is not a
narrowing of scope — the sub-task's objective is met, by a stronger route than the one
planned, and E3 then supplied the evidence the item actually needed.

## 5. E3 — full 10-gate screen. 10/10 and PJDL 12/12

`vlsi/sca/ep2_e3_fullgates.py`. ep2 calibrated at T=0.25 into the deployed path, OOD and
readiness reports computed fresh, E1's offline/ssem/vripple/pjdl reports reused, both
verifiers run, everything restored.

```
V5 ACCEPTANCE PASS - all gates met (strict scoring; SSEM-PN closed AND benign
                     supply-noise specificity met).
per-gate: G1..G10 all PASS
V5 G10-PJDL CLOSURE PASS - amended gate met.   12/12 checks PASS
```

**Full like-for-like against deployed ep6.** This is the part the five-axis table hid: ep2 is
*not* a clean dominator across all ten gates. It is better on the axes the lead named and
slightly worse on three it did not.

| gate row | ep6 (deployed) | ep2 | bar | Δ |
|---|---|---|---|---|
| G1 acc8 | 0.9978 | **0.9991** | ≥0.99 | better |
| G1 macro-F1 | 0.9978 | **0.9991** | ≥0.90 | better |
| G1 recall TIMING | 0.9925 | **0.9950** | ≥0.80 | better |
| G1 recall CACHE | 0.9925 | **1.0000** | ≥0.80 | better |
| G2 ECE | **0.0028** | 0.0040 | ≤0.05 | *worse* |
| **G3 PGD detection** | 0.1233 | **0.1100** | ≤0.21 | better |
| G4 DPA any-attack recall | 0.9870 | **0.9880** | ≥0.80 | better |
| G5 mean open-set recall | **0.9842** | 0.9750 | ≥0.80 | *worse* |
| G5 thermal_trojan_ramp | **0.9500** | 0.9367 | ≥0.80 | *worse* |
| G6 acc @ σ=0.4 | **0.8229** | 0.8104 | ≥0.60 | *worse* |
| G7 p99 latency (ms) | 1.5000 | 2.1574 | ≤10.0 | *worse, but wall-clock* |
| G10 VRIPPLE FP @ sev0.00 | **0.0025** | 0.0050 | ≤0.05 | *worse* |
| G10 VRIPPLE FP @ sev0.50 | **0.0075** | 0.0100 | ≤0.05 | *worse* |
| G10 VRIPPLE FP @ sev1.00 | 0.1075 | **0.0975** | ≤0.15 | better |
| G10 PJDL single | 0.7100 | **0.7150** | ≥0.54 | better |
| p-e VRIPPLE | 0.9075 | **0.9250** | ≥0.89 | better |

Every one of those regressions clears its bar with wide margin, and several are within the
run-to-run noise this project has already documented (p-e alone is ±0.025 across five seeds).
**But "degrades nothing except the single binding gate" is too strong a claim and should not
be repeated.** The accurate statement is: *ep2 passes all ten gates and PJDL 12/12, is better
than ep6 on the five axes the lead named plus G3 itself, and is slightly worse on open-set
recall, noise robustness, calibration and two low-severity VRIPPLE cells.*

G7's p99 is a wall-clock SLO on a loaded box, not a model property — do not read it as a
regression.

## 6. STOPPED HERE. Nothing adopted, and adoption is NOT a formality

Gate E3 is the hard stop and it is honoured. **ep2 was not promoted, and this result is not a
recommendation to promote it.** Per plan §1, the cost is not the fine-tune:

- ep2 is **v5-lineage**. The deployed model is **v6 = frozen-v5 core + raw88 StopGradient aux
  gate**. Swapping the core re-bases the very thing the aux gate was calibrated against.
- The aux gate's calibration is invalidated and must be rebuilt via `graft_aux`.
- The full v6 battery re-runs: 10 gates, PJDL 12/12, AM-CPA all-blockers + stretch.
- Real-silicon no-regression against the ten REAL captures re-runs.
- `V6_AUX_GATE_LEDGER.md` records the aux gate is **inert on nine of ten** novel vectors, so a
  re-based core could move the one vector (`voltage_glitch_novel`) it does carry — and that
  is not predictable from these v5-lineage numbers.

None of the above was done. What this item establishes is only that **the base-model candidate
is gate-clean on the v5 battery**, which is the precondition for that separate, later decision
— not the decision itself.

## 7. What to carry forward

1. **The §3.1 remainder is CLOSED — as a measurement result, not a negative one.** There is no
   remaining base-model fine-tune lead. Do not re-open it looking for the 0.0067; it does not
   exist.
2. **Check which metric key a historical number was measured on before building a lead on
   it.** The detection-scoping amendment silently invalidated every PGD figure recorded before
   2026-07-21. This project now has *three* documented scale traps of this shape: two acc8
   scales, two PGD keys, and the eval-seed axis cutting across both.
3. **Never compare two checkpoints across different eval seeds.** The seed is in
   `config.eval_seed` of every report — read it. The whole lead came from a table whose two
   rows were 12 days and one seed apart.
4. **A candidate screen must re-derive the incumbent's number too, not quote it from a
   committed report.** ep6's committed 0.1967 was true when written and stale when reused.

## 8. Evidence

- `models/robustness/reports/ep2ft_screen_ep2ftE1.json` — E1 five-number summary
- `models/robustness/reports/robustness_ep2ftE1_offline.json` — acc8 + both PGD keys
- `models/robustness/reports/{pjdl_zeroday_eval,vripple_specificity_sweep,custom_attack_eval}_ep2ftE1.json`
- `models/robustness/reports/ep2ftE3_verify_v5_gates_result.json` — 10/10
- `models/robustness/reports/ep2ftE3_verify_g10_pjdl_closure_result.json` — 12/12
- `vlsi/sca/ep2_guard.py`, `ep2_deployed_guard.py`, `ep2_screen.py`, `ep2_e3_fullgates.py`

**Guard, before and after every step:** five frozen md5s unchanged (v1 `9a2f8f4b…`, v5
`ed267812…`, v5 tflite `faf9e423…`, v6 `9379447d…`, v6 tflite `764bee4e…`); the six
clobber-prone deployed artefacts restored byte-identical (`check: 0 of 6 drifted`); the eight
tracked report/result files restored via copy + `git checkout --`; no tracked file modified at
any point.

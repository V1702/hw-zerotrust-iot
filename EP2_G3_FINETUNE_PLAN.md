# EP2 G3 FINE-TUNE — plan of record  ✅ **EXECUTED 2026-08-03 → `EP2_G3_FINETUNE_RESULT.md`**

> **OUTCOME: the plan's own §0 premise was false — ep2 does NOT fail G3.** The 0.0067 miss
> came from a table that compared ep6 at `eval_seed 20260714` against ep2 at `20260702` and
> quoted the pre-amendment legacy `evasion_success_rate` key. The gate reads
> `evasion_success_rate_detection`. At the common seed: **ep2 0.1100 vs ep6 0.1233, bar
> ≤0.21 — ep2 passes and beats the deployed model.** E1 reproduced all five stated numbers
> exactly; **E2's fine-tune was NOT run** (its gate is met by ep2 unmodified — nothing to
> recover); E3 screened ep2 at **10/10 gates + PJDL 12/12**. Stopped at E3 per §1.
> **NOT ADOPTED.** Kept as the plan of record; do not re-execute.

**FUTURE_WORK §3.1 remainder, the one open base-model lead.** Opened 2026-08-02 after §4.8
closed. Execute only on the user's explicit go.

> **Kickoff prompt for a fresh session:**
> *"Execute `EP2_G3_FINETUNE_PLAN.md` — the ep2 head-only PGD fine-tune. One item, gates per
> sub-task, nothing promoted, stop at the sign-off gate."*

---

## 0. The lead, and what it is worth

`models/trained/v5_iter16b_backup/_v5i16b_g3fz_ep2.keras` is **the one checkpoint of 31**
that degrades nothing except the single binding gate:

| metric (bar) | deployed ep6 | ep2 |
|---|---|---|
| acc8 | 0.9978 | **0.9991** |
| **PGD@0.1 (≤0.21)** | 0.1967 PASS | **0.2167 FAIL** |
| p-e VRIPPLE | 0.9075 | **0.9250** |
| PJDL single (≥0.54) | 0.7100 | **0.7150** |
| G9 spread-spectrum (≥0.90) | 1.0000 | 1.0000 |

Misses G3 by **0.0067**. G3 is a **security** gate: it must clear 0.21 outright. **No
amendment is to be sought and none accepted** — unlike the p-e and PJDL amendments, a
weakened adversarial bound is exactly the kind of number a customer probes.

acc8 figures above are on the `robustness_*_offline.json` scale (eval_seed 20260702,
per_class 400), **not** the `training_report_v5.json` scale which reads 0.9981 for ep6.
**Never mix the two.**

## 1. THE COST NOBODY HAS PRICED YET — read before agreeing

**ep2 is a v5-lineage checkpoint. The deployed model is v6 = frozen-v5 core + raw88
StopGradient aux gate.** So a successful fine-tune does **not** swap in. Adopting it
re-bases the frozen core the aux gate was calibrated against, which means:

- the aux gate's calibration is invalidated and must be rebuilt (`graft_aux` path),
- the full v6 battery re-runs: 10 gates, PJDL 12/12, AM-CPA all-blockers + stretch,
- real-silicon no-regression re-check against the ten captures,
- and `V6_AUX_GATE_LEDGER.md` records that the aux gate is **inert on nine of ten**
  vectors, so a re-based core could move the one vector it does carry.

The fine-tune is 1–2 epochs. **The adoption is the expensive part.** This plan therefore
stops at "measured, not adopted" and the adoption decision is a separate, later item.

**Pre-registered expectation: this probably fails.** `v5_pareto_frontier_31ckpt` shows
p-e / PJDL / PGD ride the *same* boundary on opposite sides, so the most likely outcome is
that recovering 0.0067 of PGD margin walks ep2 back to ep6 and surrenders the three gains.
That is a legitimate result and closes the lead; it is not a reason to keep sweeping.

## 2. Sub-tasks, each with its gate

### E0 — Guard
Back up the five frozen artefacts' md5s and the deployed h5 **before** anything runs.
`--stage adv` exports the LAST epoch into the deployed h5 — see
`feedback_calib_clobbers_deployed_h5`: screening a candidate overwrites six deployed
artefacts. Use a backup + EXIT trap, and **never pair `&` with `run_in_background`** (it
kills the trap silently).

**Gate E0:** five md5s recorded; deployed h5 backed up; `git status` clean.

### E1 — Reproduce ep2's numbers before changing anything
Re-screen ep2 through the **real gate path** (not the offline probe) and confirm 0.2167 /
0.9991 / 0.9250 / 0.7150 / 1.0000. If these do not reproduce, the lead is already stale and
the session stops here.

**Gate E1:** ep2's five numbers reproduce within noise, on the stated scale. Any mismatch
is reported, not absorbed.

### E2 — The fine-tune, one shot
Freeze-CNN **head-only** PGD fine-tune **seeded from ep2, not ep6**. 1–2 epochs, low lr.
Target: recover ≥0.0067 of PGD margin while holding acc8 ≥ 0.9978, p-e ≥ 0.9075,
PJDL ≥ 0.7100, G9 ≥ 0.90.

**CNN stays frozen throughout.** Unfrozen movement re-opens VRIPPLE every single time
(iters 11/13/13b/15, §5 do-not-re-run).

**Gate E2:** a checkpoint exists with G3 ≤ 0.21 **and** no regression below deployed ep6 on
the other four. Anything else is a negative result — record it and go to E4.

### E3 — Full 10-gate screen, only if E2's gate passed
`verify_v5_gates.py` + `verify_g10_pjdl_closure.py` on the candidate. No adoption, no
promotion, no `describe()` change.

**Gate E3:** 10/10 and PJDL 12/12 on the candidate, with the deployed artefacts untouched
(md5s identical). **Stop here regardless of outcome** — adoption is a separate item per §1.

### E4 — Close out
`EP2_G3_FINETUNE_RESULT.md`; terse updates to `current_state.md`, `FUTURE_WORK.md`
(§3.1 remainder, STATUS table), `vlsi/ENG_NOTES.md`, `vlsi/BUGS_FIXED.md` if anything broke,
`RESUME_PROMPT.md`. If negative, add it to **§5 DO NOT RE-RUN** with the mechanism, so the
next session does not re-sweep it.

**Gate E4:** full suite green, four verifiers green, five md5s unchanged, and §3.1's
remaining lead is either closed or has a stated next step that is not another sweep.

## 3. Traps

1. **`--stage adv` clobbers the deployed h5** (six artefacts). Backup + EXIT trap.
2. **Never pair `&` with `run_in_background`** — kills the trap silently.
3. **Two acc8 scales.** `robustness_*_offline.json` ≠ `training_report_v5.json`. Never mix.
4. **CNN must stay frozen.** Unfrozen ⇒ VRIPPLE false alarms return, every time.
5. **No G3 amendment.** It is a security gate. Amendments need explicit labelled user
   acceptance and should not even be proposed here.
6. **`deployment_readiness` overwrites three TRACKED `readiness_*.png`** of the deployed
   model. `git checkout --` them or pass `--plot-prefix`.
7. **Known flake:** `tests/unit/test_ai_inference.py::test_single_latency_under_target`.
   p99 over 50 samples == max, so one cold call fails the 10 ms bar under load. Re-run in
   isolation; **do not relax the bar.**
8. **PowerShell 5.1 — no `&&`/`||`.** Write a real `.py`/`.ps1` and run it by path.
9. **`ZT_RAW_FRONTEND` stays UNSET** on this box; never fp16 the v6 aux gate; never hardcode
   88 — call `active_feature_version()`.

## 4. Stuck protocol

- **E1 does not reproduce** → stop. The lead is stale; say so and hand back.
- **E2 recovers G3 but loses a gain** → that is the Pareto boundary asserting itself. Record
  it as the closing evidence, add to §5, do **not** sweep lr/epochs looking for a better draw.
- **E2 recovers nothing in one shot** → stop. "One shot, not expected to succeed" was the
  pre-registration; a second shot needs a new *mechanism*, not another seed.
- **Any gate fails twice** → stop, write what was seen with the actual output, hand back.

## 5. Invariants

LOCAL ONLY, never `git push` · never self-promote; promotions are BATCHED and "done, not
promoted" is the correct terminal state · md5-guard the five frozen artefacts before AND
after every step plus `git status` · no benchmark gaming: no eval-generator edits, no metric
redefinition, no loosened bars, no deleted/skipped/xfailed tests · label SYNTHETIC vs REAL
in every report · suite must not regress (641 at the time of writing, incl. the known flake).

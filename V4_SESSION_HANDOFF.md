# V4 Broadband Hardening — Session Handoff (2026-07-11/12)

**Purpose:** exact resume point for the next session. Read this FIRST, then
`V4_HARDENING_PLAN.md` (approved plan; do NOT re-plan).

## Status at end of session

- Plan steps 1–3 (Fix-1 88-dim features, Fix-2 spread-spectrum UNKNOWN family +
  pink noise, Fix-3 v4 training driver) are DONE and committed-ready.
- Step 4 (acceptance gates) is IN PROGRESS: we are iterating training
  hyper-parameters in `models/train_model_v4.py`. Iterations 1–18 complete
  (iter-18 FAILED — TIMING 0.732; see ledger); iter-19 launched 2026-07-12.
- Step 5 (documentation) not started.

## The one remaining problem

Everything except ONE gate axis has been achieved (see iter-16 below). The open
fight is the **NO_ATTACK / TIMING / UNKNOWN three-way boundary in the
"smooth / deep-lowpass / low-energy" signal region**, where real ASCAD
domain-matched benign traces live:

- If TIMING is oversampled enough to pass its recall gate, it annexes the
  smooth region → ASCAD benign specificity fails (G4).
- If benign gets more deep-lowpass augmentation to reclaim it, UNKNOWN annexes
  it instead → NO_ATTACK recall collapses.

## Best result achieved: **iter-16** (config reproducible, see below)

- acc8 = 0.991, macro-F1 0.992, all per-class recalls ≥ 0.948
  (TIMING 0.948, CACHE 0.997, NO_ATTACK 0.983)
- ECE 0.0289 (gate ≤0.05), p99 latency 1.44 ms (gate ≤10 ms), bag N=100 = 1.0,
  σ=0.4 noise acc 0.735 (gate ≥0.60), ASCAD DPA any-attack recall 0.989–0.994
- **FAILED only G4 benign side:** ASCAD dm benign specificity 0.30–0.41
  (gate ≥0.95) — TIMING annexed the deep-lowpass region.
- Iter-16 config = current `train_model_v4.py` with:
  `OVERSAMPLE = {CACHE:3.0, TIMING:5.25, NO_ATTACK:3.0, UNKNOWN:0.25}`,
  `BENIGN_LOWPASS_PROB = 0.15`, `TRAIN_SEED = 20260711` (deterministic seed —
  iter-16 is reproducible by restoring those two lines and rerunning).
- NOTE: `models/trained/zerotrust_ai_v4.{h5,tflite}` and
  `training_report_v4.json` are OVERWRITTEN by every run — they currently hold
  the LATEST iteration, not necessarily the best. If the latest run is worse
  than iter-16, reproduce iter-16 via its config above.

## Full iteration ledger — DO NOT REPEAT THESE MISTAKES

| Iter | Change | Result / lesson |
|---|---|---|
| ≤7 | baseline v4 recipe | faint-timing UNKNOWN family conflicts with low-amp TIMING → TIMING→UNKNOWN leakage |
| 8 | faint band edge 0.10→0.08 | BACKFIRED: fainter tones look benign, open-set swallowed benign. Band edge is NOT the lever; conflict volume is |
| 9–10 | SPREAD_FRAC 0.8→0.7 | balance kept: some faint-tone UNKNOWN needed so "faint tone ≠ benign" stays learnable |
| 10–11 | G4 discovered: ASCAD dm benign → 100% SPA (v4 features expose a region benign training never covered) | shallow uniform lowpass (300–1000) NOT enough |
| 12 | benign log-uniform lowpass m∈(60,1000) p=0.15 + TIMING shallow lowpass (600–1000) at half rate | ASCAD dm fixed (0.99 NO_ATTACK), TIMING 0.98 — but CACHE collapsed 0.49 (run-sensitive CACHE/DPA boundary; gen_cache is bimodal) |
| 13–14 | CACHE oversample 2.0→3.0 | CACHE fixed (0.997) but TIMING fell 0.78/0.715. Disjoint lowpass ranges (benign ceiling 600) also backfired → reverted to overlap |
| 15 | CACHE 2.5 probe | disproved clean CACHE↔TIMING trade: CACHE held, NO_ATTACK collapsed 0.727 (164→UNKNOWN). Fragile axis = NO_ATTACK/TIMING/UNKNOWN |
| 16 | joint TIMING 5.25 + NO_ATTACK 3.0 | ALL recalls pass, acc8 0.991 — but ASCAD dm benign specificity 0.30–0.41 (TIMING annexed deep-lowpass). BEST overall so far |
| 17 | BENIGN_LOWPASS_PROB 0.15→0.25 only | BACKFIRED: UNKNOWN (not NO_ATTACK) annexed the extra smooth benign mass → NO_ATTACK 0.273 (434→UNKNOWN). Augmentation volume is NOT the lever when classes overlap; class weight is |
| 18 | keep lowpass 0.25; NO_ATTACK 3.0→4.0, UNKNOWN 0.25→0.20 | FAILED (over-corrected): NO_ATTACK 1.0 (benign side fixed) but TIMING collapsed 0.732 (84→NO_ATTACK, 77→UNKNOWN); acc8 0.9637. All other classes clean (CACHE 0.978, UNKNOWN 0.969). Answer lies between NO_ATTACK 3.0 and 4.0 |
| 19 | NO_ATTACK 4.0→3.5 (bracket midpoint) + FAINT_NOISE_MAX 0.15→0.10 (lever 2) | HALF-FIXED: FAINT_NOISE_MAX cut killed the TIMING→UNKNOWN leak (77→2, keep 0.10 permanently) but TIMING still 0.725 (163→NO_ATTACK, all on the one amp boundary); acc8 0.9652; NO_ATTACK 1.0, all else clean. Bracket now 3.0 (TIMING 0.948) vs 3.5 (0.725) |
| 20 | NO_ATTACK 3.5→3.25 (bisect), keep FAINT_NOISE_MAX 0.10 | BACKFIRED: axis is BISTABLE, not smooth — below ~3.5 the smooth basin flips wholesale to UNKNOWN: NO_ATTACK 0.203 (478→UNKNOWN), TIMING 0.697, acc8 0.859. NEVER reduce NO_ATTACK below 3.5 while UNKNOWN=0.20. NO_ATTACK 3.5 is the anchor |
| 21 | keep NO_ATTACK 3.5; raise TIMING 5.25→5.75 (ratio 1.64) | IMPROVED but short: TIMING 0.772 (135→NO_ATTACK, gate 0.80), NO_ATTACK 0.993, CACHE 0.997, UNKNOWN 0.919, acc8 0.9702. Ratio axis is smooth on this side: 1.5→0.725, 1.64→0.772 |
| 22 | TIMING 5.75→6.0 (ratio 1.714) | BACKFIRED: basin flipped to UNKNOWN despite lowpass 0.25 defence — NO_ATTACK 0.277 (434→UNKNOWN), TIMING 0.758, acc8 0.8756. At anchor 3.5 the ratio cliff sits between 1.64 and 1.714; lowpass 0.25 does NOT protect against it |
| 23 | raise BOTH: NO_ATTACK 4.0 (anchor that held benign 1.0 in iter-18, whose failure was TIMING→NO_ATTACK not a flip) + TIMING 6.75 (ratio 1.6875, between 1.64 and 1.714) | **G1 PASS — first config with both sides intact**: acc8 0.9738, macro-F1 0.9826, TIMING 0.888 (33→NO_ATTACK, 34→UNKNOWN), NO_ATTACK 0.905 (57→UNKNOWN), CACHE 0.997, UNKNOWN 0.989, all attack classes 1.0. Quick G4 diag: ASCAD dm benign → NO_ATTACK:1.00. Dual-raise (anchor+ratio together) is the lever that breaks the seesaw. FORMAL GATES: 7/9 PASS — G1 FAIL marginal (deployment-eval acc8 0.9666 < 0.97), G3 FAIL (PGD ε=0.1 evasion 0.2033 > v2's 0.1133). G2/G4/G5/G6/G7/G8/G9 all PASS (G5 0.9958, G9 1.0/1.0). Artifacts backed up in models/trained/iter23_backup/ |
| 24 | Probe A: TIMING 7.0 at anchor 4.0 (ratio 1.75 = iter-16's winning ratio with strong anchor). Targets the marginal G1 acc8 miss | REGRESSED: acc8 0.9652, TIMING 0.752 (48→NO_ATTACK, 101→UNKNOWN), NO_ATTACK 0.973. The ~1.71 ratio cliff exists at anchor 4.0 too — ratio >1.6875 is off-limits at any tested anchor. Iter-23 restored from backup; iter-23 = FINAL config, no more oversample probes |
| 25 | G3 fix: `--stage adv --ckpt iter23_backup/zerotrust_ai_v4.h5 --adv-epochs 14 --adv-ckpt-prefix _v4_g3fix_ep` (14 extra PGD epochs on the iter-23 model; per-epoch ckpts allow picking; config file reverted to iter-23 first so pools match) | **BIG WIN on clean metrics**: acc8 0.9938, macro-F1 0.9937, NO_ATTACK 1.0, TIMING 0.953 (28→NO_ATTACK; arcsine ceiling), CACHE 0.997, UNKNOWN 0.844 (56→NO_ATTACK, still ≥0.80), T=0.90. Extra adv epochs SHARPENED the NO_ATTACK/TIMING boundary rather than degrading it. Checkpoint sweep (g3_frontier_study_v4.json): strict G3 floor 0.16–0.18 across 15 models — 0.1133 unreachable in 88-dim + open-set strict scoring → amendment path (verify_g3_v4_closure.py, 3a–3e, PENDING USER ACCEPTANCE). ep5 finalized first: full chain 8/9 strict PASS (acc8 0.9944, TIMING 0.9975, G9 1.0/1.0) but gate-battery strict evasion 0.2067 > amended 3d ≤0.20 (probe said 0.1806; 300-sample noise). Pivot tried: ep7 finalized (acc8 0.9721, probe evasion 0.1718) but full battery showed IDENTICAL strict evasion 0.2067 AND G1 FAIL (NO_ATTACK 0.79) — probe advantage was sampling noise. ep5 restored as FINAL v4; final chain re-confirmed 8/9 strict. **AMENDMENT ACCEPTED BY USER 2026-07-12** (3d bound 0.21, measured 0.2067; strict G3 deferred to future work) → verify_g3_v4_closure.py 10/10 PASS. **V4 COMPLETE: zerotrust_ai_v4 = iter-25 g3fix ep5, 8/9 strict + amended G3.** Cleanup done (kept _v4_g3fix_ep5.keras + iter23_backup) |

### Hard-won rules (violating any of these has already cost a full run)
1. `TRAIN_SEED=20260711` is fixed — configs are reproducible; never "retry the
   same config hoping for variance".
2. Overlapping augmentation ranges get claimed by exactly ONE class — adding
   more of the overlapped data to the losing class feeds the winner (iter-17).
   Move class weights (oversample) instead.
3. TIMING amp = 0.3|cos| (arcsine): 12.8% of TIMING mass is irreducibly
   benign-like; TIMING recall ceiling ≈ 0.95–0.98, don't chase 1.0.
4. CACHE needs oversample ≥3.0 (bimodal generator; boundary vs DPA is
   run-sensitive below that).
5. Old "TIMING 5.0 collapses NO_ATTACK" applied at NO_ATTACK 2.5 — ratios
   matter, not absolute values.
6. After context compaction: files shown in old context may be STALE — always
   re-read `training_report_v4.json` fresh and cross-check the log tail
   (`=== v4 TRAINING COMPLETE ===`) + file mtimes.
7. Edit tool needs a fresh Read of the target range after every compaction.
8. Training launch pattern (Windows, TF at C:\ztf): Bash tool,
   `cd <repo> && PYTHONPATH=. python models/train_model_v4.py > <abs scratchpad log> 2>&1`,
   `run_in_background: true`; then a separate
   `until grep -aq "[1/6]" log; do sleep 5; done; echo STARTED_OK` watcher.
   Run takes ~35–40 min.

## If iter-18 failed — next levers, in order
1. NO_ATTACK 4.0 was too weak → try 5.0 (keep UNKNOWN 0.20).
2. If UNKNOWN still annexes smooth benign: the faint-TIMING UNKNOWN half is the
   attractor — cut `FAINT_NOISE_MAX` 0.15→0.10 or raise `SPREAD_FRAC_V4`
   0.7→0.8 (iter-9 showed 0.8 fixes leakage at cost of some benign→UNKNOWN;
   with the new benign lowpass mass that trade may now be favourable).
3. If TIMING re-annexes instead: trim TIMING 5.25→5.0 (safe floor per iter-11)
   and/or decouple TIMING lowpass prob from the 0.5× ratio in the code.
4. Consider a targeted eval-time check between runs instead of full retrains:
   `scratchpad/diag_ascad_feats.py` (grep "v4 pred"; PASS = "ASCAD dm benign :
   NO_ATTACK:0.99") — costs seconds, catches G4 without deployment_readiness.

## Verification chain once training-report recalls pass (Step 4)
1. `diag_ascad_feats.py` quick G4 check (above).
2. `PYTHONPATH=. python models/robustness/deployment_readiness.py --model models/trained/zerotrust_ai_v4.h5 --out models/robustness/reports/deployment_readiness_v4.json --plot-prefix v4_` (~157 s, background).
3. G9: `models/robustness/spread_spectrum_eval.py --model ...v4.h5 --baseline ...v2.h5` (campaign detect ≥0.90, single-trace ≫0.0425).
4. G5: `evaluate_ood.py` → robustness_v4_ood.json (mean open-set recall ≥0.80).
5. A.1: evaluate_robustness → robustness_v4_offline.json.
6. `verify_v4_gates.py`; then pytest + verify_phase12_FINAL regression.

## Step 5 (after all gates green)
ENG_NOTES "v4 broadband hardening" (full iteration ledger above), refreshed
custom_attack_eval_v4 reports, memory update, final cleanup keeping only the
single best model. **LOCAL ONLY — NO git push (pre-patent).**

## Gates reference
G1 acc8 ≥0.97 + per-class recall ≥0.80 · G2 ECE ≤0.05 · G4 ASCAD dm benign
specificity ≥0.95 + DPA recall ≥0.80 · G5 open-set mean ≥0.80 · G6 σ=0.4 acc
≥0.60 · G7 p99 ≤10 ms + bag N=100 ≥0.99 · G9 SSEM-PN campaign ≥0.90.

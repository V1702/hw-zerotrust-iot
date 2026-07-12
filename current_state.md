# CURRENT STATE — Hardware Zero-Trust IoT
# (short: state only. Detail -> git log + vlsi/ENG_NOTES.md.
#  Bugs -> vlsi/BUGS_FIXED.md. Verified phases -> LEDGER below.)

V4 BROADBAND HARDENING COMPLETE 2026-07-12 (branch phase-v4-broadband-hardening):
zerotrust_ai_v4 = iter-25 g3fix ep5 (9-class, 88-dim feature_version=2, calib T=0.70;
gate-only adoption — live pipeline stays on v1). Fixes the SSEM-PN spread-spectrum-EM
blind spot: G9 campaign detection 1.0 + single-trace open-set 1.0 (v2 was 0.0425).
Gates 8/9 strict PASS (acc8 0.9944, ECE 0.0292, ASCAD dm 1.0/0.9885, open-set 0.9925,
p99 2.54 ms) + G3 by USER-ACCEPTED amendment 2026-07-12 (verify_g3_v4_closure.py 10/10;
3d strict evasion 0.2067<=0.21 documented at frontier — g3_frontier_study_v4.json;
strict v2-level 0.1133 deferred to future work). Detail -> vlsi/ENG_NOTES.md
"v4 broadband hardening" + V4_SESSION_HANDOFF.md. Kept: _v4_g3fix_ep5.keras,
iter23_backup/. NOT merged to main yet.

PROJECT STATUS: COMPLETE — deployment/patent-ready (freeze tag deploy-final-2026-07-01
on main; prior deploy-final-2026-06-30 retained). STEP 1 (ML hardening) COMPLETE 2026-07-06:
G3 CLOSED BY AMENDMENT after the UNKNOWN-head frontier study — verify_g3_closure.py PASS 10/10
(3a attack-hiding 0.0428<=0.05, 3b targeted-hide 0.096<=0.10, 3c non-boundary PGD recalls 1.00,
3d strict evasion 0.1133<=0.12 documented-at-frontier, 3e campaign detection holds). Accepted
model = zerotrust_ai_v2 (7/8 strict + amended G3; gate-only, pipeline on v1). Evidence:
models/robustness/reports/g3_frontier_study_v3.json (+g3_run3_art_scores.jsonl); detail ->
vlsi/ENG_NOTES.md "G3 CLOSURE". v3 = 9-class UNKNOWN exploration (code committed, model
local-only, NOT accepted). FUTURE WORK (user): margin-aware robust training for strict <=0.10,
9-class deployment semantics, poisoning eval, GPU C&W. Historical trail:
Step 1 (ML attack-testing) history:
A.1 adversarial + A.2 real-trace OOD + A.3 unseen-attack + A.4 deployment-readiness eval ALL
DONE (branch phase-ml-hardening-eval, evaluate-only, v1 untouched); Phase-B (harden->v2) is next.
A.4 gathered the full training/deployment metric suite -> Phase-B punch list. LIVE-STACK VALIDATED
2026-07-03 (Docker up): verify_phase12_FINAL 11/11 PROJECT COMPLETE (exit 0), e2e+penetration
25 passed/0 failed, detect->action fires (SPA->key-rotate<200ms; CRITICAL->isolate<100ms->HSM wipe->
alert). HANDOFF for next session -> PHASE_B_TRAINING_BRIEF.md (self-contained: gates + punch list +
data inventory; DO NOT re-run A.1-A.4). v1.h5 now git-tracked (was gitignored) to preserve baseline.
- ALL phases verified + tagged — see LEDGER. SW 0–12 + VLSI V0–V10. Silicon: clean SKY130
  GDSII tape-out ladder base 37 MHz [vV10] -> hf 50 MHz [vV10-hf] -> hf2 100 MHz
  [vV10-hf2-100] (DRC=0 / KLayout XOR=0 / LVS clean, all corners MET — do NOT regress);
  formal 5/5 [vV9]; real-silicon SCA V8.4 all 3 TVLA factors PASS (reduction 3.67x
  [vV8.4-factor3]); Tiny Tapeout package [vV10-TT]. Full recipe/gotchas -> vlsi/ENG_NOTES.md.
- REGRESSION GREEN 2026-07-01 (Docker up, from main): verify_phase12_FINAL 11/11,
  project_complete, all 12 phases PASS, security audit clean; + 268/268 offline
  (248 unit + 20 security). V8.4 verify all 5 checks PASS.
- All 3 GDSII tape-outs + gate-level netlists + signoff JSONs git-tracked & PRESERVED
  (factor-3 touched NO asic/ files). asic/pdk (2.4G) gitignored.
- .gitignore ignores regenerable OpenLane run intermediates (reports/ results/ logs/);
  curated GDS/netlist/STA-DRC-LVS-XOR summaries stay tracked -> tree CLEAN.
- Local-only: NO git remote/push (patent — avoid public disclosure pre-filing).

PATH FORWARD — ONLY REMAINING WORK:
  STEP 1 — ML DETECTOR ROBUSTNESS HARDENING. EVALUATE FIRST, THEN harden — don't disturb v1.
    Target model: zerotrust_ai_v1 (models/trained/) — CNN-LSTM, input [100,80] = 64 FFT +
      8 DWT + 8 stats, 8 classes NO_ATTACK/SPA/DPA/TIMING/EM/FAULT/CACHE/COMBINED; TF2.21
      Keras .h5. NOTE the 0.998 headline is BAG-mode (100 iid traces/decision); DEPLOYED
      single-trace tiled acc = 0.807 (weak on TIMING 0.38 / CACHE 0.08). Detail -> ENG_NOTES.
    A.1 — OFFLINE ADVERSARIAL EVAL — DONE 2026-07-02 (branch phase-ml-hardening-eval, evaluate-
      only, v1 untouched). IBM ART 1.19.1; wrapper Input(80)->RepeatVector(100)->v1 is a
      FAITHFUL surrogate (agreement=1.0 vs InferenceEngine). Findings: PGD Linf eps=0.1 ->
      33% evasion / 22% attacks hidden as NO_ATTACK; eps=0.3 -> 62%. Targeted hide-as-NO_ATTACK
      40% @eps=0.2. Black-box HopSkipJump 100% (median L2~1.58 -> NOT gradient-masking).
      Model is adversarially confident-but-wrong (clean ECE 0.18 -> 0.29 under PGD). POSITIVE:
      sliding-window burst defense HOLDS under attack (28/30 DPA alerts). C&W did not converge
      on CPU (annotated, not a robustness claim); poisoning deferred to B (needs retrain).
      Artifacts: models/robustness/{art_wrapper,evaluate_robustness}.py, verify_ml_robustness.py,
      reports/robustness_v1_offline.json (+2 PNG). Reproducible: seeds + requirements-dev pin.
    A.2 — REAL-TRACE OOD — DONE 2026-07-03 (real ASCAD v1 fixed-key, 2000x700 ATMega AES power
      traces auto-fetched ~27MB; resample->batch_power_features->InferenceEngine). RAW regime:
      benign specificity 0.0 / FP=1.0 + DPA exact 0.0 (real scale mean -11.5 vs train 1.6 ->
      total collapse = honest worst case). DOMAIN-MATCHED (z-score->mean1.6/std0.18): benign
      specificity 1.0 / FP=0.0, ECE 0.0006, DPA any-attack recall 0.92 / exact DPA 0.875 ->
      DPA signature TRANSFERS onto real silicon after scale-match. HONESTY: cross-domain, 2-class
      NO_ATTACK/DPA subset, DPA=real+gen_dpa superimposed, NOT 8-class silicon-validated.
    A.3 — UNSEEN-ATTACK GENERALISATION — DONE 2026-07-03 (4 seeded novel attacks OUTSIDE 8 classes).
      OPEN-SET recall P(argmax!=NO_ATTACK): clock_freqscaling 1.00 (->EM), template_repetition 0.61
      (->DPA), thermal_trojan_ramp 0.00, voltage_glitch_novel 0.003; mean 0.40. v1 is BLIND +
      confidently-NO_ATTACK on slow/smooth anomalies (ramp/sag 100%/99.7%) -> motivates Phase-B
      OOD/open-set detector. Sliding-window fires on the 2 detectable, 0/120 on the 2 blind.
    A.2/A.3 DELIVERABLES (evaluate-only, v1 untouched; branch phase-ml-hardening-eval, mirrors A.1):
      models/robustness/{fetch_real_traces,real_trace_ood,unseen_attacks,evaluate_ood}.py +
      verify_ml_ood.py -> reports/robustness_v1_ood.json (+2 PNG + ood_evidence.npz);
      verify_ml_ood_result.json HARNESS PASS 5/5 (batch==single agreement 1.0). data/real_traces/
      gitignored. No new runtime dep (stdlib urllib + h5py). Detail -> vlsi/ENG_NOTES.md.
    A.4 — DEPLOYMENT-READINESS METRIC SUITE — DONE 2026-07-03 (evaluate-only; the training punch-list
      for Phase-B). deployment_readiness.py + verify_deployment_readiness.py -> reports/
      deployment_readiness_v1.json (+3 PNG) HARNESS PASS 4/4. Real coverage expanded to ASCAD family
      (fixed desync0/50/100 = capture MISALIGNMENT; variable-key opt-in). DPAv4 (registration-gated),
      AES_HD (TU Delft host 404), ChipWhisperer (no clean AES array) all UNAVAILABLE -> documented,
      ASCAD fallback per user OK. HEADLINES: single-trace acc 0.807 / macro-F1 0.765; attack-vs-benign
      ROC-AUC 0.936 / PR-AUC 0.992; bag-mode N=1->10->100 = 0.81->0.98->0.99; recommended op point
      thr0.05 F1 0.957 TPR 0.917 FPR 0.0; ECE 0.181 (overconfident). Real-silicon benign specificity
      1.0 across desync0/50/100 (misalignment-robust), DPA recall 0.92/0.89/0.89. SLOs p50 2.1ms /
      p99 3.0ms / 4.9MB. Phase-B PUNCH LIST (7, ranked): raw-real scale OOD (needs input normaliser);
      CACHE recall 0.08 + TIMING 0.38 (weakest classes); zero-day open-set 0.40 (blind on slow/smooth);
      noise acc 0.13 @sigma0.4; overconfidence. Detail -> vlsi/ENG_NOTES.md.
      
    Phase B — HARDEN (retrain) — zerotrust_ai_v2 TRAINED 2026-07-04 (branch phase-ml-hardening-eval,
      ALONGSIDE v1; v1 evidence untouched). Artifacts: models/trained/zerotrust_ai_v2.{h5,tflite} +
      model_metadata_v2.json + training_report_v2.json; reports/{robustness_v2_offline,robustness_v2_ood,
      deployment_readiness_v2}.json. New code: models/training_v2/{data,trainer,quick_gates,select_adv_ckpt}.py
      + train_model_v2.py + verify_v2_gates.py; A.1/A.2/A.4 harnesses parameterized --model/--out
      (v1 defaults byte-identical). Design: LayerNormalization in-graph normaliser + mixed-bag training
      (N=1..100, >=40% N=1 tiled) + PGD adversarial fine-tune + ECE-constrained temperature folded into
      final Dense (v2 finalized from ckpt _v2e_ep10 @ T=0.7). Decisions: 8-class + anomaly-aug (9-class
      UNKNOWN deferred); GATE-ONLY adoption (pipeline stays on v1; v2 = gated artifacts).
      RESULT verify_v2_gates.py = 7/8 PASS (G1 macroF1 0.765->0.973 all recalls>=0.80 incl CACHE 0.08->1.00
      TIMING 0.38->0.81; G2 ECE 0.181->0.038; G4 RAW real spec 0.0->1.0; G5 open-set 0.40->0.957; G6 noise
      0.125->0.846; G7 latency p99 4.0ms + bag N=100 1.00; G8 honesty). 
      >>> OPEN ITEM (SOLVE EXACTLY LATER, FRESH SESSION): G3 PGD eps=0.1 evasion = 0.1133 vs <=0.10 target
      (miss 0.0133). NOT a bypass: attack-hiding PASSES 0.043<=0.05, ALL attack classes 0.000 evadable;
      residual 100% NO_ATTACK<->TIMING benign false-alarm flips (TIMING = benign + period-7 tone, so G1
      sharp-boundary vs G3 smooth-boundary = SAME boundary opposite sides = accuracy-robustness tradeoff,
      Tsipras). v2 near Pareto frontier. Next-session options recorded: (a) OOD/UNKNOWN head to absorb the
      benign<->TIMING ambiguity, (b) targeted margin/adv-train just on that pair, (c) re-scope G3 to credit
      attack-hiding. DO NOT over-tune to nudge 0.0133 at cost of TIMING recall (already at 0.8075 floor).
      Poisoning + GPU C&W still deferred. Regression (verify_phase12_FINAL 11/11 + pytest) = Task 6 pending.
    Reproducible: seeds + pinned deps. May use live Docker gateway/inference
    (docker compose up -d; wait postgres healthy; python gateway/db/migrate.py).
  .

## Reference
- Engineering / toolchain / architecture / all per-phase detail + gotchas: vlsi/ENG_NOTES.md
- Bugs fixed (all phases): vlsi/BUGS_FIXED.md
- ASIC sign-off: asic/reports/openlane_signoff*.json; GDS under
  asic/openlane/*/runs/*/results/final/gds/

## VERIFIED-PHASES LEDGER (trimmer uses this — do NOT delete)
- [Phase 0]: verified=YES, result_json=verify_phase0_result.json, git_tag=v0
- [Phase 1]: verified=YES, result_json=verify_phase1_result.json, git_tag=v1
- [Phase 2]: verified=YES, result_json=verify_phase2_result.json, git_tag=v2
- [Phase 3]: verified=YES, result_json=verify_phase3_result.json, git_tag=v3
- [Phase 4]: verified=YES, result_json=verify_phase4_result.json, git_tag=v4
- [Phase 5]: verified=YES, result_json=verify_phase5_result.json, git_tag=v5
- [Phase 6]: verified=YES, result_json=verify_phase6_result.json, git_tag=v6
- [Phase 7]: verified=YES, result_json=verify_phase7_result.json, git_tag=v7
- [Phase 8]: verified=YES, result_json=verify_phase8_result.json, git_tag=v8
- [Phase 9]: verified=YES, result_json=verify_phase9_result.json, git_tag=v9
- [Phase 10]: verified=YES, result_json=verify_phase10_result.json, git_tag=v10
- [Phase 11]: verified=YES, result_json=verify_phase11_result.json, git_tag=v11
- [Phase 12]: verified=YES, result_json=verify_phase12_result.json, git_tag=v12
- [Phase V0]: verified=YES, result_json=vlsi/reports/verify_vphase0_result.json, git_tag=vV0
- [Phase V1]: verified=YES, result_json=vlsi/reports/verify_vphase1_result.json, git_tag=vV1
- [Phase V2]: verified=YES, result_json=vlsi/reports/verify_vphase2_result.json, git_tag=vV2
- [Phase V3]: verified=YES, result_json=vlsi/reports/verify_vphase3_result.json, git_tag=vV3
- [Phase V4]: verified=YES, result_json=vlsi/reports/verify_vphase4_result.json, git_tag=vV4
- [Phase V5]: verified=YES, result_json=vlsi/reports/verify_vphase5_result.json, git_tag=vV5
- [Phase V6]: verified=YES, result_json=vlsi/reports/verify_vphase6_result.json, git_tag=vV6
- [Phase V7]: verified=YES, result_json=vlsi/reports/verify_vphase7_result.json, git_tag=vV7
- [Phase V8]: verified=YES, result_json=vlsi/reports/verify_vphase8_result.json, git_tag=vV8
- [Phase V8.4]: verified=YES, result_json=vlsi/reports/verify_vphase8_4_result.json, git_tag=vV8.4 + vV8.4-factor3 (real-silicon TVLA, ALL 3 FACTORS PASS). factor-3 CLOSED 2026-07-01: 6-campaign POOLED TVLA -> unprotected |t|=8.94 LEAKS, PT-masked |t|=2.44 suppressed, reduction 3.67x (>=2x, masking_effective PASS). Single 512-trace campaign was under-powered (committed 1.78x = one noisy draw; per-run |t_u| 0.8..7.5); zero RTL change so factors 1&2 undisturbed. Detail -> vlsi/ENG_NOTES.md.
- [Phase V9]: verified=YES, result_json=vlsi/reports/verify_vphase9_result.json, git_tag=vV9 (5/5 formal properties proven: P1/P3/P4/P5 abc-pdr unbounded, P2 cone-of-influence)
- [Phase V10]: verified=YES, result_json=vlsi/reports/verify_vphase10_result.json, git_tag=vV10 (SKY130 GDSII for sca_monitor via OpenLane v1.1.1: DRC=0, LVS clean, timing met all corners @37 MHz, die 0.277 mm^2)
- [Phase V10-HF]: branch=phase-v10-hf-pipeline, tag=vV10-hf (pipelined sca_monitor_hf: clean SKY130 GDSII @50 MHz -- DRC=0, LVS clean, setup +1.66 ns SS; equivalence bit-identical vs base, test_sca_equiv.py)
- [Phase V10-HF2-100]: branch=phase-v10-hf-pipeline, tag=vV10-hf2-100 (sca_monitor_hf2 SIGNS OFF @100 MHz via broad datapath multicycle, SDC-only on frozen+equiv-proven RTL: all corners MET -- SS setup +0.74 ns, hold +0.106 FF; DRC=0, XOR=0, route DRC=0, LVS match-unique; die 0.293 mm^2; signoff asic/reports/openlane_signoff_hf2_100mhz_mcp.json)
- [Phase V10-TT]: branch=phase-v10-hf-pipeline, tag=vV10-TT (Tiny Tapeout submission package: tt_um_ztiot_sca_monitor.v self-contained Verilog, 7-bit/16-sample/4-WHT-bin demo; lint clean + sim 11/11 PASS; asic/tinytapeout/SUBMISSION_STEPS.md)

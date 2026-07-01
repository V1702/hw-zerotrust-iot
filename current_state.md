# CURRENT STATE — Hardware Zero-Trust IoT
# (short: state only. Detail -> git log + vlsi/ENG_NOTES.md.
#  Bugs -> vlsi/BUGS_FIXED.md. Verified phases -> LEDGER below.)

PROJECT STATUS: COMPLETE — deployment/patent-ready (freeze tag deploy-final-2026-07-01
on main; prior deploy-final-2026-06-30 retained). ONLY Step 1 (ML attack-testing) remains.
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
  STEP 1 — AGGRESSIVE REAL-WORLD ATTACK TESTING of the CNN-LSTM detector.
    Goal: stress the model beyond the existing 20 red-team penetration tests
    (tests/security/test_penetration.py). Scope to define at kickoff:
      (a) real / externally-sourced power traces (vs the physics-synthetic dataset) —
          honesty bar: label real-vs-synth; do NOT imply silicon-validated accuracy;
      (b) adversarial / evasion inputs (perturbed traces, gradient or transfer attacks,
          label-flip / poisoning, out-of-distribution attack types);
      (c) robustness metrics: per-class detection under attack, false-negative rate,
          confidence calibration, burst-detection holding. Reproducible (seeds, pinned deps).
    Likely uses the live Docker gateway/inference path (docker compose up -d; wait postgres
    healthy; python gateway/db/migrate.py). NEW work on a FRESH branch; must NOT regress
    verify_phase12_FINAL (11/11) or any tag.
  STEP 2 — V8.4 factor-3 — DONE 2026-07-01 (see LEDGER + vV8.4-factor3 + ENG_NOTES).
  OPTIONAL outward steps (user-initiated, NOT auto): push to PRIVATE remote (none configured;
    avoid PUBLIC push pre-patent-filing); Tiny Tapeout fork/submit — fork the TT template,
    rename module to tt_um_<github_username>_sca_monitor, submit at app.tinytapeout.com when a
    shuttle opens (asic/tinytapeout/SUBMISSION_STEPS.md).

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

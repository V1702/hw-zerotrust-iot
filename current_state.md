# CURRENT STATE — Hardware Zero-Trust IoT
# (short: state only. Detail → git log + vlsi/ENG_NOTES.md.
#  Bugs → vlsi/BUGS_FIXED.md. Verified phases → LEDGER below.)

Completed:
- [Phase V8 — Power analysis + SCA correlation] — verify PASS (overall_status
  PASS) — key metrics: unmasked_dynamic=116mW, masked_dynamic=377mW (V8.1);
  TVLA max|t| unmasked=125.2 LEAKS vs masked=1.58 (<4.5 null) → 79x reduction
  (V8.2, from REAL RTL sim); HW-feature AI accuracy=99.9% (V8.3); real-FPGA
  capture=WARN (no board). NOTE: V8.2 leakage traces now come from REAL Verilator
  RTL sim (make sim-power; Docker re-enabled). sca/model_vs_real.py proves
  aes_rt_model is bit-exact vs the RTL across all 4000 encryptions (every cycle,
  both cores). xsim still broken; power = real Vivado report_power. Detail →
  vlsi/ENG_NOTES.md. git_tag=vV8 (model TVLA), vV8-realsim (this upgrade).
- Earlier phases — SW 0–12, VLSI V0–V7 — see LEDGER.

Current progress:
- V8 done: sca/ scripts (aes_rt_model, tvla, gen_activity, hw_feature_model,
  hw_ai_crosscheck, power_merge) + tb/power/tb_aes_power.sv (xsim-ready, unused
  here) + per-core power.tcl (one Vivado process/core; create_clock 35.84ns or
  power explodes) wired into `make power-vivado`. Reports: power_compare.json,
  tvla_proxy.json, hw_ai_crosscheck.json, verify_vphase8_result.json.

Next step:
- Phase V9 — load the V9 spec (next VLSI phase: likely ASIC/DFT or final patent-
  evidence packaging). First action: read the V9 task block, then build on V8
  artifacts (power_compare/tvla_proxy/hw_ai_crosscheck) + post_route.dcp.
  Strongest open item to close when a board exists: V8.4 real-FPGA SCA capture
  (procedure in vlsi/sca/V8_4_fpga_capture_procedure.md).

## Reference
- Engineering / toolchain / architecture notes: vlsi/ENG_NOTES.md
- Bugs fixed (all phases): vlsi/BUGS_FIXED.md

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

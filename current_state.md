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

=== PHASE V8.4 — REAL FPGA SCA CAPTURE (IN PROGRESS, board now available) ===
BOARD: Nexys A7-50T = xc7a50t-1csg324 (NOT the 100T the docs assumed; confirmed
  by JTAG IDCODE). Same csg324 pinout. clk=E3(100MHz), rst=C12(CPU_RESETN, act-low),
  BTNU=M18, LEDs H17/K15/J13/N14. Vivado F:/2025.2/Vivado/bin/vivado.bat (native Win).

DONE & VERIFIED ON REAL SILICON:
- v84_fpga_top runs on the board: 1x aes256_core(unmasked) + 2 LFSRs (PT + mask)
  + power_proxy_sensor(SIM_MODE=0 RO) + on-chip ILA. Campaign on BTNU press:
  phase0=unprotected, phase1=PT-masked (PT^random mask); 512 fixed + 512 random
  per phase = 2048 strobes (1/encryption). Synth/P&R/timing-closed @ 25 MHz
  (clk_25m = 100MHz/4 via BUFG on div_cnt[1]; AES crit path ~39.5ns so ~25MHz is
  ~Fmax — CANNOT run at 100MHz). WNS+, WHS+.
- AES-256 PROVEN CORRECT ON SILICON: captured ct_xor(byte-XOR of ciphertext)=0xb9
  (185) for the fixed NIST vector (key=000102..1f, PT=00112233..ff) = byte-XOR of
  FIPS-197 KAT ct 8ea2b7ca516745bfeafc49904b496089. Random group = 228 distinct ct.
- Capture pipeline works end-to-end: ILA (mark_debug taps dbg_sample/phase/group/
  ctxor/strobe) -> JTAG -> reports/v84_ila_capture.csv -> ila_csv_to_json.py ->
  hw_sim/fpga_sca_traces.json -> sca/v84_analysis.py (TVLA).

THE BLOCKER (why redesign): power_proxy_sensor FPGA mode (g_fpga, SIM_MODE=0) reads
  CONSTANT 1017 for ALL 2047 samples -> TVLA = NaN. ROOT CAUSE: it counts
  |(ro_out^ro_prev)| per system cycle over an 8-cycle window (edge_cnt 0..8),
  sample=RO_NOMINAL(1024)-edge_cnt. 16 free ROs sampled @25MHz saturate edge_cnt
  (~7 const) -> detects "did any RO change", NOT RO frequency. Zero power sensitivity.

NEXT STEP (new session): REDESIGN power_proxy_sensor.sv FPGA mode to actually
  resolve supply droop. Recommended: TDC carry-chain (CARRY4) delay-line sensor
  (most sensitive to fast transients) OR RO-frequency counter (RO clocks a counter
  over a long gate window, CDC-synced). Output a multi-bit sample with real
  resolution. Then rebuild (v84_synth -> v84_ila_impl -> v84_ila_capture), press
  BTNU, re-run TVLA. Target: unprotected |t|>4.5, PT-masked suppressed. Caveat: a
  single small AES core's droop may need a TDC + many more traces (thousands);
  honesty bar — never fabricate, label real vs sim.

DO-NOT-REPEAT (hard-won this session):
- UART IS DEAD on this host: FT2232 Channel B (COM3 = serial ...F2B) passes 0 bytes
  BOTH directions (verified: 2 host stacks, USB replug, sw re-enum, transparent
  pin-loopback all failed; JTAG Channel A works perfectly). Pins C4(FPGA-TX)/
  D4(FPGA-RX) are correct; the FTDI UART just won't move data here. USE JTAG/ILA
  for ALL data off the board. Do not retry UART.
- ILA gotchas: ALL_PROBE_SAME_MU_CNT must be 2-16 (not 1). CONTROL.TRIGGER_MODE is
  read-only (don't set). dbg_hub C_CLK_INPUT_FREQ_HZ=25000000 MUST be set BEFORE
  implement_debug_core (setting it AFTER dirties the core -> place_design fails);
  wrong hub freq -> "No trigger mark/readback corrupted". Lowering JTAG TCK alone
  did NOT fix readback — the hub-freq param did. mark_debug net names survive synth.
- AES is large/slow: unmasked aes256_core synth ~4 min, ILA impl ~5 min; masked
  core w/ SECURE_SBOX=1 = 173k LUTs (won't fit) so v84 uses unmasked core + input
  masking to demo the sensor's discrimination, not full S-box masking.

KEY FILES (read ONLY these for the redesign): vlsi/rtl/sca_monitor/power_proxy_sensor.sv
  (THE file to change — g_fpga block); vlsi/rtl/top/v84_fpga_top.sv (instance +
  campaign FSM + ILA taps); vlsi/constraints/nexys_a7_v84.xdc; vlsi/syn/vivado/
  {v84_synth,v84_ila_impl,v84_ila_capture}.tcl; vlsi/capture/ila_csv_to_json.py;
  vlsi/sca/v84_analysis.py; vlsi/verify_vphase8_4.py.

Deferred: Phase V9 (ASIC/DFT or patent packaging) — after V8.4 silicon leakage.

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

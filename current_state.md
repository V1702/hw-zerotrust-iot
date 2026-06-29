# CURRENT STATE — Hardware Zero-Trust IoT
# (short: state only. Detail -> git log + vlsi/ENG_NOTES.md.
#  Bugs -> vlsi/BUGS_FIXED.md. Verified phases -> LEDGER below.)

Completed:
- [Phase V10 — ASIC RTL-to-GDSII (OpenLane/SKY130)] — verify PASS
  (overall_status PASS) — FIRST SILICON-READY GDSII of the patent-core block:
    Block: sca_monitor (power_proxy_sensor SIM_MODE=1 synthesizable model +
       timing_counter + feature_extractor_hw + AXI4-Lite). Fully synchronous,
       no comb loops; the real RO analog front-end (SIM_MODE=0) stays on FPGA
       (V8.4) and is NOT in this std-cell tape-out.
    Flow: OpenLane v1.1.1 + sky130A + sky130_fd_sc_hd, headless via Docker
       (efabless/openlane:latest). PDK fetched by volare @open_pdks
       bdc9412b... into asic/pdk (gitignored, 2.4G).
    Sign-off (asic/reports/openlane_signoff.json): magic DRC=0, KLayout DRC=0,
       LVS clean (0 errors), GDS streamed (Magic/KLayout XOR identical),
       die 0.277 mm^2 (~34k cells/mm^2). Timing MET across SS/TT/FF @ 37 MHz
       (27 ns): setup +0.73 ns SS / +1.03 ns TT, hold +1.31 ns FF.
       Antenna 1 net + 1 pin (residual, non-gating).
  RESUME / deferred: 50 MHz misses SS by 4.4 ns, 40 MHz by ~0.8 ns (knee
    ~38.7 MHz) — the single-cycle feature_extractor_hw multiplier cone
    (mean*mean / sample*sample + variance + WHT fold) is the wall. Reaching
    50/100 MHz needs RTL PIPELINING of that cone (user wants it, deferred to
    end-of-project; requires re-sim vs V5/V8 to prove no regression).
  Gotchas: Windows bind-mount breaks magic's rename at gds_ptrs -> run the
    flow on a container-native docker volume (ol_run_v10) then copy a curated
    subset back. -DSIM_MODE has no effect (param, not macro); rely on the
    generate default / yosys -chparam. DELAY synth strategy was WORSE than
    AREA here (-3.7 vs -3.08 ns @50MHz) and bigger — use AREA.
- [Phase V8.4 — Real-silicon SCA] — verify PASS (baseline commit 9f9e142, tag
  vV8.4): factor1 unprotected |t|=5.83 LEAKS (PASS), factor2 PT-masked |t|=3.27
  suppressed (PASS), factor3 reduction=1.78x (WARN, <2x — input masking only).
  RESUME: only factor-3 (1.78x -> >=2x) is open; factors 1&2 pass on thresholds
  and must NOT be disturbed. WIP sensor rework that regressed factor1
  (13.27x-but-FAIL, unprotected |t|=0.652) is parked in `git stash` (stash@{0}).
  Sensor recipe + ILA/UART gotchas -> vlsi/ENG_NOTES.md.
- Earlier phases — SW 0–12, VLSI V0–V9 — see LEDGER.

Current progress:
- V10 base finished: clean SKY130 GDSII for sca_monitor at 37 MHz
  (DRC/LVS/timing all PASS), committed + tagged vV10 on phase-v10-asic-gdsii.
- V10-HF (branch phase-v10-hf-pipeline): pipelined the feature-compute cone in
  a SEPARATE block (feature_extractor_hw_pipe + sca_monitor_hf, base files
  untouched). Equivalence PROVEN by the SCA cocotb tb (identical feature
  values; only feature_valid is later). New clean tape-out point @ 50 MHz
  (DRC=0, LVS clean, setup +1.66 ns SS). 100 MHz attempted -> does NOT close
  (Fmax ~55-59 MHz); kept as a documented future goal (see roadmap at bottom).
- V10-HF2 (same branch): DEEP-pipelined block for the 100 MHz roadmap, in NEW
  files (feature_extractor_hw_pipe2 + sca_monitor_hf2; hf/base untouched). Splits
  BOTH single-cycle 16x16 multiplies (sample*sample, mean*mean) into 16x8 partial
  +combine sub-stages, +1 last_seen->c1 align, C3 var-subtract registered.
  EQUIVALENCE proven BIT-IDENTICAL: new phase-decoupled tb test_sca_equiv.py
  drives identical deterministic stimulus and compares feature vectors in
  emission order -> base == hf == hf2, 0 word-diffs over 12 windows x 16 feats
  (the old separability test couples stimulus phase to capture latency, so its
  273-vs-323 gap was a tb artifact, NOT a bug). sv2v flat netlist + OpenLane
  config (CLOCK_PERIOD 10) staged at asic/openlane/sca_monitor_hf2/. P&R @100 MHz
  is the next step (NOT yet run).

Next step:
- Phase V11 — await user prompt (user supplies the V11 spec at session start).
- Deferred A: TRUE 100 MHz — RTL DONE (sca_monitor_hf2, multipliers pipelined,
  equivalence bit-identical). REMAINING: run OpenLane @10 ns on a docker volume
  (config staged at asic/openlane/sca_monitor_hf2/, flat netlist regenerated);
  if SS setup<0, split the next wall (48-bit acc_sumsq add -> carry-save, or
  finer 8x8 multiply). See "100 MHz ROADMAP" at the bottom of this file.
- Deferred B: V8.4 factor-3 (1.78x reduction -> >=2x). ONLY factor 3; do NOT
  regress factors 1 & 2. WIP is in stash@{0}.

## Reference
- Engineering / toolchain / architecture notes: vlsi/ENG_NOTES.md
- Bugs fixed (all phases): vlsi/BUGS_FIXED.md
- ASIC sign-off: asic/reports/openlane_signoff.json; GDS under
  asic/openlane/sca_monitor/runs/v10_37mhz/results/final/gds/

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
- [Phase V8.4]: verified=YES, result_json=vlsi/reports/verify_vphase8_4_result.json, git_tag=vV8.4 (real-silicon TVLA: unprotected |t|=5.83 LEAKS, PT-masked |t|=3.27 suppressed; reduction 1.78x WARN)
- [Phase V9]: verified=YES, result_json=vlsi/reports/verify_vphase9_result.json, git_tag=vV9 (5/5 formal properties proven: P1/P3/P4/P5 abc-pdr unbounded, P2 cone-of-influence)
- [Phase V10]: verified=YES, result_json=vlsi/reports/verify_vphase10_result.json, git_tag=vV10 (SKY130 GDSII for sca_monitor via OpenLane v1.1.1: DRC=0, LVS clean, timing met all corners @37 MHz, die 0.277 mm^2)
- [Phase V10-HF]: branch=phase-v10-hf-pipeline, tag=vV10-hf (pipelined sca_monitor_hf: clean SKY130 GDSII @50 MHz -- DRC=0, LVS clean, setup +1.66 ns SS; 100 MHz attempted, Fmax ~55-59 MHz, documented roadmap below)

# =====================================================================
# 100 MHz ROADMAP — high-frequency SCA monitor (SKY130 / 130 nm)
# =====================================================================
# CONTEXT: the design is on the SkyWater SKY130A 130 nm CMOS PDK
# (sky130_fd_sc_hd standard cells). 130 nm gates are slow at the SS corner,
# which sets the timing ceiling below.
#
# WHAT EXISTS NOW (all on branch phase-v10-hf-pipeline; base files untouched):
#   * vlsi/rtl/sca_monitor/feature_extractor_hw_pipe.sv — feature extractor
#     with the feature-compute cone split into registered stages:
#       per-sample: S0 squares (16x16 -> sq_q),  S0+1 folds sq into acc_sumsq;
#       per-window: C1 mean/ex2  ->  C2 mean*mean (16x16)  ->  C3 var/clamp/
#                   assemble + latch feat_reg + feature_valid.
#   * vlsi/rtl/sca_monitor/sca_monitor_hf.sv — top wrapper using the pipe block.
#   * vlsi/tb/sca_monitor/Makefile.hf — runs the EXISTING test_sca_monitor.py
#     against sca_monitor_hf. PASS: feature values bit-identical to the base
#     block (only feature[5] timing_last differs by a few cycles under the
#     jittered attack pattern, a window-alignment artifact; separability 323
#     vs 323, identical stability) -> functional equivalence proven.
#
# RESULTS (OpenLane v1.1.1, AREA strategy, util 35%, all-corner multi-corner STA):
#   base sca_monitor   : Fmax ~37 MHz (single-cycle compute cone)  [tag vV10]
#   sca_monitor_hf @50  : CLEAN  setup +1.66 ns SS / +1.83 TT, DRC=0, LVS clean
#                         -> asic/reports/openlane_signoff_hf_50mhz.json (TAPE-OUT)
#   sca_monitor_hf @16ns: SS -1.07 ns (knee ~59 MHz)   [characterisation only]
#   sca_monitor_hf @18ns: SS -0.34 ns (knee ~55 MHz)   [characterisation only]
#   sca_monitor_hf @100 : FAILS  setup -5.86 ns SS, Fmax ~64 MHz (global-route
#                         estimate; real signoff knee ~55-59 MHz), DRC=0/LVS clean
#                         -> asic/reports/openlane_signoff_hf_100mhz.json (DATAPOINT)
#   => margined clean Fmax of THIS pipeline is ~52-53 MHz; 50 MHz is the
#      recommended clean operating point.
#
# THE 100 MHz WALL (from the SS-corner STA, hf_100mhz run):
#   Critical path STARTS at u_feat.sample[1] and runs ~50 cells (XNOR2/AOI/
#   a31o/a21o partial-product + final adder) — i.e. the SINGLE-CYCLE 16x16
#   MULTIPLY (sample*sample -> sq_q; the same applies to mean*mean in C2).
#   A one-cycle 16x16 multiply is ~15 ns at the SS corner on 130 nm -> fits
#   20 ns (50 MHz) but not 10 ns (100 MHz).
#
# WHAT IS NEEDED TO REACH 100 MHz (next session, do on this branch):
#   1. PIPELINE EACH 16x16 MULTIPLY INTO >=2 SUB-STAGES. Decompose a*b as
#        (a*b_hi)<<8 + a*b_lo  (two 16x8 partials registered in stage M1,
#        summed in stage M2). Apply to BOTH sample*sample and mean*mean.
#        Throughput is safe: samples arrive every SENSOR_WINDOW(=8) clocks and
#        a feature vector is produced once per 256 clocks, so extra latency is
#        free. (Carefully re-align the last-sample -> compute trigger: the last
#        square now folds into acc_sumsq one extra cycle later.)
#   2. RE-CHECK THE NEXT WALLS once the multiplies are split: the 48-bit
#        acc_sumsq adder and the C3 path (var = ex2 - meansq; clamp; >>VAR_SHIFT)
#        may become critical at 10 ns SS — split them with a register if so.
#   3. RE-PROVE EQUIVALENCE: re-run `make -f Makefile.hf` (must still PASS) —
#        feature VALUES must stay identical; only added latency is allowed.
#   4. RE-RUN the flow at 10 ns (sed CLOCK_PERIOD 20->10 on the hf config) on a
#        container-native docker volume; confirm setup>=0 across SS/TT/FF.
#   GOTCHAS (already learned this phase):
#     - Run OpenLane on a docker VOLUME, never the Windows bind mount (magic
#       gds_ptrs rename = "permission denied" on the bind mount).
#     - Do NOT run two OpenLane flows concurrently: two magic processes DEADLOCK
#       at step 42 (spice export). Run sequentially (docker run -d + docker wait).
#     - verilator treats WIDTHTRUNC as error -> use explicit size casts (16'(...))
#       on intentional truncations.
#     - AREA synth strategy beats DELAY for this datapath (smaller AND faster).

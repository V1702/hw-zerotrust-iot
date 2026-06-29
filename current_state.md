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
  each single-cycle 16x16 SQUARE (sample^2 and mean^2) into registered partial
  sub-products + combine, +1 last_seen->c1 align, C3 var-subtract registered.
  EQUIVALENCE proven BIT-IDENTICAL: new phase-decoupled tb test_sca_equiv.py
  drives identical deterministic stimulus and compares feature vectors in
  emission order -> base == hf == hf2, 0 word-diffs over 12 windows x 16 feats
  (the old separability test couples stimulus phase to capture latency, so its
  273-vs-323 gap was a tb artifact, NOT a bug).
  P&R @100 MHz RAN (OpenLane, docker volume) -> does NOT close, but DRC=0 / XOR=0
  / LVS clean / route DRC=0 every time. Fmax progression of the multiply-split
  experiment: 16x16 single-cycle ~64 -> 2x 16x8 partials ~65.6 -> 3x 8x8 sub-
  products ~68.8 MHz (asic/reports/openlane_signoff_hf2_100mhz.json). CURRENT
  RTL = the 8x8 version. KEY RESULT: after 8x8, the SOLE remaining SS violator
  (-4.69 ns @10ns) is the per-sample 8x8 square multiply itself (~14.5 ns SS);
  EVERY other path (48-bit acc_sumsq accumulate, 8x WHT adds, combine, variance)
  already MEETS 10 ns. Splitting smaller (4x4) hits diminishing returns. DECIDED
  (user): next session do the MULTICYCLE-MULTIPLY approach (give the square 2
  clocks) -- detailed recipe in the "100 MHz ROADMAP" at the bottom.

Next step:
- Phase V11 — await user prompt (user supplies the V11 spec at session start).
- Deferred A: TRUE 100 MHz — multiply-split approach PLATEAUED at Fmax ~68.8 MHz
  (8x8 sub-products; sole wall = the per-sample square multiply, ~14.5 ns SS).
  NEXT SESSION (user-approved): MULTICYCLE-MULTIPLY — give the square a 2-clock
  budget via held operand + delayed-enable capture + a custom set_multicycle_path
  SDC, exploiting the 8:1 sample throughput margin. Step-by-step recipe in the
  "100 MHz ROADMAP" at the bottom of this file. DO this on sca_monitor_hf2 (the
  8x8 RTL + signoff JSON are committed as the characterised datapoint).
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
# CONTEXT: SkyWater SKY130A 130 nm (sky130_fd_sc_hd). 130 nm gates are slow at
# the SS corner -> that sets the ceiling. Flow: sv2v-flatten SV RTL -> OpenLane
# v1.1.1 (efabless/openlane:latest) on a docker VOLUME (NOT the Windows bind
# mount) -> read reports/signoff. PDK_ROOT = asic/pdk/volare/sky130/versions/
# bdc9412b3e468c102d01b7cf6337be06ec6e9c9a (contains sky130A).
#
# CLEAN TAPE-OUTS (signed off — do NOT regress):
#   base sca_monitor : 37 MHz, SS +0.73 ns  [tag vV10]
#   sca_monitor_hf   : 50 MHz, SS +1.66 ns  [tag vV10-hf]   (single-cycle mults)
#
# 100 MHz EXPERIMENT — sca_monitor_hf2 (= feature_extractor_hw_pipe2 +
#   sca_monitor_hf2). Proven BIT-IDENTICAL to base/hf by the phase-decoupled tb
#   vlsi/tb/sca_monitor/test_sca_equiv.py (`make -f Makefile.hf2 MODULE=
#   test_sca_equiv`; diff vlsi/reports/equiv_*.json -> 0 word-diffs / 12 windows
#   x 16 feats). The OLD separability test is latency-phase-coupled -> NOT a
#   valid equivalence check; use test_sca_equiv.py.
#   Multiply-split sweep (all: DRC=0, KLayout XOR=0, LVS clean, route DRC=0, hold met):
#     structure                        suggested Fmax   SS setup @10ns
#     single-cycle 16x16                 ~64.2 MHz         -5.86
#     2x registered 16x8 partials        ~65.6 MHz         -5.46
#     3x registered 8x8 sub-products     ~68.8 MHz         -4.69   <- CURRENT RTL
#       (a^2 = a_hi^2<<16 + 2*a_hi*a_lo<<8 + a_lo^2 = hh<<16 + hl<<9 + ll)
#   -> asic/reports/openlane_signoff_hf2_100mhz.json (current = 8x8 datapoint).
#
# REMAINING WALL (8x8 run, SS): the SOLE violated path launches from
#   u_feat.sample[*] into the 8x8 square sub-product register (~14.5 ns SS).
#   EVERYTHING ELSE meets 10 ns (48-bit acc_sumsq accumulate, 8x 32-bit WHT
#   adds, the combine add, mean>>/variance). On 130nm SS even an 8x8 multiply is
#   ~14.5 ns -> splitting smaller (4x4) hits diminishing returns (combine tree
#   becomes the wall). The split approach PLATEAUS ~68.8 MHz.
#
# NEXT SESSION — MULTICYCLE-MULTIPLY (user-approved). Give the per-sample square
# a 2-CLOCK (20 ns) budget while the 100 MHz / 10 ns clock governs everything
# else (already meets). A fresh sample arrives only every SENSOR_WINDOW=8 clocks
# so 2-cycle multiply latency is free. Do it on sca_monitor_hf2.
#   1. RTL (feature_extractor_hw_pipe2.sv):
#      a. Hold operand: at do_sample, sample_h <= sample (stable >=8 clk -> a
#         2-cycle path is legal). Square = COMBINATIONAL sample_h*sample_h (a
#         single 16x16 is fine now; the 8x8 split is then unnecessary).
#      b. CRUX: capture sq_q with a CLOCK-ENABLE that fires 2 cycles after
#         do_sample (do_sample -> sq_d1 -> sq_en); sq_q updates ONLY on sq_en, so
#         it never latches the not-yet-settled multiply at the +1 edge. Fold sq_q
#         into acc_sumsq the next cycle.
#      c. Push the last_seen->c1 alignment by the added latency (one more delay
#         stage than the current 8x8 pipe) so c1 fires only after the final
#         square has folded. Re-derive per the pipe2 alignment comment.
#      d. mean^2 (C2) already MEETS 10 ns -> leave as-is or also multicycle it
#         (per-window, huge margin). Simplest: one combinational 16x16 + same
#         2-cycle enable treatment, or keep 8x8.
#   2. CUSTOM SDC (new asic/openlane/sca_monitor_hf2/src/hf2.sdc): copy OpenLane
#      BASE_SDC essentials (create_clock -period 10 [get_ports clk]; input/output
#      delays; clock uncertainty) THEN add:
#         set_multicycle_path 2 -setup -from [get_cells {*sample_h*}] -to [get_cells {*sq_q*}]
#         set_multicycle_path 1 -hold  -from [get_cells {*sample_h*}] -to [get_cells {*sq_q*}]
#      FIRST grep the gl netlist for the real reg names (\u_feat.sample_h[..],
#      \u_feat.sq_q[..]) and adjust the get_cells patterns. Wire into config.json:
#      "PNR_SDC_FILE":"dir::src/hf2.sdc", "SIGNOFF_SDC_FILE":"dir::src/hf2.sdc".
#   3. RE-PROVE equivalence (test_sca_equiv -> 0 diffs) + contract test
#      (`make -f Makefile.hf2`, separability>20).
#   4. RE-FLATTEN (sv2v) -> sca_monitor_hf2_flat.v.
#   5. RE-RUN OpenLane @10 ns on the volume. CONFIRM the STA shows sample_h->sq_q
#      given ~20 ns (2-cycle) AND setup>=0 SS/TT, hold>=0 FF. If multicycle not
#      honored -> fix get_cells patterns / SDC wiring.
#   6. If closes: signoff JSON (timing_met true), update this file + ENG_NOTES,
#      commit + tag vV10-hf2-100. RISKS: get_cells name match; OpenROAD multicycle
#      in multi-corner signoff; the sq_en enable path itself becoming a new wall.
#
# REPRO COMMANDS (verified this session):
#   equiv  : docker run --rm -v "<proj>:/work" -w /work/vlsi/tb/sca_monitor \
#              ztiot-vlsi:v0 make -f Makefile.hf2 MODULE=test_sca_equiv
#   flatten: docker run --rm -v "<proj>:/work" -w /work ztiot-vlsi:v0 bash -c \
#              'vlsi/tools/sv2v -Ivlsi/rtl vlsi/rtl/security_pkg.sv \
#               vlsi/rtl/sca_monitor/{power_proxy_sensor,timing_counter,\
#               feature_extractor_hw_pipe2,sca_monitor_hf2}.sv \
#               > asic/openlane/sca_monitor_hf2/src/sca_monitor_hf2_flat.v'
#   P&R    : docker run --rm --name ol_hf2_100 -v ol_hf2:/work -v "<proj>:/host" \
#              efabless/openlane:latest bash -lc 'export PDK_ROOT=/host/asic/pdk/\
#              volare/sky130/versions/bdc9412b...; mkdir -p /work/designs/\
#              sca_monitor_hf2; cp config.json+src into it; flow.tcl -design \
#              /work/designs/sca_monitor_hf2 -tag hf2_100mhz -overwrite; copy \
#              reports/ logs/ results/final back to /host run dir'  (~6-8 min)
#   GOTCHAS: docker VOLUME not bind-mount (magic gds_ptrs rename fails); ONE flow
#     at a time (two magic procs deadlock at spice export); verilator WIDTHTRUNC=
#     error -> explicit size casts (16'(...)); AREA synth strategy beats DELAY.
#     OpenLane image is Nix-based: flow.tcl on PATH via `bash -lc` (login shell).

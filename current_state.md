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
- V10 finished this session: clean SKY130 GDSII for sca_monitor at 37 MHz
  (DRC/LVS/timing all PASS), committed + tagged vV10.

Next step:
- Phase V11 — await user prompt (user supplies the V11 spec at session start).
- Deferred A: V10 RTL-pipeline the feature_extractor_hw multiplier cone to
  close 50/100 MHz across all corners (re-sim V5/V8 first; do NOT regress).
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

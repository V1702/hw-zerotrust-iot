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
- [Phase V8.4 — Real-silicon SCA] — verify PASS, ALL 5 CHECKS PASS incl factor-3
  (branch phase-v8.4-factor3, 2026-07-01). factor1 unprotected |t|=8.94 LEAKS
  (PASS), factor2 PT-masked |t|=2.44 suppressed (PASS), factor3 reduction=3.67x
  (PASS, >=2x). FACTOR-3 SOLVED with ZERO RTL change: root cause was measurement
  under-sampling (single N=512 campaign -> one noisy Welch t; committed 1.78x was
  one unlucky draw). Captured 6 clean BTNU campaigns and POOLED them (correct
  large-N TVLA); per-run |t_u| ranged 0.8..7.5 (factor-1 held only 3/6 SINGLE
  runs) but the 6-campaign pool is stable at 3.67x (naive pool agrees 3.63x;
  N-indep effect-size ratio 3.65). Factors 1&2 provably undisturbed (no design
  change). Tools v84_multirun.py + v84_ila_multicapture.tcl; raw CSVs in
  vlsi/reports/factor3_runs/. Superseded stash@{0} sensor rework no longer needed.
  Recipe + pooling gotchas (readback corruption worsens as board warms) ->
  vlsi/ENG_NOTES.md.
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
  The multiply-split experiment PLATEAUED ~68.8 MHz (16x16 ~64 -> 2x16x8 ~65.6 ->
  3x8x8 ~68.8; asic/reports/openlane_signoff_hf2_100mhz.json, committed datapoint,
  run dir runs/hf2_100mhz). DRC=0/XOR=0/LVS clean/route DRC=0 every time.
- V10-HF2 TRUE 100 MHz -- DONE (2026-06-30): sca_monitor_hf2 SIGNS OFF at 100 MHz
  (10 ns) on SKY130 via BROAD DATAPATH MULTICYCLE (SDC-only; RTL frozen + already
  proven bit-identical). hf2.sdc now declares (A) the per-sample square sample_h->
  sq_q as 2-clk multicycle AND (B) a uniform 2-clk setup budget (-to, 1-hold pair)
  over the WHOLE low-rate datapath (896 flops: acc_*, m_*, msq_pp, var32_r, s_*,
  timing t_*/timing_variance) -- safe because each captures only every 8/256 clk.
  ALL CORNERS MET: SS setup +0.74 ns (real flop->flop _15718_->_15748_), TT +5.16,
  FF +5.99; hold positive every corner (FF +0.106, worst-any +0.0073). DRC=0,
  KLayout XOR=0, route DRC=0, LVS match-unique. Die 0.293 mm^2, 8628 synth cells.
  Run dir runs/hf2_100mhz_mcp; signoff asic/reports/openlane_signoff_hf2_100mhz_mcp.json.
  (metrics.csv wns -13.13 is a synth-stage rst_n recovery artifact; spef_wns=0.0
  and signoff multi-corner STA are authoritative -- see ENG_NOTES.) Clean tape-out
  ladder: base 37 MHz [vV10] -> hf 50 MHz [vV10-hf] -> hf2 100 MHz [this].
  The earlier 8x8 plateau (~68.8) + square-only MCP (~64.5) datapoints are the
  documented path to this; full why/gotchas in vlsi/ENG_NOTES.md.

FINAL-CHECK / DEPLOYMENT FREEZE (2026-06-30, tag deploy-final-2026-06-30 on main):
- V8.4 factor-3 NOW DONE too (2026-07-01, tag vV8.4-factor3) -> the ENTIRE project
  is complete; only Step-1 aggressive ML attack-testing remains as NEW forward work.
- FULL REGRESSION RE-CONFIRMED GREEN 2026-07-01 (Docker stack up) after the factor-3 +
  doc changes: verify_phase12_FINAL.py overall PASS, project_complete, score 11/11,
  all 12 phases PASS, security audit clean; plus 268/268 offline (248 unit + 20
  security). V8.4 verify all 5 checks PASS (reduction 3.67x). Evidence artifacts
  refreshed (only timestamps + re-measured perf; no status regressions).
  (Original 2026-06-30 run: same 11/11 green; unit-only baseline was 248/248.)
- All 3 GDSII tape-outs (37/50/100 MHz) + gate-level netlists + signoff JSONs remain
  git-tracked and on disk (factor-3 touched NO asic/ files -> silicon data preserved).
- Fixed broken patent-spec evidence path openlane_signoff_hf.json -> _hf_50mhz.json (3x);
  added VLSI/silicon track (Claims 6-8 + V0-V10 table) to README, honesty-labelled.
- .gitignore now ignores regenerable OpenLane run intermediates (reports/ results/ logs/);
  curated GDS/netlist/STA-DRC-LVS-XOR summaries stay tracked -> working tree CLEAN.
- main fast-forwarded to final state (== phase-v10-hf-pipeline). "Finalize locally only"
  chosen: NO remote/push (patent: avoid public disclosure pre-filing).

PATH FORWARD (ordered, agreed 2026-06-30 — deployment frozen, work paused here):
  STEP 1 (NEXT — Step 2 now done) — AGGRESSIVE REAL-WORLD ATTACK TESTING of the CNN-LSTM detector.
    Goal: stress the model beyond the existing 20 red-team penetration tests
    (tests/security/test_penetration.py). Scope to define at kickoff:
      (a) real / externally-sourced power traces (vs the physics-synthetic dataset) —
          honesty bar: label real-vs-synth; do NOT imply silicon-validated accuracy;
      (b) adversarial / evasion inputs against the detector (perturbed traces, gradient
          or transfer attacks, label-flip / poisoning, out-of-distribution attack types);
      (c) robustness metrics: per-class detection under attack, false-negative rate,
          confidence calibration, burst-detection holding. Reproducible (seeds, pinned deps).
    Likely uses the live Docker gateway/inference path (bring stack back up: docker compose
    up -d; wait postgres healthy; python gateway/db/migrate.py). NEW work goes on a fresh
    branch; must NOT regress verify_phase12_FINAL (11/11) or any tag.
  STEP 2 — V8.4 factor-3 — DONE 2026-07-01 (branch phase-v8.4-factor3): reduction
    1.78x -> 3.67x (PASS) via 6-campaign POOLED TVLA on the real 50T board; zero RTL
    change (factors 1&2 undisturbed: |t_u|=8.94 LEAKS, |t_m|=2.44 suppressed). All 5
    V8.4 checks PASS. stash@{0} sensor rework superseded. Details -> vlsi/ENG_NOTES.md.
  OPTIONAL outward steps (user must initiate, NOT auto): push to PRIVATE remote (no remote
    configured; avoid PUBLIC push pre-patent-filing), or Tiny Tapeout fork/submit
    (asic/tinytapeout/SUBMISSION_STEPS.md) when a shuttle opens.
- All other parts DONE + frozen (see LEDGER below for tags; freeze tag deploy-final-2026-06-30).

Part 3 (Tiny Tapeout) — DONE 2026-06-30, tag vV10-TT:
  asic/tinytapeout/ — self-contained TT wrapper (tt_um_ztiot_sca_monitor.v):
  7-bit samples, 16-sample window, 4 WHT bins, 16-feature vector; lint clean
  (Verilator), sim 11/11 PASS (iverilog). Submission steps: asic/tinytapeout/
  SUBMISSION_STEPS.md. Action item: fork TT template on GitHub, rename module
  to tt_um_<github_username>_sca_monitor, push -> GitHub Actions hardens it.
  Submit at app.tinytapeout.com when shuttle is open.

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
- [Phase V8.4]: verified=YES, result_json=vlsi/reports/verify_vphase8_4_result.json, git_tag=vV8.4 (real-silicon TVLA). factor-3 CLOSED 2026-07-01 (branch phase-v8.4-factor3): 6-campaign POOLED TVLA -> unprotected |t|=8.94 LEAKS, PT-masked |t|=2.44 suppressed, reduction 3.67x (>=2x, masking_effective PASS). Single-campaign 512-trace measurement was under-powered (committed 1.78x = one noisy draw); zero RTL change so factors 1&2 undisturbed.
- [Phase V9]: verified=YES, result_json=vlsi/reports/verify_vphase9_result.json, git_tag=vV9 (5/5 formal properties proven: P1/P3/P4/P5 abc-pdr unbounded, P2 cone-of-influence)
- [Phase V10]: verified=YES, result_json=vlsi/reports/verify_vphase10_result.json, git_tag=vV10 (SKY130 GDSII for sca_monitor via OpenLane v1.1.1: DRC=0, LVS clean, timing met all corners @37 MHz, die 0.277 mm^2)
- [Phase V10-HF]: branch=phase-v10-hf-pipeline, tag=vV10-hf (pipelined sca_monitor_hf: clean SKY130 GDSII @50 MHz -- DRC=0, LVS clean, setup +1.66 ns SS; 100 MHz attempted, Fmax ~55-59 MHz, documented roadmap below)
- [Phase V10-HF2-100]: branch=phase-v10-hf-pipeline, tag=vV10-hf2-100 (sca_monitor_hf2 SIGNS OFF @100 MHz via broad datapath multicycle, SDC-only on frozen+equiv-proven RTL: all corners MET -- SS setup +0.74 ns, hold +0.106 FF; DRC=0, XOR=0, route DRC=0, LVS match-unique; die 0.293 mm^2; signoff asic/reports/openlane_signoff_hf2_100mhz_mcp.json)
- [Phase V10-TT]: branch=phase-v10-hf-pipeline, tag=vV10-TT (Tiny Tapeout submission package: tt_um_ztiot_sca_monitor.v self-contained Verilog, 7-bit/16-sample/4-WHT-bin demo; lint clean + sim 11/11 PASS; asic/tinytapeout/SUBMISSION_STEPS.md)


# =====================================================================
# 100 MHz GOAL — SOLVED 2026-06-30 (was the "100 MHz ROADMAP" block).
# =====================================================================
# sca_monitor_hf2 signs off at 100 MHz on SKY130 via BROAD DATAPATH MULTICYCLE
# (hf2.sdc, SDC-only; RTL frozen + equivalence proven). All corners MET; details,
# full recipe, selector gotchas and the why-the-broad-MCP-was-needed analysis are
# in vlsi/ENG_NOTES.md ("V10-HF2 — TRUE 100 MHz") and the signoff JSON
# asic/reports/openlane_signoff_hf2_100mhz_mcp.json. Run dir runs/hf2_100mhz_mcp.
# Clean tape-out ladder (do NOT regress): base 37 MHz [vV10], hf 50 MHz [vV10-hf],
# hf2 100 MHz [vV10-hf2-100]. The 8x8 (~68.8) and square-only-MCP (~64.5)
# datapoints remain documented as the path to the broad-MCP solution.

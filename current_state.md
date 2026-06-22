# CURRENT STATE — Hardware Zero-Trust IoT
# (newest state only. Per-phase detail = git log + commit messages.
#  Bugs fixed = vlsi/BUGS_FIXED.md. Verified phases = LEDGER below.)

Completed:
- [Phase V6 — Synthesis (Yosys + Vivado batch)] — verify PASS — yosys_cell_count=93122 (sv2v→Yosys generic), vivado_luts=14298, vivado_ffs=8348, vivado_dsps=4, bram=0, wns=-24.932ns (synth_timing_estimate=WARN, expected pre-impl), post_synth.dcp written; part xc7a100t-1csg324. git_tag=vV6.
- All earlier phases verified — SW track 0–12, VLSI V0–V5 — see LEDGER.

Current progress:
- V6 done 2026-06-22: dual synthesis evidence for the patent (vendor + open-source). Vivado batch (syn/vivado/synth.tcl, part xc7a100t-1csg324, -include_dirs rtl, -flatten_hierarchy rebuilt) → reports/vivado_{utilization,timing_summary}.rpt + vivado_synth.json (LUT/FF/WNS parsed via regex on report_utilization + get_timing_paths SLACK) + syn/vivado/post_synth.dcp (input to V7). XDC (constraints/security_soc.xdc): 100MHz create_clock, rst_n false_path, 2ns I/O delays via `filter [all_inputs] {NAME!=clk}` (avoid read_xdc Tcl-var pitfall), clock_uncertainty 0.1. Open-source: Yosys 0.33 cannot parse this SV (module-header package imports in every module + unpacked-array constant tables), so syn/yosys/synth_generic.ys reads a single sv2v-flattened build/soc_sv2v.v (sv2v v0.0.13 in gitignored vlsi/tools/, fetched by `make tools-sv2v`; user-authorized); synth -flatten → reports/yosys_stats.txt + yosys_synth.json{cell_count}. Makefile V6.4: synth-vivado (native, VIVADO?=F:/2025.2/Vivado/bin/vivado.bat) + synth-yosys/tools-sv2v (docker). WNS -24.9ns is dominated by the combinational AES key-expansion + masked-Sbox cone (always_comb key_expand) — a V7 closure item (pipeline/retime the key schedule), not a functional issue.

Next step:
- Phase V7 — Implementation (place & route). Write syn/vivado/impl.tcl: open_checkpoint syn/vivado/post_synth.dcp, opt_design/place_design/phys_opt_design/route_design, report_timing_summary + report_utilization (post-route), write_checkpoint post_route.dcp, write_bitstream (needs real pin LOCs in the XDC for Nexys A7 — add pin constraints for clk/rst/a subset of I/O or mark debug). Address the -24.9ns WNS: pipeline the AES round-key schedule (register key_expand) and/or relax to a slower clock; re-judge timing post-route. Then power-vivado (report_power on the routed dcp). Reuse: Makefile impl-vivado/power-vivado targets (already stubbed), Windows make→git-bash(SHELL short-path)→vivado.bat orchestration proven in V6, verify-writes-result-json pattern.

## Reference
- Bugs fixed (all phases): vlsi/BUGS_FIXED.md
- Toolchain (V0): Vivado 2025.2 native (F:\2025.2\Vivado\bin\vivado.BAT — synth/impl/power); Docker ztiot-vlsi:v0 (Verilator 5.020, GTKWave, Yosys 0.33, iverilog 12, cocotb 1.9.2 — sim/lint/formal). Run from vlsi/: sim-*/lint/formal→Docker, *-vivado→native. V6 added: sv2v v0.0.13 (vlsi/tools/, gitignored; `make tools-sv2v`) for Yosys SV→Verilog. Windows host `make`: gnuwin make (F:\2025.2\Vivado\gnuwin\bin\make.exe) + git-bash SHELL via 8.3 short path C:/PROGRA~1/Git/bin/bash.exe (Makefile sets it when OS==Windows_NT) — needed for docker-delegation + vivado.bat recipes; verify runs via cmd with gnuwin make on PATH.
- Forward path after RTL: FPGA synth+P&R on Nexys A7-50T (Vivado, XADC, CNN-LSTM co-sim) → ASIC (Yosys/OpenLane/SKY130 → GDSII/Tiny Tapeout).

### Security SoC Architecture (patent differentiator — preserved verbatim)
```
┌─────────────────────────────────────────────────────────────────────────┐
│                    SECURITY SoC (FPGA / ASIC top)                        │
│                                                                          │
│   ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────────────┐    │
│   │  PUF     │   │  TRNG    │   │ AES-256  │   │  SHA-256         │    │
│   │  (ident) │   │ (entropy)│   │ (masked) │   │  (hashing)       │    │
│   └────┬─────┘   └────┬─────┘   └────┬─────┘   └────────┬─────────┘    │
│        │              │              │                   │              │
│        └──────────────┴──────┬───────┴───────────────────┘              │
│                              │ AXI4-Lite bus                            │
│              ┌───────────────┴──────────────┐                           │
│              │     Secure Control FSM        │                           │
│              │  (boot, key load, mode ctrl)  │                           │
│              └───────────────┬──────────────┘                           │
│                              │                                           │
│   ┌──────────────────────────▼─────────────────────────────────┐       │
│   │           SCA MONITOR  (the patent differentiator)          │       │
│   │   power-proxy sensor + timing counters + feature extractor  │       │
│   │                     feature vector ──► to AI engine          │       │
│   └──────────────────────────────────────────────────────────── ┘       │
└─────────────────────────────────────────────────────────────────────────┘
        features cross to the AI inference engine (Phase 6-7 CNN-LSTM)
```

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

# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase V1 — RTL Structure & Build Flow] — verify PASS — key metrics: structure_files=PASS(5/5), lint_clean=PASS(real Verible v0.0-4080, 0 violations), smoke_test=PASS(heartbeat counts to 100 over AXI4-Lite, cocotb TESTS=1 PASS=1), waveform_dump=PASS(heartbeat.vcd). git_tag=vV1.
- Phases 0–12 (SW track) + V0 (toolchain): all verified — see VERIFIED-PHASES LEDGER below.

Current progress:
- Phase V1 complete 2026-06-22. SystemVerilog skeleton + cocotb/Verilator build flow validated end-to-end BEFORE crypto RTL:
  - vlsi/rtl/security_pkg.sv — shared params/types (AXI4-Lite 32b, PUF 128b, AES-256/SHA-256, FEATURE_WIDTH=16 x FEATURE_COUNT=16, sec_state_e FSM enum, register-map base/offset constants).
  - vlsi/tb/common/tb_utils.py — cocotb helpers: clock_gen(100MHz), reset_dut, axi_write, axi_read (AXI4-Lite master handshake, verified), assert_eq(PASS/FAIL log).
  - vlsi/rtl/misc/heartbeat.sv — smoke block: saturating counter (TARGET=100) on minimal AXI4-Lite slave (RO COUNT@0x00, RW CTRL@0x04, RO ID@0x08=0x1B100000).
  - vlsi/tb/misc/{test_heartbeat.py,Makefile} — cocotb classic flow; wave via VERILATOR_TRACE=1 → dump.vcd.
  - vlsi/Makefile — REWRITTEN auto-detect: targets detect /.dockerenv; on Windows host they re-invoke inside ztiot-vlsi:v0, inside container run real Verilator/cocotb/Yosys. sim-heartbeat copies wave→vlsi/sim/heartbeat.vcd + writes vlsi/reports/sim_heartbeat.json{passed}. Vivado targets stay host-native.
  - vlsi/.rules.verible_lint — real lint config (structural/safety rules on, cosmetic naming off).
  - Docker image updated: REAL Verible v0.0-4080 installed (replaces stub; GitHub-API latest + stub fallback).
- KEY MECHANISM LEARNED: cocotb 1.9.2 waves need VERILATOR_TRACE=1 (NOT WAVES=1) → adds --trace at compile (VM_TRACE=1), dumps dump.vcd in tb dir.
- verify_vphase1_result.json saved. overall_status=PASS, failed_checks=[], warnings=[]. Verify routes make through Docker (Windows-adapted; Verilator/cocotb/make not on host).

Next step:
- Phase V2 (user will supply prompt) — first real crypto/identity RTL block(s). Per planned sequence: PUF (ring-osc) + TRNG, each as AXI4-Lite peripheral reusing security_pkg + tb_utils, with cocotb tests + waveform + sim_<block>.json. Add sim-puf/sim-trng real recipes (currently graceful-skip stubs in Makefile). Build pattern is proven by heartbeat; replicate it.

## VLSI TRACK — PLANNED PHASES (prompts to be supplied by user)

### Target Hardware
- ESP32 dev board (physical)
- FPGA: Digilent Nexys A7-50T (Xilinx Artix-7 XC7A50T — 50K LUT, 120 DSP48E1, 2.7 Mb BRAM)
- ASIC path: OpenLane / SKY130 open PDK (or commercial Cadence/Synopsys flow)

### Security SoC Architecture (patent differentiator — preserved verbatim from user)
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
│   │  ┌────────────┐  ┌────────────┐  ┌──────────────────────┐  │       │
│   │  │ Power proxy│  │ Timing     │  │ Feature extractor    │  │       │
│   │  │ sensor     │  │ counters   │  │ (FFT-lite / stats)   │  │       │
│   │  └────────────┘  └────────────┘  └──────────┬───────────┘  │       │
│   │                            feature vector ──►│ to AI engine │       │
│   └──────────────────────────────────────────────────────────── ┘       │
│                              │                                           │
│              ┌───────────────▼──────────────┐                           │
│              │  AXI / register interface     │                           │
│              │  (to CPU / soft-core / host)  │                           │
│              └───────────────────────────────┘                           │
└─────────────────────────────────────────────────────────────────────────┘
                              │
            features cross to the AI inference engine
            (mirrors Phase 6-7 CNN-LSTM from the SW track)
```

### SoC Block Decomposition
| Block | Function | RTL language |
|---|---|---|
| PUF | Ring-oscillator or SRAM PUF — device unique identity | Verilog |
| TRNG | True RNG (metastability or ring-osc entropy) | Verilog |
| AES-256 (masked) | Hardware AES with power-analysis masking | Verilog |
| SHA-256 | Pipelined hash engine | Verilog |
| Secure Control FSM | Boot sequence, key loading, mode switching | Verilog |
| AXI4-Lite bus | Standard interconnect — ties all blocks + SCA monitor | Verilog |
| Power proxy sensor | Samples internal power rail switching activity (FPGA XADC) | Verilog |
| Timing counters | High-res cycle counters measuring crypto op timing | Verilog |
| Feature extractor | FFT-lite (Cooley-Tukey) + statistical moments in HW | Verilog |
| AXI register interface | Exposes feature vector to CPU / soft-core / Zynq PS | Verilog |

### Planned Phase Sequence (prompts supplied per-session; numbering is granular)
- Phase V0 — VERIFIED PASS (2026-06-22): Toolchain setup. Docker ztiot-vlsi:v0 + Vivado 2025.2 native.
- Phase V1 — VERIFIED PASS (2026-06-22): RTL structure + cocotb/Verilator build flow skeleton (security_pkg, tb_utils, heartbeat smoke block, auto-detect Makefile, real Verible lint). Build pattern proven; replicate per block.
- Phase V2+ — Real SoC block RTL (PUF, TRNG, AES-256-masked, SHA-256, Secure Control FSM, AXI4-Lite fabric, SCA Monitor) + cocotb tests. Prompts to be supplied.
- Later — FPGA Synthesis + P&R (Nexys A7-50T): Vivado batch, bitstream, XADC, co-sim with CNN-LSTM. Then ASIC: Yosys + OpenLane + SKY130 → GDSII / Tiny Tapeout. Prompts to be supplied.

### Toolchain (confirmed V0)
- Vivado 2025.2: F:\2025.2\Vivado\bin\vivado.BAT (Windows native — synth/impl/power)
- Docker ztiot-vlsi:v0: Verilator 5.020, GTKWave 3.3.116, Yosys 0.33, iverilog 12.0, cocotb 1.9.2 (sim/lint/formal)
- Makefile at vlsi/Makefile (run from vlsi/ dir): sim-*/lint/formal→Docker; synth-vivado/impl-vivado/power-vivado→native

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

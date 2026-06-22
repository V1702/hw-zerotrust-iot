# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase V0 — VLSI Environment & Toolchain] — verify PASS — key metrics: tier1_vivado=PASS(native F:\2025.2), tier1_verilator=PASS(Docker 5.020), tier1_gtkwave=PASS(Docker), tier1_cocotb=PASS(Docker 1.9.2), tier2_yosys=PASS(Docker 0.33), directory_structure=PASS(13 dirs), makefile_targets=PASS(6/6). warn: tier2_sby(optional). git_tag=vV0.
- Phases 0–12 (SW track): all verified — see VERIFIED-PHASES LEDGER below.

Current progress:
- Phase V0 complete 2026-06-22. Docker image ztiot-vlsi:v0 built (Ubuntu 24.04, Verilator 5.020, GTKWave 3.3.116, Yosys 0.33, iverilog 12.0, cocotb 1.9.2, numpy 1.26.2, scipy 1.11.4, pytest 7.4.3). Hybrid architecture confirmed: Vivado 2025.2 runs natively on Windows (F:\2025.2\Vivado\bin\vivado.BAT); all sim/lint/formal tools run in Docker.
- verify_vphase0_result.json saved to vlsi/reports/. overall_status=PASS, failed_checks=[], warnings=[tier2_sby].

Next step:
- Phase V1 — RTL Implementation. Write Verilog for all SoC blocks: PUF (ring-osc), TRNG, AES-256-masked, SHA-256, SCA Monitor (power proxy + timing counters + FFT-lite), Secure Control FSM, AXI4-Lite bus, top-level. Testbenches (cocotb) for each block. User will supply Phase V1 prompt.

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

### Planned Phase Sequence
- Phase V0 — VERIFIED PASS (2026-06-22): Toolchain setup. Docker ztiot-vlsi:v0 + Vivado 2025.2 native.
- Phase V1 — RTL Implementation: Verilog for all SoC blocks + cocotb testbenches. Prompts to be supplied.
- Phase V2 — FPGA Synthesis + P&R (Nexys A7-50T): Vivado batch, bitstream, XADC, co-sim with CNN-LSTM. Prompts to be supplied.
- Phase V3 — ASIC Design: Yosys + OpenLane + SKY130 → GDSII / Tiny Tapeout. Prompts to be supplied.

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

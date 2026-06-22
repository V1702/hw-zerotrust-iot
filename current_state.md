# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase V2 — PUF + TRNG RTL] — verify PASS — key metrics: rtl_files=PASS(5/5), puf_uniqueness=47.22%(∈[40,60]), puf_reliability=100%(>90), trng_bit_balance=49.37%(∈[48,52]); lint clean. git_tag=vV2.
- Phases 0–12 (SW track) + V0 (toolchain) + V1 (RTL build flow): all verified — see VERIFIED-PHASES LEDGER below.

Current progress:
- Phase V2 complete 2026-06-22. First entropy/identity RTL blocks, SIM_MODE methodology (model structure faithfully + inject seeded variation; real ROs on FPGA via SIM_MODE=0 / `ifndef VERILATOR`):
  - vlsi/rtl/puf/ro_puf.sv — RO-PUF (primary): M_RO=128 ring oscillators → per-RO window counters → disjoint pairwise compare → RESP_W=64 bits. SIM injects per-RO freq proxy on sim_freq bus; FPGA uses real inverter rings. start/done/response functional interface.
  - vlsi/rtl/puf/arbiter_puf.sv — N=64 stage delay-race arbiter PUF; SIM_VARIATION seed → per-stage delay deltas, challenge crosses paths, arbiter = sign of accumulated delay.
  - vlsi/rtl/trng/trng_ring_osc.sv — TRNG: TWO independent entropy streams (sim: 4 coprime maximal Fibonacci LFSRs 31/29/23/18; FPGA: 2 RO banks) → PARALLEL von Neumann debiaser (pairs the two independent streams) → 32-bit assembler → AXI4-Lite RANDOM/STATUS/CTRL + streaming rand_bit/rand_valid.
  - vlsi/tb/puf/test_ro_puf.py — K=10 seeded "chips": uniqueness=avg pairwise Hamming, reliability=stability under ±40 freq noise. vlsi/tb/trng/test_trng.py — 10k bits: mono-bit balance, runs, no-stuck, AXI word read. Each writes sim_<block>.json{passed,metrics}.
  - vlsi/Makefile — sim-puf/sim-trng now REAL recipes (RUN_BLOCK_SIM: test writes own metrics JSON, recipe copies wave + propagates pass). sim-crypto/sca/top still graceful skips.
- TWO KEY BUGS FOUND+FIXED (documented for V3): (1) cocotb/Verilator NBA read race — `done` held high between runs read stale → every other measurement skipped; fix: extra RisingEdge after start so done<=0 propagates before polling. (2) rotate+XOR "LFSR" collapsed to fixed point (raw_bit constant → VN never output → hang); fix: proper maximal Fibonacci LFSRs. Also: single-stream VN biased (47.7%) because consecutive bits correlated → switched to parallel VN across 2 independent streams (49.4%).
- verify_vphase2_result.json saved. overall_status=PASS, failed_checks=[]. Verify routes make through Docker (Windows-adapted).

Next step:
- Phase V3 (user will supply prompt) — likely AES-256 (masked) + SHA-256 crypto engines as AXI4-Lite peripherals, reusing security_pkg + tb_utils. Add real sim-crypto recipe (currently skip stub). Patterns proven: AXI4-Lite slave (heartbeat/trng), generate SIM_MODE/`ifndef VERILATOR` split, per-element generate always_ff to avoid Verilator BLKLOOPINIT, test-writes-its-own-JSON. Verify against NIST KATs where applicable (mirror SW-track Phase 2/9 crypto validation).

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
- Phase V2 — VERIFIED PASS (2026-06-22): RO-PUF + arbiter PUF + ring-osc TRNG (SIM_MODE seeded-variation methodology). uniqueness 47.2%, reliability 100%, TRNG balance 49.4%.
- Phase V3+ — Remaining SoC block RTL (AES-256-masked, SHA-256, Secure Control FSM, AXI4-Lite fabric, SCA Monitor) + cocotb tests. Prompts to be supplied.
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
- [Phase V2]: verified=YES, result_json=vlsi/reports/verify_vphase2_result.json, git_tag=vV2

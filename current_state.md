# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase V4 — SCA Monitor RTL (patent core)] — verify PASS — key metrics: feature_count=16, separability_metric=323.2, steady_features_stable=true, axi_readback_ok=true; lint clean. git_tag=vV4.
- Phases 0–12 (SW track) + V0 (toolchain) + V1 (RTL build flow) + V2 (PUF+TRNG) + V3 (AES/SHA crypto): all verified — see VERIFIED-PHASES LEDGER below.

Current progress:
- Phase V4 complete 2026-06-22. THE PATENT DIFFERENTIATOR — an on-chip self-observing side-channel monitor that extracts ML features in real time:
  - vlsi/rtl/sca_monitor/power_proxy_sensor.sv — RO supply-droop power proxy. SIM_MODE models the measured sample = (sim_activity>>DROOP_SHIFT)+small LFSR dither (higher activity ⇒ higher reading); FPGA path (`ifndef VERILATOR) = real RO bank edge-counter, reports (RO_NOMINAL-count). One sample per SENSOR_WINDOW=8 cycles.
  - vlsi/rtl/sca_monitor/timing_counter.sv — cycle-accurate op-duration counter (op_start..op_done); first duration latched as constant-time REFERENCE; later |dur-ref|>TOL ⇒ timing_variance (constant-time violation). Outputs timing_sample, timing_valid, timing_variance.
  - vlsi/rtl/sca_monitor/feature_extractor_hw.sv — over FEATURE_WINDOW=32 samples emits 16×16-bit feature vector + feature_valid strobe + irq + AXI4-Lite regs (base BASE_SCA). FEATURE ORDER (documented contract for AI engine): [0]mean [1]var(>>VAR_SHIFT=12) [2]min [3]max [4]range [5]timing_last [6]timing_jitter [7]timing_violation [8..15]=8 Walsh-Hadamard sequency bins (mult-free spectral proxy, sign = ((k+1)*idx)>>log2(N/2) bit). Streaming sum+sumsq variance (= Welford, exact int). clamp16() saturates. AXI: 0x00-0x3C FEATURE[0..15], 0x40 STATUS{ready,viol}, 0x44 CTRL{enable,irq_en,clear@bit2}, 0x48 ID=0x5CA00001.
  - vlsi/rtl/sca_monitor/sca_monitor.sv — top wiring the 3 blocks (sensor→extractor sample, timing→extractor), exposes sim_activity/op_start/op_done + features/feature_valid/irq + AXI. cocotb TOPLEVEL.
  - vlsi/tb/sca_monitor/{test_sca_monitor.py,Makefile} — drives normal (steady 400) vs attack (periodic 100/900 square, period=8 samples) + jittered ops; checks steady features stable AND centroid L2 distance (separability=323) > threshold; AXI readback of all 16 regs == packed bus, ID+STATUS verified. Result: normal centroid flat (var~0, range3, WHT~0); attack lights WHT bin idx11 (=sequency4, matching the period) ≈199, range203, timing_jitter52.5, violation=1 — physically sensible.
  - vlsi/Makefile — sim-sca now REAL (RUN_BLOCK_SIM,sca,$(SCA_TB)); only sim-top remains a skip (now labeled V5+).
- AI-ENGINE CONTRACT documented in feature_extractor_hw header: 16-dim int Q16.0 vector is a compact superset of the SW 80/20/72-dim float semantics (moments+spectral+timing). Integration = thin SW scaling adapter OR retrain CNN-LSTM on the 16-dim HW set (recommended). Labeled honestly.
- BUG FIXED: Verilator fatal WIDTHEXPAND/WIDTHTRUNC on `(x>0xFFFF)?16'hFFFF:x` ternary → added clamp16(logic[31:0])→logic[15:0] saturating function.
- verify_vphase4_result.json saved. overall_status=PASS, failed_checks=[]. Verify Windows-adapted (docker_make → ztiot-vlsi:v0).

Next step:
- Phase V5 (user will supply prompt) — likely Secure Control FSM (boot/key-load/mode/lockdown using sec_state_e in security_pkg) + AXI4-Lite fabric/interconnect tying ALL blocks (PUF@0x1000, TRNG@0x2000, AES@0x3000, SHA@0x4000, CTRLFSM@0x5000, SCA@0x6000) into security_soc_top.sv, and/or wiring SCA features → (soft-core/host) AI engine. Reuse: AXI4-Lite slave pattern (heartbeat/trng/sca), NBA-handshake test, test-writes-own-JSON, RUN_BLOCK_SIM. Add real sim-top recipe + synth-yosys top (synth-yosys already checks for rtl/top/security_soc_top.sv). For crypto/PUF/TRNG integration wrap their functional cores behind AXI register shells at the BASE_* addresses.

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
- Phase V3 — VERIFIED PASS (2026-06-22): AES-256 (ref + first-order masked) + SHA-256 crypto cores + NIST KAT cocotb tests. aes_kat=5/5, sha_kat=4/4, masked≡unmasked.
- Phase V4 — VERIFIED PASS (2026-06-22): SCA Monitor (power-proxy sensor + timing counter + HW feature extractor → 16×16 feature vector + AXI/IRQ). separability=323, steady stable, AXI readback OK. PATENT CORE.
- Phase V5+ — Remaining SoC RTL (Secure Control FSM, AXI4-Lite fabric/top, AI-engine wiring) + cocotb tests. Prompts to be supplied.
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
- [Phase V3]: verified=YES, result_json=vlsi/reports/verify_vphase3_result.json, git_tag=vV3
- [Phase V4]: verified=YES, result_json=vlsi/reports/verify_vphase4_result.json, git_tag=vV4

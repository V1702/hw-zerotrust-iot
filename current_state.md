# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase V3 — Crypto Cores (AES/SHA) RTL] — verify PASS — key metrics: aes_kat=5/5 (FIPS-197 C.3 + SP800-38A ECB x4), sha_kat=4/4 (hashlib KATs incl "abc"/empty), masked_matches_unmasked=true; lint clean. git_tag=vV3.
- Phases 0–12 (SW track) + V0 (toolchain) + V1 (RTL build flow) + V2 (PUF+TRNG): all verified — see VERIFIED-PHASES LEDGER below.

Current progress:
- Phase V3 complete 2026-06-22. First crypto datapath RTL — shared, KAT-verified:
  - vlsi/rtl/crypto/aes_pkg.sv — shared pure-comb AES primitives: SBOX, GF mul (xtime/gmul2/3), sub_word/rot_word/rcon, key_expand() → 15 packed round keys [1919:0], sub_bytes/shift_rows/mix_columns. BYTE-ORDER: byte i = block[127-8*i -:8] (byte0 = MSB, matches NIST hex). Both AES cores import it (one verified algorithm).
  - vlsi/rtl/crypto/aes256_core.sv — AES-256 reference, 14 rounds iterative (1 round/cycle), FSM IDLE→RUN→FIN, start/done. Key schedule combinational; initial ARK uses rk_live (live input key) since you can't index a function-call result (slice a wire instead).
  - vlsi/rtl/crypto/aes256_masked.sv (PATENT-RELEVANT) — first-order Boolean masking, per-byte masks tracked through linear layers (ShiftRows permutes mask too; MixColumns applied to mask since (2⊕3⊕1⊕1)=1 ⇒ linear), masked S-box. SECURE_SBOX=1 (default, verified) = table recomputation T[b]=S(b⊕m_in)⊕m_out indexed by MASKED byte (s never indexes S-box); SECURE_SBOX=0 = compact S(xm⊕min)⊕mout for fast sim. Fresh per-round masks from 128-bit LFSR seeded by mask_in (TRNG). Unmask = sm⊕cmask in FIN. Documented limitation: 1st-order only, not glitch/TI.
  - vlsi/rtl/crypto/sha256_core.sv — SHA-256 FIPS 180-4, single 512-bit block from standard IV, 64-round compression 1 round/cycle, on-the-fly message schedule via 16-word sliding window. Caller does padding (tb pads ≤55B msgs). Multi-block chaining = future work.
  - vlsi/tb/crypto/{aes_tb_top.sv,test_aes256.py,test_sha256.py,Makefile} — aes_tb_top instantiates ref+masked in parallel so ONE sim checks KAT and masked≡unmasked. SHA test computes expected via Python hashlib. Generic tb Makefile takes MODULE/TOPLEVEL/VERILOG_SOURCES/SIM_BUILD from caller.
  - vlsi/Makefile — sim-crypto now REAL: two cocotb builds (sim_build_aes / sim_build_sha) under tb/crypto, each test writes its own sim_aes256.json / sim_sha256.json. sim-sca/sim-top still graceful skips (now labeled V4+).
- BUGS FOUND+FIXED this phase: (1) `func(x)[range]` is a syntax error in Verilog → assign expansion to a wire (rk_live) then slice. (2) Verilator treats WIDTHEXPAND as fatal → made round counter compares/selectors all 4-bit (NR=4'd14, rk_of takes logic[3:0]). (3) Verible enabled rules: unpacked dims must be [N] not [0:N-1]; ch/maj function params need explicit per-arg types.
- NBA read-race handshake pattern from V2 reused in both crypto tests (extra RisingEdge after start so done<=0 propagates before polling).
- verify_vphase3_result.json saved. overall_status=PASS, failed_checks=[]. Verify routes make through Docker (Windows-adapted, docker_make).

Next step:
- Phase V4 (user will supply prompt) — likely Secure Control FSM + AXI4-Lite fabric tying PUF/TRNG/AES/SHA together, and/or the SCA Monitor (power-proxy + timing counters + FFT-lite feature extractor → 16x16 feature vector to CNN-LSTM). Reuse: AXI4-Lite slave pattern (heartbeat/trng), aes_pkg/security_pkg, NBA-handshake test pattern, test-writes-own-JSON, generic tb Makefile. Add real sim-sca / sim-top recipes (currently skip stubs). For crypto integration, wrap aes256_core/sha256_core behind AXI4-Lite register shells at BASE_AES/BASE_SHA.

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
- Phase V4+ — Remaining SoC block RTL (Secure Control FSM, AXI4-Lite fabric, SCA Monitor) + cocotb tests. Prompts to be supplied.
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

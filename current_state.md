# CURRENT STATE — Hardware Zero-Trust IoT
# (newest state only. Per-phase detail = git log + commit messages.
#  Bugs fixed = vlsi/BUGS_FIXED.md. Verified phases = LEDGER below.)

Completed:
- [Phase V5 — Secure FSM + Top Integration] — verify PASS — integration_ok=true, aes_via_axi_ok=true (FIPS-197 KAT via AXI), features_during_crypto=true (baseline_mean=51 vs crypto_mean=101), tamper_zeroize_ok=true (keysum 637015312→0); lint clean; sim-all 6/6 PASS. git_tag=vV5.
- All earlier phases verified — SW track 0–12, VLSI V0–V4 — see LEDGER.

Current progress:
- V5 done 2026-06-22: secure_fsm.sv (RESET→SELF_TEST→PUF_ENROLL→KEY_DERIVE→IDLE→{CRYPTO_OP|MONITOR|KEY_ROTATE}→ALARM; ctrl_state_e in security_pkg; self-test verifies TRNG+PUF w/ watchdog; PUF-enroll latches identity on done EDGE — avoids held-done hazard; KEY_DERIVE folds PUF resp + TRNG into 256b device_key; tamper/fault/SCA-attack→ALARM zeroizes key regs + additive key_checksum→0, asserts countermeasure_enable; no deadlock — ALARM exits via clear_alarm→RESET). axi4lite_slave.sv: single host AXI4-Lite, addr[15:12] region decode (BASE_* map), per-block ctrl/status/data regs, command bits→1-cycle pulses, irq=(sca_attack|op_done). security_soc_top.sv: instantiates ro_puf+trng_ring_osc+aes256_masked(SECURE_SBOX=0 fast-sim)+sha256_core+sca_monitor(power_proxy+timing+feature_extractor)+secure_fsm+axi4lite_slave, single clock; TRNG rand→128b AES mask_in, AES activity→SCA monitor sim_activity+op markers, PUF resp→FSM key derive; exposes AXI4-Lite+IRQ+features. Block AXI ports of TRNG/SCA parked idle inside SoC (streaming/parallel datapath used). sim-top recipe real (RUN_BLOCK_SIM); test_soc_top.py drives only top AXI+tamper. synth-yosys now reads full source set but Yosys 0.33 can't parse SV unpacked-array localparams (AES/SHA tables) → recipe degrades gracefully; Vivado native is the supported synth path.

Next step:
- Phase V6 — Synthesis/PnR. Run native Vivado synth on security_soc_top (make synth-vivado @ F:\2025.2; needs an XDC in vlsi/constraints with clk + AXI/IRQ/feature ports for Nexys A7-50T) → timing/area/util reports → power-vivado. Then ASIC path (OpenLane/SKY130) revisiting the Yosys SV-parse limitation (rewrite AES/SHA tables as case/ROM or use a SV-capable front-end like sv2v/slang). Reuse: top file list in vlsi/Makefile SYNTH_SRCS, docker_make verify pattern, test-writes-own-JSON.

## Reference
- Bugs fixed (all phases): vlsi/BUGS_FIXED.md
- Toolchain (V0): Vivado 2025.2 native (F:\2025.2\Vivado\bin\vivado.BAT — synth/impl/power); Docker ztiot-vlsi:v0 (Verilator 5.020, GTKWave, Yosys 0.33, iverilog 12, cocotb 1.9.2 — sim/lint/formal). Run from vlsi/: sim-*/lint/formal→Docker, *-vivado→native.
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

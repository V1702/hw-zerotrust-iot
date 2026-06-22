# CURRENT STATE — Hardware Zero-Trust IoT
# (newest state only. Per-phase detail = git log + commit messages.
#  Bugs fixed = vlsi/BUGS_FIXED.md. Verified phases = LEDGER below.)

Completed:
- [Phase V4 — SCA Monitor RTL (patent core)] — verify PASS — feature_count=16, separability=323.2, steady_stable=true, axi_readback_ok=true; lint clean. git_tag=vV4.
- All earlier phases verified — SW track 0–12, VLSI V0–V3 — see LEDGER.

Current progress:
- V4 done 2026-06-22: on-chip SCA monitor = power_proxy_sensor + timing_counter + feature_extractor_hw, wired in sca_monitor.sv. Emits a 16×16-bit feature vector (mean/var/min/max/range + timing last/jitter/violation + 8 Walsh-Hadamard bins) over AXI4-Lite + IRQ. Feature ordering is documented in the extractor header as the AI-engine contract (16-dim int superset of the SW 80/20/72-dim features; integrate via adapter or retrain). sim-sca recipe is real.

Next step:
- Phase V5 (prompt TBD) — Secure Control FSM (sec_state_e: boot/key-load/mode/lockdown) + AXI4-Lite fabric tying all blocks (BASE_* in security_pkg: PUF 0x1000, TRNG 0x2000, AES 0x3000, SHA 0x4000, CTRLFSM 0x5000, SCA 0x6000) into rtl/top/security_soc_top.sv; add real sim-top + synth-yosys top. Wrap functional cores behind AXI register shells. Reuse: AXI4-Lite slave pattern, NBA start/done handshake test, test-writes-own-JSON, RUN_BLOCK_SIM macro, docker_make verify.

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

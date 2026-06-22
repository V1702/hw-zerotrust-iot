# ENGINEERING NOTES — VLSI Track (Hardware Zero-Trust IoT)

Reference detail that should NOT bloat current_state.md (which stays short:
state only). Per-phase narrative also lives in git log / commit messages.
Bugs → vlsi/BUGS_FIXED.md.

## Toolchain
- **Vivado 2025.2** native (Windows): `F:\2025.2\Vivado\bin\vivado.BAT` —
  synth / impl / power.
- **Docker `ztiot-vlsi:v0`** (Ubuntu): Verilator 5.020, GTKWave, Yosys 0.33,
  iverilog 12, cocotb 1.9.2 — sim / lint / formal.
- Run from `vlsi/`: `sim-*` / `lint` / `formal` / `synth-yosys` → Docker;
  `*-vivado` → native.
- **sv2v v0.0.13** (`vlsi/tools/`, gitignored; `make tools-sv2v`) — SV→Verilog
  normaliser; Yosys 0.33 can't parse this design's SV directly (module-header
  package imports + unpacked-array constant tables).

## Windows host `make` orchestration (proven V6)
- gnuwin make: `F:\2025.2\Vivado\gnuwin\bin\make.exe`.
- Makefile sets `SHELL` to git-bash via its space-free 8.3 short path
  `C:/PROGRA~1/Git/bin/bash.exe` when `OS==Windows_NT`, so recipes (docker
  delegation, `vivado.bat`) run under bash instead of cmd.exe.
- Docker-delegation recipe prefixes `MSYS_NO_PATHCONV=1` (avoid path mangling).
- `verify_vphaseN.py` runs via cmd with gnuwin make on PATH; `VIVADO ?=
  F:/2025.2/Vivado/bin/vivado.bat` (git-bash runs the .bat directly).

## Forward path
FPGA synth + P&R on Nexys A7 (Vivado, XADC, CNN-LSTM co-sim) → ASIC
(Yosys/OpenLane/SKY130 → GDSII / Tiny Tapeout).

## Synthesis results (V6, part xc7a100t-1csg324)
- Vivado: LUTs=14298, FFs=8348, DSPs=4, BRAM=0, WNS=-24.932 ns @100 MHz.
- Yosys (generic, via sv2v): cells=93122.
- WNS is dominated by the combinational AES key-expansion + masked-S-box cone
  (`always_comb key_expand`) — a V7 timing-closure item (pipeline/retime the
  key schedule), not a functional issue.

## Security SoC architecture (patent differentiator)
```
┌─────────────────────────────────────────────────────────────────────────┐
│                    SECURITY SoC (FPGA / ASIC top)                        │
│   ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────────────┐    │
│   │  PUF     │   │  TRNG    │   │ AES-256  │   │  SHA-256         │    │
│   │  (ident) │   │ (entropy)│   │ (masked) │   │  (hashing)       │    │
│   └────┬─────┘   └────┬─────┘   └────┬─────┘   └────────┬─────────┘    │
│        └──────────────┴──────┬───────┴───────────────────┘              │
│                              │ AXI4-Lite bus                            │
│              ┌───────────────┴──────────────┐                           │
│              │     Secure Control FSM        │                           │
│              │  (boot, key load, mode ctrl)  │                           │
│              └───────────────┬──────────────┘                           │
│   ┌──────────────────────────▼─────────────────────────────────┐       │
│   │           SCA MONITOR  (the patent differentiator)          │       │
│   │   power-proxy sensor + timing counters + feature extractor  │       │
│   │                     feature vector ──► to AI engine          │       │
│   └──────────────────────────────────────────────────────────── ┘       │
└─────────────────────────────────────────────────────────────────────────┘
        features cross to the AI inference engine (Phase 6-7 CNN-LSTM)
```

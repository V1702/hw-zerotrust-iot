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
- Vivado: LUTs=14298, FFs=8348, DSPs=4, BRAM=0, WNS=-24.836 ns @100 MHz.
- Yosys (generic, via sv2v): cells=93122.
- WNS is dominated by the combinational AES key-expansion + masked-S-box cone
  (`always_comb key_expand`) — a V7 timing-closure item, not a functional issue.
- **V7 update**: synth.tcl now runs `synth_design -mode out_of_context`. The SoC
  top exposes ~300 I/O (full AXI4-Lite + 188-bit `features` + control) which
  exceeds the csg324 package's ~210 user pins, so an in-context place & route is
  physically impossible without a board pinout. OOC = no I/O buffers, ports stay
  internal → V7 can P&R the real logic and gives a purer core Fmax. LUT/FF
  metrics are unchanged by OOC (V6 verify still PASS).

## Implementation / timing closure (V7, OOC, part xc7a100t-1csg324)
- Flow (syn/vivado/impl.tcl): open post_synth.dcp → opt → place → phys_opt →
  route → phys_opt(post-route) → reports → post_route.dcp.
- Post-route results: LUTs=14411, FFs=8370, DSPs=4, BRAM=0,
  total on-chip power ≈ 0.155 W (vectorless estimate, no SAIF — baseline for V8).
- **100 MHz NOT met — by design, honestly documented.** The critical path is
  INTERNAL to the masked AES-256 core: `u_aes/key_reg_reg -> u_aes/sm_reg`, a
  full masked round (masked S-box + ShiftRows + MixColumns + AddRoundKey)
  evaluated combinationally between state registers — 59 logic levels,
  ~11.5 ns of LUT delay ALONE (already > a 10 ns period regardless of routing).
  Post-route worst-path delay = 35.8 ns.
- Closure method: route at the tightest 10 ns target (so the placer/router
  minimise the real path), then report at a guard-banded clock = achieved Fmax.
  Final reported clock = 38.0 ns → **WNS = +2.196 ns, TNS = 0.0 ns (CLOSED)**,
  **achieved Fmax ≈ 27.9 MHz**.
- Why not pipeline to hit 100 MHz: pipelining the masked AES round would change
  its cycle latency and regress the VERIFIED V3/V5 crypto KAT testbenches —
  out of scope here. Deep-pipelining the masked S-box for higher Fmax is a
  documented future item, separate from this timing-closed evidence.
- Bitstream skipped: timing-only XDC has no pin LOCs + OOC core (set
  BOARD_BITSTREAM=1 in impl.tcl once a real board pinout exists).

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

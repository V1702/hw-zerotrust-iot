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

## Phase V8 — Power analysis + SCA correlation (side-channel evidence)
**Simulator limitation (important):** this Vivado install's **xsim does not run
on the host** — xelab fails to compile the generated simulation-bridge C file
(`xsim_1.c`) even for a trivial empty module (`[XSIM 43-3409] Failed to compile
generated C file`); no host gcc/clang is shipped/configured. Docker (Verilator/
cocotb) is also down. So a gate-level VCD/SAIF cannot be produced here. Vivado
**synthesis / P&R / report_power are unaffected** and used directly.

**Methodology (xsim-free, all honestly labelled):**
- `sca/aes_rt_model.py` — register-transfer-FAITHFUL model of both AES cores
  (exact st/sm/cmask/mgen recurrence + 128-bit fresh-mask LFSR). Proven faithful
  by `selftest()`: reproduces every NIST AES-256 KAT ciphertext for both cores —
  the same check the RTL passes in tb/crypto/test_aes256.py.
- `sca/hw_feature_model.py` — faithful model of feature_extractor_hw +
  power_proxy_sensor + timing_counter. Validated: reproduces the **RTL V4/V5
  sim_sca centroids** (normal mean=101, attack mean=126, lit WHT bin4≈199.5 vs
  RTL 199.3) within a couple LSB.

**Results:**
- V8.1 `power_compare.json` — Vivado `report_power` on each core, OOC synth,
  clock set to the V7 Fmax period (35.84 ns — MUST set a clock or power explodes
  to hundreds of W), identical model-measured switching activity (toggle≈50%,
  static_prob 0.5) on both. masked dynamic > unmasked (countermeasure logic cost).
- V8.2 `tvla_proxy.json` — TVLA fixed-vs-random Welch t on the AES working-
  register Hamming-distance proxy: **unmasked max|t|≈132 (leaks), masked≈2.5
  (< 4.5 null band) → ~52× reduction.** Masking must use a FRESH random mask per
  encryption (driven in the model) or it leaks.
- V8.3 `hw_ai_crosscheck.json` — 8-class HW-feature dataset (synthetic activity
  regimes; NO_ATTACK includes the real AES HD victim stream) → retrained AI head
  (Keras MLP 16→64→32→8, the RTL-recommended option (b)): **acc≈99.9%**, RF
  baseline 99.8%. Classes are highly separable by design (synthetic) — labelled.
- V8.4 `hw_sim/fpga_sca_traces.json` — NOT produced (no board → WARN). On-board
  procedure documented in `sca/V8_4_fpga_capture_procedure.md`; no fabricated
  silicon data (honesty bar).

### V8 Docker upgrade (Verilator/cocotb now available — real RTL sim)
Docker (`ztiot-vlsi:v0`, Verilator 5.020 + cocotb 1.9.2) was turned on after the
initial V8 pass, so V8.2 was re-grounded on REAL RTL simulation (xsim is still
broken; Verilator is the working simulator):
- `tb/power/aes_power_tb_top.sv` taps the internal working registers (u_ref.st,
  u_masked.sm) to ports via hierarchical reference; `tb/power/test_aes_power.py`
  (cocotb, `--public-flat-rw`) drives a 2000+2000 fixed-vs-random campaign and
  records the actual per-cycle register -> reports/saif/real_state_*.txt.
  `make sim-power` runs it.
- `sca/tvla_real.py` -> tvla_proxy.json now from REAL sim: unmasked max|t|=125.2
  LEAKS vs masked=1.58 (<4.5) -> 79x reduction. Matches the model (132/2.5).
- `sca/model_vs_real.py` -> model_vs_real.json: aes_rt_model reproduces EVERY
  per-cycle register of the real RTL for BOTH cores across all 4000 encryptions
  (0 mismatches). This empirically proves the model is RTL-exact, which also
  grounds V8.1's activity numbers and V8.3's feature extractor (the latter
  already validated vs the real sim_sca V4/V5 centroids).
V8.1 power stays native Vivado report_power (Docker has no Vivado). V8.4 real-
FPGA capture remains the open real-silicon item (to do before Phase V9).

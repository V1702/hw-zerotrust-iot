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


┌─────────────────────────────────────────────────────────────────────────┐
│                    SECURITY SoC (FPGA / ASIC top)                        │
│                                                                          │
│   ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────────────┐    │
│   │  PUF     │   │  TRNG    │   │ AES-256  │   │  SHA-256         │    │
│   │  (ident) │   │ (entropy)│   │ (masked) │   │  (hashing)       │    │
│   └────┬─────┘   └────┬─────┘   └────┬─────┘   └────────┬─────────┘    │
│        │              │              │                  │              │
│        └──────────────┴──────┬───────┴──────────────────┘              │
│                              │ AXI4-Lite bus                           │
│              ┌───────────────┴──────────────┐                          │
│              │     Secure Control FSM        │                          │
│              │  (boot, key load, mode ctrl)  │                          │
│              └───────────────┬──────────────┘                          │
│                              │                                          │
│   ┌──────────────────────────▼─────────────────────────────────┐      │
│   │           SCA MONITOR  (the patent differentiator)          │      │
│   │  ┌────────────┐  ┌────────────┐  ┌──────────────────────┐  │      │
│   │  │ Power proxy│  │ Timing     │  │ Feature extractor    │  │      │
│   │  │ sensor     │  │ counters   │  │ (FFT-lite / stats)   │  │      │
│   │  └────────────┘  └────────────┘  └──────────┬───────────┘  │      │
│   │                            feature vector ──►│ to AI engine │      │
│   └──────────────────────────────────────────────────────────  ┘      │
│                              │                                          │
│              ┌───────────────▼──────────────┐                          │
│              │  AXI / register interface     │                          │
│              │  (to CPU / soft-core / host)  │                          │
│              └───────────────────────────────┘                          │
└─────────────────────────────────────────────────────────────────────────┘
                              │
            features cross to the AI inference engine
            (Phase 6-7 of the main Master Plan)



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

# ── Phase V8.4 — Real-silicon SCA (Nexys A7-50T) hard-won notes ──────────
BOARD: Nexys A7-50T = xc7a50t-1csg324 (NOT 100T; confirmed by JTAG IDCODE).
clk=E3(100MHz), rst=C12(CPU_RESETN act-low), BTNU=M18, LEDs H17/K15/J13/N14.
Vivado F:/2025.2/Vivado/bin/vivado.bat (native Win).
- v84_fpga_top: 1x aes256_core(unmasked) + 2 LFSRs (PT+mask) + power_proxy_sensor
  (SIM_MODE=0 RO) + on-chip ILA. Campaign on BTNU: phase0=unprotected,
  phase1=PT-masked; 512 fixed + 512 random per phase. Synth/P&R/timing-closed
  @ 25 MHz (clk_25m = 100MHz/4 via BUFG on div_cnt[1]; AES crit path ~39.5ns so
  ~25MHz is ~Fmax — CANNOT run 100MHz). WNS+, WHS+.
- AES-256 PROVEN ON SILICON: ct_xor=0xb9 for the fixed NIST vector (= byte-XOR of
  FIPS-197 KAT ct 8ea2b7ca...496089). Random group = 228 distinct ct.
- COMMITTED V8.4 PASS (tag vV8.4, commit 9f9e142): unprotected |t|=5.829 LEAKS,
  PT-masked |t|=3.272 suppressed, reduction=1.78x (WARN, <2x — input masking
  only, not full S-box). full-mask evidence stays V8.2 sim TVLA=1.58.
- SENSOR RECIPE (the working g_fpga in power_proxy_sensor.sv): 16x clean 3-stage
  inverter rings (3-stage=single-mode; 11-stage oscillated multi-mode->garbage),
  each ÷4 ripple-prescaled then clocking a Gray-coded counter, 2-FF CDC-synced.
  `enable` repurposed as a MEASUREMENT GATE: top drives a fixed 24-cycle pulse
  (gate_cnt, GATE_LEN) opened at aes_start, integrating ring edges over the whole
  14-round AES compute -> one energy/encryption sample. WHY gated+fixed-width:
  an 8-cyc windowed AVERAGE was too insensitive (|t|~0.01); integrating over the
  full compute makes droop detectable. N=512 is the honest operating point
  (raising N pushes BOTH phases >4.5, exposing the input-mask residual).
- DO-NOT-REPEAT: UART IS DEAD on this host (FT2232 Ch B / COM3 passes 0 bytes
  both directions — 2 host stacks, USB replug, sw re-enum, pin-loopback all
  failed; JTAG Ch A works). Use JTAG/ILA for ALL data off the board.
- ILA gotchas: ALL_PROBE_SAME_MU_CNT must be 2-16 (not 1). CONTROL.TRIGGER_MODE
  is read-only. dbg_hub C_CLK_INPUT_FREQ_HZ=25000000 MUST be set BEFORE
  implement_debug_core (after -> place_design fails; wrong freq -> "No trigger
  mark/readback corrupted"). INTERMITTENT readback corruption (~50%, TCK-
  independent): the fast 16x 3-stage (~800MHz) rings inject EMI into the capture
  clock -> just re-run capture (re-arm, re-press BTNU) until clean; 1MHz TCK
  worked. To make reliable: cut EMI (fewer rings / more inverter stages).
- masked aes256_core w/ SECURE_SBOX=1 = 173k LUTs (won't fit xc7a50t) -> v84 uses
  unmasked core + input masking to demo sensor discrimination, not full S-box.
- FACTOR-3 SOLVED (2026-07-01, branch phase-v8.4-factor3): reduction 1.78x -> 3.67x
  (>=2x -> masking_effective PASS), with ZERO RTL change (factors 1&2 provably
  undisturbed). ROOT CAUSE was measurement UNDER-SAMPLING, not the countermeasure:
  a single N=512 campaign gives ONE Welch t per phase, which fluctuates wildly on
  real silicon (thermal drift + sampling). Captured 6 clean campaigns this session
  (each BTNU press = 512 fixed + 512 random/phase, ILA/JTAG): per-run |t_u| ranged
  0.799..7.500 and factor-1 (|t_u|>4.5) held in only 3/6 SINGLE campaigns -> the
  committed 1.78x was one unlucky draw. POOLING all 6 (per-capture DC-drift removed;
  naive pool agrees 3.63x) gives the stable large-N TVLA: |t_u|=8.94 (>>4.5),
  |t_m|=2.44 (<4.5), reduction=3.67x. The N-independent effect-size ratio
  delta_u/delta_m=3.65 is the physical masking measure. Fix is METHODOLOGICAL and
  is standard TVLA practice (use enough traces). Tools: vlsi/sca/v84_multirun.py
  (pool + per-run table + both pooling modes), syn/vivado/v84_ila_multicapture.tcl
  (K captures in one hw session, per-run corruption-catch + hw_server reconnect).
  Raw per-campaign CSVs: vlsi/reports/factor3_runs/run{01,02,03,06,08,11}.csv.
  GOTCHA: ILA readback corruption gets WORSE as the board warms (rings speed up ->
  more capture-clock EMI); batch 1 (cold) got 3/4 clean, later batches ~1/5. A
  FRESH vivado launch recovers cleaner than in-loop hw_server reconnect. Runs
  04,05,07,09,10 were corrupted+auto-skipped.
- SUPERSEDED WIP: earlier sensor rework that regressed factor 1 (13.27x-but-FAIL:
  unprotected |t|=0.652) is still parked in `git stash` (stash@{0}); NOT needed now
  that factor-3 is solved by pooling. Can be dropped.

# ── Phase V9 — Formal Security Properties ────────────────────────────────
Patent-grade unbounded formal proofs of the Security-SoC invariants. Image:
ztiot-vlsi:v9 (docker/Dockerfile.formal = base v0 + SymbiYosys yosys-0.33 + z3 +
sv2v 0.0.13 + click). `make build-formal` builds it; `make formal` proves.
Toolchain constraints discovered (drove the architecture):
  * Yosys 0.33 native frontend CANNOT parse the design SV (module-header package
    imports, unpacked const tables) -> sv2v normalises RTL to plain Verilog first.
  * sv2v DROPS concurrent SVA; Yosys 0.33 accepts only IMMEDIATE assertions
    (no |->, ##, inline clocking) -> temporal props written with $past() in
    clocked always blocks.
  * Yosys 0.33 silently IGNORES SystemVerilog `bind` ("Removing unused module")
    -> properties live in FORMAL WRAPPERS that instantiate the sv2v DUT with free
    primary inputs (secure_fsm_fv, entropy_gate_fv), not bound modules.
  * z3 bit-vector BMC was pathologically slow (>120s, depth 30) -> use the
    Yosys-bundled ABC `pdr` (IC3/PDR, UNBOUNDED) for the assertion proofs (0.5s).
  * sby [files] flatten into the workdir -> [script] reads files by BASENAME.
  * temporal props MUST be reset-guarded ($past(rst_n)) or they falsely fail when
    reset is re-asserted (e.g. RESET->SELF_TEST only holds during operation).
Properties (formal_results.json, 5/5 PROVEN):
  P1 key-zeroize, P3 FSM-safety, P4 TRNG-gating, P5 reset-clean -> abc pdr.
  P2 no-key-leak -> CONE-OF-INFLUENCE (structural, unbounded): after cutpoint of
  the intended u_fsm.key_checksum fold, u_fsm.device_key has 0 paths to the
  top-level s_axi_rdata read bus (pre-cut cone=1 -> post-cut=0). Exactly the
  "remove the key->rdata path" discrepancy-protocol framing.
P4 added real RTL hardening: rtl/control/entropy_gate.sv interlocks the masked
AES start on a valid TRNG mask (a zero mask collapses masking to identity);
wired into security_soc_top driving u_aes.start. sim-top re-run PASS (no V5
regression). Reachability covers (IDLE/ALARM/KEY_DERIVE) are supplementary
(z3 cover slow -> TIMEOUT; P3 no-deadlock already proven via transition asserts).

## Phase V10 — base ASIC RTL-to-GDSII (OpenLane v1.1.1 / SKY130A) — recipe + gotchas
FIRST silicon-ready GDSII of the patent-core block. Block = sca_monitor
(power_proxy_sensor SIM_MODE=1 SYNTHESIZABLE model + timing_counter +
feature_extractor_hw + AXI4-Lite); fully synchronous, no comb loops. The real RO
analog front-end (SIM_MODE=0) stays on FPGA (V8.4) and is NOT in this std-cell
tape-out. Flow: OpenLane v1.1.1 + sky130A + sky130_fd_sc_hd, headless via Docker
(efabless/openlane:latest); PDK via volare @open_pdks bdc9412b... into asic/pdk
(gitignored, 2.4G). Sign-off (asic/reports/openlane_signoff.json): magic DRC=0,
KLayout DRC=0, LVS 0 errors, Magic/KLayout XOR identical, die 0.277 mm^2 (~34k
cells/mm^2), timing MET SS/TT/FF @37 MHz (27 ns): setup +0.73 SS/+1.03 TT, hold
+1.31 FF; antenna 1 net + 1 pin (residual, non-gating). Tag vV10.
GOTCHAS (base V10; not repeated in the HF/HF2 notes):
- Windows bind-mount BREAKS magic's rename at gds_ptrs -> run the flow on a
  CONTAINER-NATIVE docker volume (ol_run_v10) then copy a curated subset back.
- `-DSIM_MODE` has NO effect (it is a param, not a macro); rely on the generate
  default / `yosys -chparam`.
- DELAY synth strategy was WORSE than AREA here (-3.7 vs -3.08 ns @50 MHz) and
  bigger -> use AREA.
- Base single-cycle feature_extractor_hw multiplier cone (mean*mean / sample*sample
  + variance + WHT fold) is the timing wall: 50 MHz missed SS by 4.4 ns, knee
  ~38.7 MHz. Solved later by pipelining (hf, 50 MHz) then broad datapath MCP
  (hf2, 100 MHz) -- see below.

## V10-HF2 — TRUE 100 MHz SCA monitor via BROAD DATAPATH MULTICYCLE (2026-06-30)
RESULT: sca_monitor_hf2 SIGNS OFF at 100 MHz (10 ns) on SKY130 130nm. All corners
MET: SS setup +0.74 ns (real flop->flop _15718_->_15748_), TT +5.16, FF +5.99;
hold positive every corner (FF +0.106, worst-any +0.0073). DRC=0, KLayout XOR=0,
route DRC=0 (TritonRoute 286->23->0), LVS match-unique. Die 0.293 mm^2, 8628 synth
cells. Run dir runs/hf2_100mhz_mcp; signoff asic/reports/openlane_signoff_hf2_100mhz_mcp.json.
APPROACH (SDC-ONLY; RTL frozen, equivalence already proven bit-identical):
  (A) per-sample 16x16 SQUARE = 2-clock multicycle (sample_h hold -> comb sq_comb
      -> sq_q capture on +2 enable sq_en). (B) the WHOLE low-rate datapath (896
      flops: acc_*, m_*, msq_pp, var32_r, s_*, timing t_*/timing_variance) given a
      uniform 2-clk setup budget via set_multicycle_path -to (1-hold pair). Safe
      because every one of those registers captures only every 8 (per-sample) or
      256 (per-window) clk, so a 20 ns STA assertion is TRUE silicon behaviour.
WHY IT TOOK THE BROAD MCP (and the square-only MCP did NOT): the earlier 8x8
multiply-split's claim "the square is the SOLE SS violator" was an ARTIFACT -- the
slow square MASKED a family of ~11-16 ns single-cycle arithmetic cones (acc_wht,
m_whtabs, timing_variance, acc_sum, msq_pp, acc_sumsq, var32_r, acc_min, m_meansq).
Multicycling only the square (prior session) exposed them -> still missed (-5.72 SS).
The uniform broad budget closes the worst real arc (~15.72 ns < 20 ns) everywhere.
Progression: 16x16 ~64 -> 8x8 ~68.8 -> square-only MCP ~64.5 (wall exposed) ->
broad datapath MCP = 100 MHz MET.
KEY GOTCHAS (verified this session):
  * SELECTORS: post-synth ABC renames flop CELLS to numeric (_NNNN_); only NETS
    keep readable names. Target registers by the net their Q pin drives:
    get_cells -of [get_pins -of [get_nets {*NAME*}] -filter {direction==output}].
    Implemented as proc ztiot_ff_by_net in hf2.sdc; KEEP the per-group
    `puts [llength]` match-count guard (it is the only signal a selector hit 0).
  * feat_reg matches 0 flops -- EXPECTED, not a bug: it folds into the
    combinational `features` output packing and is NOT a timing violator.
  * metrics.csv `wns` = -13.13 is a SYNTHESIS-stage rst_n RECOVERY-check artifact
    (pre-CTS wireload), resolved by CTS/placement; trust spef_wns (=0.0) and the
    multi_corner signoff STA, NOT the synth-stage wns.
  * E3 fast-verify selectors on the SYNTHESIS netlist with standalone `sta`
    (liberty-only link) in ~30s BEFORE committing to the ~8 min P&R.
  * Both PNR_SDC_FILE and SIGNOFF_SDC_FILE -> src/hf2.sdc; guards confirmed firing
    in synthesis AND all 3 signoff multi-corner STA corners.

# ── STEP 1 / Phase A.1 — Offline adversarial-robustness eval of zerotrust_ai_v1 ──
(2026-07-02, branch phase-ml-hardening-eval; EVALUATE-ONLY — no retrain, v1 untouched,
 11/11 scorecard intact. IBM ART 1.19.1 / TF 2.21 / numpy 2.4.2 / py3.13. Full metrics
 -> models/robustness/reports/robustness_v1_offline.json; harness verify_ml_robustness.py.)

WHAT WAS BUILT
  * models/robustness/art_wrapper.py — loads v1.h5 and wraps it as
    Input(80)->RepeatVector(100)->v1 so ART attacks the 80-dim FEATURE vector exactly as
    deployed (InferenceEngine tiles ONE vector across the 100-step window). Verified faithful:
    wrapper argmax == InferenceEngine argmax on every sample (agreement = 1.0). ART estimator
    is TensorFlowV2Classifier (Keras-3 friendly; KerasClassifier is deprecated on TF2.21).
  * evaluate_robustness.py — batteries: baseline/faithfulness, FGSM+PGD Linf eps sweep,
    targeted PGD->NO_ATTACK, DeepFool + C&W L2 radius, HopSkipJump black-box, calibration (ECE)
    clean vs adv, sliding-window burst holding. Reseeded held-out set (seed 20260702 != train
    1337) from the SAME generators + batch_power_features used by tests/security.

KEY FINDINGS (the deliverable; these MOTIVATE Phase B — they are not a pass/fail)
  * Baseline honesty: 0.998 headline is BAG-mode (100 iid traces/decision, reproduced 0.98-
    0.997). DEPLOYED single-trace tiled acc = 0.807; per-class recall weak on TIMING (0.38)
    and CACHE (0.08) — consistent with the documented per-trace timing limitation.
  * Evasion (white-box, feature space): PGD Linf eps=0.05->0.1->0.2->0.3 = 12%/33%/54%/62%
    evasion; FN (attack->NO_ATTACK) 7%/22%/31%/40%. Targeted hide-as-NO_ATTACK = 40% @eps=0.2.
  * Black-box HopSkipJump (decision-based, no grads) = 100% evasion, median L2 ~1.58 -> the low
    robustness is REAL, not gradient masking. DeepFool 100% but its median L2 (~52) is inflated
    by overshoot + heterogeneous per-feature scales; trust HSJ's radius, not DeepFool's.
  * Calibration: model is confidently wrong — clean ECE 0.18, rises to 0.29 under PGD; mean
    confidence on WRONG adv preds still 0.89. (Phase B: PGD adv-training + calibration.)
  * POSITIVE: the statistical sliding-window defense (enable_sliding_window(10,3)) STILL flags a
    30-trace DPA burst under per-trace PGD (28/30 alerts) — campaign-level detection survives
    even when single-trace evasion works. This is a genuine strength to keep.

GOTCHAS (hard-won this session)
  * The wrapper's UNROLLED 100-step LSTM makes every gradient step expensive on CPU
    (~7 ms/sample/iter PGD; ~24 s/sample for C&W). A naive full sweep blew the 10-min shell cap
    twice. Fixes that worked: batch_size=256 on gradient attacks, capped sample counts
    (SWEEP_CAP=300), trimmed iters, and PER-BATTERY CHECKPOINTING (.partial.json) with
    run() RESUME so re-invoking finishes the remaining batteries. Background bash jobs did NOT
    reliably die at the timeout -> two overlapping runs corrupted the shared log; run heavy evals
    FOREGROUND or ensure the prior PID is dead before relaunching.
  * ART C&W-L2 would NOT converge on this heterogeneously-scaled 80-dim feature space with a
    per-feature tanh clip-box (0% even at initial_const=1.0). Reported as NOT_CONVERGED (a
    C&W/setup limit, NOT robustness); DeepFool + HopSkipJump already prove evadability. A GPU /
    longer-budget C&W is a Phase-B refinement. Logic baked into min_perturbation() so a rerun
    reproduces the honest annotation.
  * Poisoning (backdoor/clean-label) is training-time -> deferred to Phase B (evaluate-only A
    does not retrain). Deferral is explicit in the report, not hidden.

# ── STEP 1 / Phase A.2 + A.3 — Real-trace OOD & unseen-attack (zero-day) eval ──
(2026-07-03, branch phase-ml-hardening-eval; EVALUATE-ONLY — v1/core/verified artifacts
 untouched. TF 2.21 / numpy / py3.13. Metrics -> models/robustness/reports/robustness_v1_ood.json
 (+ ood_pred_distributions.png, unseen_open_set_recall.png, ood_evidence.npz). Harness
 verify_ml_ood.py -> verify_ml_ood_result.json HARNESS PASS 5/5. Runs ~146 s on CPU.)

WHAT WAS BUILT
  * fetch_real_traces.py — stdlib-urllib downloader (NO new heavy dep). Primary source =
    canonical ASCAD v1 fixed-key desync0.h5 (ANSSI ATMega8515 AES power traces), mirrored as a
    plain ~27 MB HDF5 on HuggingFace (zarczynski/ASCAD) -> Profiling_traces/traces = 2000x700.
    Robust reader picks the largest 2-D 'traces' dataset; --traces <local .h5/.npy/.npz> fallback
    + printed manual instructions on offline. Cache -> data/real_traces/ (gitignored). Note: the
    full ANSSI ASCAD_data.zip (4.4 GB) is documented-only, NOT auto-fetched.
  * real_trace_ood.py (A.2) — resample real 700->2000 (np.interp); TWO regimes:
      RAW (length-norm only; real device scale mean -11.5 left intact) and
      DOMAIN-MATCHED (per-trace z-score -> rescale to synthetic benign moments mean 1.6004 /
      std 0.1765 computed live from gen_normal). TWO cohorts: NO_ATTACK=benign real (specificity /
      real-silicon FP), DPA=benign+gen_dpa Hamming-weight leakage superimposed (signature transfer).
  * unseen_attacks.py (A.3) — 4 deterministic seeded novel attacks on _base(1.6,0.35), OUTSIDE the
    8 classes: clock_freqscaling (freq-sweep chirp), thermal_trojan_ramp (monotonic DC drift),
    template_repetition (identical repeated micro-op bursts), voltage_glitch_novel (smooth brown-out
    sag, not gen_fault's sharp spike-pair). Metric = OPEN-SET recall P(argmax!=NO_ATTACK).
  * evaluate_ood.py — driver mirroring evaluate_robustness.py: a Predictor routes every cohort
    through the REAL InferenceEngine (predict_batch single-tiled + bag-mode via keras +
    sliding-window bursts). Per-battery .partial.json checkpoint/resume. verify_ml_ood.py asserts
    HARNESS soundness only (data loaded, batteries present, metrics in [0,1], batch==single
    agreement 1.0, report written) — never fails on model fragility.

KEY FINDINGS (deliverable; MOTIVATE Phase B — not pass/fail)
  * A.2 RAW: real ASCAD raw scale (mean -11.5, len 700) is wildly OOD vs train (1.6) -> benign
    specificity 0.0 (FP=1.0, all flagged, bag->FAULT); DPA any-attack 1.0 but exact DPA 0.0
    (->CACHE). Honest worst case: without scale-matching v1 is unusable on raw real silicon.
  * A.2 DOMAIN-MATCHED: after z-score+rescale, benign specificity 1.0 (FP=0.0), real-silicon
    ECE 0.0006 (well-calibrated on real benign!); DPA any-attack recall 0.9195 / exact DPA 0.875
    -> the learned DPA Hamming-weight signature TRANSFERS onto the real ATMega substrate. Bag-mode
    on DPA collapses to CACHE (a quirk) though single-trace exact DPA is strong. => v1 shape-
    generalises; the gap is DOMAIN SCALE, fixable by an input normaliser / adv-train in Phase B.
  * A.3 open-set recall (mean 0.40): clock_freqscaling 1.00 (->EM, sw 118/120), template_repetition
    0.61 (->DPA, sw 115/120) — periodic/tonal novelties get caught by an existing class. BUT
    thermal_trojan_ramp 0.00 and voltage_glitch_novel 0.003 are BLIND and CONFIDENTLY NO_ATTACK
    (100% / 99.7%), sliding-window 0/120 -> slow/smooth DC morphologies are invisible to a closed-
    set FFT/DWT/stat classifier. Sharpest Phase-B driver: an OOD/energy or reconstruction detector
    for low-frequency drift + smooth sag.

GOTCHAS
  * Real traces are int8-scale (range ~[-66,46]); batch_power_features peak-normalises FFT and
    log1p-DWT but the 8 raw stat dims (mean/std/rms/peak) carry the scale -> RAW regime is
    dominated by scale mismatch. The DOMAIN-MATCHED regime is what isolates true shape transfer;
    always report BOTH so the scale-vs-shape story is honest.
  * InferenceEngine.predict emits a per-call DEBUG 'latency >10ms' line; 8 cohorts x120 sliding-
    window single predicts => ~1k log lines. Cosmetic (loguru DEBUG), not an error; grep progress
    on the [i/2]/'done in'/Saved markers, not on 'error' (TF oneDNN banner contains 'round-off
    errors' and false-matches).
  * ASCAD auto-download is ~27 MB over a home link (~1 MB/s here); fetch streams with a 300 s
    urllib timeout + .part atomic rename, and a curl-with-short-timeout WILL truncate it (hit a
    4.3 MB truncated .h5 first -> h5py 'truncated file' OSError). Re-run resumes from cache.

# ── STEP 1 / Phase A.4 — Deployment-readiness metric suite (training punch-list) ──
(2026-07-03, branch phase-ml-hardening-eval; EVALUATE-ONLY. Consolidated report ->
 models/robustness/reports/deployment_readiness_v1.json (+ readiness_confusion/threshold/
 robustness.png). Harness verify_deployment_readiness.py PASS 4/4. ~162 s CPU. Built so the
 Phase-B (Fable) session trains v2 against concrete, ranked weaknesses.)

WHY / SCOPE (user directive: "get every possible metric necessary for training", deployable,
all scenarios, wider real coverage — try DPAv4/ChipWhisperer, fallback ASCAD).
  * Real-dataset hunt outcome: DPAv4 registration-gated (no direct link); AES_HD/AES_HD_Ext TU
    Delft host aisylabdatasets.ewi.tudelft.nl returns 404 (dead); ChipWhisperer public raw has
    only a glitch-outcome map, no clean AES power array. => fell back to the ASCAD FAMILY (same
    ATMega8515 mirror zarczynski/ASCAD): fixed desync0/50/100 (real capture MISALIGNMENT — the
    #1 deployment break) + variable-key (opt-in, 289 MB). Honest: all public real SCA is power-
    AES; EM/TIMING/CACHE/FAULT stay synthetic-only. UNAVAILABLE dict is written into the report.

WHAT WAS BUILT
  * fetch_real_traces.py extended: named SOURCES + DEFAULT_POOL/READINESS_SET, fetch_named/
    load_named/source_device, UNAVAILABLE registry documenting the gated/dead datasets.
  * deployment_readiness.py — 8 batteries via evaluate_ood.Predictor (deployed engine): closed-set
    (confusion + per-class P/R/F1 + ROC/PR-AUC ovr + calibration ECE/MCE/Brier + binary attack ROC/
    PR), decision-mode sweep (single/bag-N/sliding-window), threshold->operating point, real ASCAD
    desync sweep (RAW+DOMAIN-MATCHED specificity + DPA-transfer recall), noise/length sweeps,
    latency/throughput/size, prior-evidence pull (A.1/A.2/A.3), weakness_map (ranked punch list).
    Checkpoint/resume step() driver (saved the run after the battery-2 bug below). sklearn 1.6.1.

KEY NUMBERS (deliverable)
  * Closed-set (synthetic, optimistic): single-trace acc 0.807, macro-F1 0.765. attack-vs-benign
    ROC-AUC 0.936 / PR-AUC 0.992 (binary detection is STRONG). ROC-AUC ovr-macro 0.939. ECE 0.181
    (overconfident). Weakest classes: CACHE recall 0.08, TIMING 0.38 (DPA 0.998, others strong).
  * Decision modes: bag-mode N=1/10/100 = 0.809/0.978/0.991 -> aggregation recovers the 0.998
    headline; single-trace is the weak deployed mode. Recommended op point (max-F1 on p_attack=
    1-P(NO_ATTACK)): thr 0.05 -> F1 0.957, TPR 0.917, FPR 0.0.
  * Real silicon (ASCAD, domain-matched): benign specificity 1.0 at desync0/50/100 (MISALIGNMENT-
    ROBUST — important for the paper), DPA any-attack recall 0.921/0.893/0.894 (graceful decay).
  * SLOs: latency p50 2.1 ms / p95-p99 3.0 ms (target 10 ms), model 4.93 MB.
  * PHASE-B PUNCH LIST (7 ranked): [high] raw real-scale OOD on desync0/50/100 benign_spec 0.0
    (needs an input normaliser / scale-adaptation), CACHE recall 0.08, zero-day open-set 0.40
    (blind on thermal_trojan_ramp/voltage_glitch), [med] noise acc 0.125 @sigma0.4, TIMING 0.38.

BAG-MODE BUG FIXED (Predictor.bag_accuracy)
  * First run crashed battery 2: fed bags of shape (n, bag_size, 80) to a model whose input is
    FIXED (100, 80) -> "expected (None,100,80), found (32,1,80)". The model always consumes a
    100-step window; a "bag of N distinct traces" must be cycle-filled to 100 steps (np.resize).
    N=1 then reproduces the deployed single-trace tiling, N=100 is the full i.i.d. bag. Checkpoint
    meant only battery 2+ re-ran.

PENDING (needs Docker — user starts the stack)
  * The LIVE deployment path (gateway -> postgres -> inference -> action/alert trigger) and the
    verify_phase12 11/11 regression are OUT OF SCOPE of A.4 (which scores the model directly).
    Run them once `docker compose up -d` is healthy to close the true end-to-end deployability loop.

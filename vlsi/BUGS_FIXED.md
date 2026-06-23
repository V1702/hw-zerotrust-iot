# BUGS FIXED — VLSI Track (Hardware Zero-Trust IoT)

All non-trivial bugs found and fixed during the VLSI RTL phases, in one
place. Newest phase last. Keep this updated each phase instead of bloating
current_state.md.

## Phase V2 — PUF + TRNG
- **cocotb/Verilator NBA read race**: `done` is held high between runs, so a
  stale `done=1` was sampled right after `start` → every other measurement
  silently skipped. Fix: after pulsing `start`, wait one extra `RisingEdge`
  so the FSM's `done<=0` propagates before polling. (Now the standard
  start/done handshake in every block test.)
- **rotate+XOR "LFSR" collapsed to a fixed point**: `raw_bit` went constant
  → von Neumann debiaser never emitted → sim hang. Fix: proper maximal-length
  Fibonacci LFSRs of coprime length (31/29/23/18).
- **single-stream von Neumann bias (47.7%)**: consecutive bits were
  correlated. Fix: parallel VN across two independent streams → 49.4%.

## Phase V3 — Crypto Cores (AES / SHA)
- **`func(x)[range]` is a syntax error in Verilog**: can't bit-select a
  function-call result. Fix: assign the call to a wire (`rk_live`) then slice.
- **Verilator treats WIDTHEXPAND as FATAL**: `int NR` compared/used against a
  4-bit `rnd`. Fix: size everything — `NR = 4'd14`, `rk_of` takes `logic[3:0]`.
- **Verible enabled style rules**: unpacked dims must be `[N]` not `[0:N-1]`;
  function params need explicit per-arg storage types (e.g. `ch`/`maj`:
  `input logic[31:0] x, input logic[31:0] y, ...`).

## Phase V4 — SCA Monitor (patent core)
- **Verilator fatal WIDTHEXPAND/WIDTHTRUNC on a clamp ternary**:
  `(x > 32'hFFFF) ? 16'hFFFF : x` mixes 16- and 32-bit branches and truncates
  on assign. Fix: a `clamp16(logic[31:0]) -> logic[15:0]` saturating function.

## Recurring lessons (apply proactively)
- Verilator here treats WIDTH warnings as fatal → use sized literals, size
  counters/selectors exactly, and saturate with a helper instead of inline
  ternaries that mix widths.
- You cannot index/slice a function-call result — go through a wire.
- Verible enforced rules: `[N]` unpacked dims, explicit function param types,
  case default, always_comb/ff styles, no tabs.
- start/done handshake in tests: pulse start, then one extra `RisingEdge`
  before polling `done` (avoids the held-`done` NBA race).

## Phase V8 — Power analysis + SCA correlation
- **xsim simulation kernel won't build on host**: `xelab -debug typical` →
  `[XSIM 43-3409] Failed to compile generated C file xsim_1.c`, even for a
  trivial empty module; no host gcc/clang configured. Not fixable here →
  pivoted to an RT-faithful Python model (validated bit-exact vs NIST KAT).
- **xsim `$urandom(seed)` unsupported** ("urandom system task is not
  supported") → replaced the TB PRNG with a self-contained 64-bit LCG.
- **xelab timescale error**: packages have no `timescale` while modules do →
  pass `-timescale 1ns/1ps` to xelab (moot after the pivot).
- **report_power exploded to 407 W**: OOC synth with NO clock defined → Vivado
  assumes an absurd default frequency. Fix: `create_clock -period 35.84` (the
  V7 Fmax period) before report_power so dynamic power scales by real Fclk.

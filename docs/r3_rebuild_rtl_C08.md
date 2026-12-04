# R3 rebuild RTL (C-08, #29)

Scope from `docs/r3_rebuild_scope_DRAFT.md`, items (a)-(d). Code commit 5280d5b. Tiers: RTL-SIM and
FORMAL only. Nothing here is MEASURED-HW; nothing was synthesised in Vivado or run on the board.

## What changed

| Item | RTL | Host reference |
|---|---|---|
| (a) XADC die temperature over the DRP | `vlsi/r3/rtl/xadc_r3.sv` (temperature channel, continuous, ADCCLK = clk/4, one DRP read of 0x00 per EOC) | - |
| (b) Reference ring, differential B0 | separate `ro_bank_r3 #(.N_RO(1)) u_ref` in `r3_core`; `sensor_r3` totals it as `ref_tot`; detector input `b0_diff = B0 + 2^15 - 16 * ref_tot` | `r3_ref.b0_diff`, `REF_OFS`, `REF_SCALE` |
| (c) Selectable block size | `detector_r3.blk_sel`: block = 11 << blk_sel (11/22/44/88 ops); accumulators widened (88 ops at saturation) | `r3_ref.block_size`, `DetectorRef.n_blk` |
| (d) Mandatory per-programming recalibration | 64-bit `pnonce` (LFSR seeded by ref-ring jitter until KDF done, then locked, nonzero); CALIB is refused unless it carries this programming's `pnonce` and the current `blk_sel` | `Calib.pnonce`, `Calib.blk_sel` in `arg()` bytes 20..28 |

Design decisions:
- The reference ring is its own bank (`u_ref`), not a 17th ring in `u_ro`, so the 16 PUF/sensor rings keep
  their netlist and locked placement. PUF totals and the sensing sum still cover the 16 rings only.
- `+2^15` keeps the differential input positive for the unsigned median; the x16 scale matches B0 = 16 rings.
- `blk_sel` is writable only while unlocked and while no control frame is in flight (`!rec_busy`); an
  accepted CALIB locks it. The detector uses the block size latched at CALIB (`blk_cal`), not the register.
- A failed snapshot clears `ref_tot` (fail-closed, as the other totals).

## Register map additions

| Addr | R/W | Content | Gate |
|---|---|---|---|
| 0x00C0 | R | `{xadc_cnt[15:0], 4'h0, xadc_temp[11:0]}` | none |
| 0x00C4 | R/W | `{29'h0, blk_lock, blk_sel[1:0]}`; write ignored when locked or `rec_busy` | - |
| 0x00C8 | R | `pnonce[63:32]` | 0 until `pn_lock` |
| 0x00CC | R | `pnonce[31:0]` | 0 until `pn_lock` |
| 0x0354 | R | last reference total `ref_last` | DIAG window (as the other per-op values) |

CALIB arg: bytes 20..27 = `pnonce` (big-endian, bits 95:32), byte 28 bits 1:0 = `blk_sel`. With the defaults
(0, 0) the arg is byte-identical to the pre-C-08 layout, but the RTL refuses it (pnonce is never 0).

## Evidence

- Formal (FORMAL): P11 (nonce stability/nonzero, CALIB binds nonce and block size, block lock, no data op
  before nonce lock) proved (abc pdr); all earlier tasks still pass with the new cutpoints (P2 11 cuts, P2F 19).
  Mutation controls calib_nonce_drop, blk_lock_drop, blk_cmp_drop fail b11; ref_exposed fails P2F.
- RTL-SIM: `test_core.py` rebuild checks (XADC register, nonce, blk_sel lock, exact R0 relation, three refused
  CALIBs) and `test_det.py` block-size segments (replays at 22/44/88, saturation, +5 shift caught at 88 and
  missed at 11), each with RTL-SIM mutation controls.
- LUT: see the PR (ESTIMATE from Yosys `synth_xilinx` delta, not a Vivado number).

## Laptop hand-off (NOT done here)

1. Vivado synth/impl with `vlsi/r3/syn/build_r3.tcl`; check the u_ref crossing report and routed LUTs vs 24,450.
2. L-06: ref-ring placement / Pblock next to the sensing rings.
3. L-07 (board): read `pnonce` over N programmings (all distinct, nonzero); XADC code vs JTAG hw_sysmon;
   ref-ring noise budget; PUF re-enrolment if the netlist moved.
4. Host scripts (`hw_stages`, `r3_gate`, `cm_check_*`) must read `pnonce`, set `blk_sel` and send the new CALIB arg.

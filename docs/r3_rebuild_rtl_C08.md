# R3 rebuild RTL (C-08, #29)

Scope from `docs/r3_rebuild_scope_DRAFT.md`, items (a)-(d). Code commits 5280d5b (round 1) and 705c809, c9573be, 6a61f28, 6be30ba (review
round 2; CI 6cd1beb). Evidence: `results/r3/e842682_20261207T093052Z.json`. Tiers: RTL-SIM and FORMAL only. Nothing here is MEASURED-HW; nothing was synthesised in Vivado or run on the board.

## What changed

| Item | RTL | Host reference |
|---|---|---|
| (a) XADC die temperature over the DRP | `vlsi/r3/rtl/xadc_r3.sv` (temperature channel, continuous, ADCCLK = clk/4, one DRP read of 0x00 per EOC) | - |
| (b) Reference ring, differential B0 | separate `ro_bank_r3 #(.N_RO(1)) u_ref` in `r3_core`; `sensor_r3` totals it as `ref_tot`; detector input `b0_diff = B0 + 2^15 - 16 * ref_tot` | `r3_ref.b0_diff`, `REF_OFS`, `REF_SCALE` |
| (c) Selectable block size | `detector_r3.blk_sel`: block = 11 << blk_sel (11/22/44/88 ops); accumulators widened (88 ops at saturation) | `r3_ref.block_size`, `DetectorRef.n_blk` |
| (d) Mandatory recalibration after each programming | 64-bit `pnonce`: an LFSR folded with the reference-ring count of every STOPPED, settled PUF sub-window (`sensor_r3.ref_smp`/`ref_sub`); it locks at KDF done only if that PUF run passed the health test (all samples present, none 0, >= NSMP/32 sample-to-sample changes), else it never locks; nonzero once locked. CALIB is refused unless it carries the locked `pnonce` and the current `blk_sel`; no data op starts before the lock | `Calib.pnonce`, `Calib.blk_sel` in `arg()` bytes 20..28; `pnonce_fold`, `pnonce_healthy`; `R3Board.bind_calib` |

Design decisions:
- The reference ring is its own bank (`u_ref`), not a 17th ring in `u_ro`, so the 16 PUF/sensor rings keep
  their netlist and locked placement. PUF totals and the sensing sum still cover the 16 rings only.
- `+2^15` keeps the differential input positive for the unsigned median; the x16 scale matches B0 = 16 rings.
- `blk_sel` is writable only while unlocked and while no control frame is in flight (`!rec_busy`); an
  accepted CALIB locks it. The detector uses the block size latched at CALIB (`blk_cal`), not the register.
- A failed snapshot clears `ref_tot` (fail-closed, as the other totals).
- The nonce samples the reference counter only between ring stop and the next start (P_STOP, after SETTLE),
  the same stopped-source condition `r3_ro_xing.tcl` assumes; `cdc_props.sv` asserts it (`puf_fv`,
  control `puf_refrun`). A failed health test is permanent until the next PUF run: CALIB refused, output
  closed, 0x00C4 bit 3 reads 0 (fail-closed).

What is and is not claimed (B6). Checked (RTL-SIM, FORMAL): within one reset interval the nonce is
stable once locked, nonzero, unreadable before lock, locks only after a healthy run, and CALIB binds to
it and to `blk_sel`. NOT checked: that two programmings of the same device give different nonces. That
is a silicon property of the reference-ring jitter (MEASURED-HW, L-07); the health test only rejects a
dead, stuck or glitching source, it does not measure entropy.

## Register map additions

| Addr | R/W | Content | Gate |
|---|---|---|---|
| 0x00C0 | R | `{xadc_cnt[15:0], 4'h0, xadc_temp[11:0]}` | none |
| 0x00C4 | R/W | `{28'h0, pn_lock, blk_lock, blk_sel[1:0]}`; write ignored when locked or `rec_busy` | - |
| 0x00C8 | R | `pnonce[63:32]` | 0 until `pn_lock` |
| 0x00CC | R | `pnonce[31:0]` | 0 until `pn_lock` |
| 0x0354 | R | last reference total `ref_last` | DIAG window (as the other per-op values) |

CALIB arg: bytes 20..27 = `pnonce` (big-endian, bits 95:32), byte 28 bits 1:0 = `blk_sel`. With the defaults
(0, 0) the arg is byte-identical to the pre-C-08 layout, but the RTL refuses it (pnonce is never 0).

## Gates and operating characteristic (C3)

All gates are deterministic (no sampling): each must PASS on the unmutated RTL and FAIL on its own
mutation control, with its own message or property. These are the criteria the evidence file is judged
against; none was changed after a run.

| Gate | Pass | Control (must FAIL) |
|---|---|---|
| P11 / b11 (FORMAL) | proved / no cex to depth; lock cover reached | nonce_cmp_drop, nonce_lock_drop, blk_cmp_drop, blk_lock_drop, blk_busy_drop, pn_health_drop, pn_n_drop, pn_dead_drop, pn_var_drop, pn_read_drop, pn_gate_drop |
| core bench (RTL-SIM) | all tests PASS | ref_drop, nonce_check_drop, nonce_lock_drop, blk_check_drop, blk_lock_drop, blk_busy_drop, pn_health_drop, pn_var_drop, pn_dead_drop, pn_read_drop, pn_gate_drop (each its own message) |
| det bench (RTL-SIM) | 22/44/88 replays bit-exact | blk_sel_ignored |
| CDC bench + proof | 0 torn reads, ref totals exact, puf_fv proved | OLD RTL tears; puf_refrun |
| crossing classes (`verify_r3`) | 17 rings x 5 = 85 for this build | pre-C-08 stamped results keep their 80 |

## Evidence

- All numbers: `results/r3/e842682_20261207T093052Z.json` (stamped at e842682, OVERALL PASS 42/42; the earlier 6be30ba batch was withdrawn, see `results/retired/`). CI on the PR head: `nightly-formal.yml` (proofs, covers,
  mutation matrix) and `nightly-r3-sim.yml` (benches, RTL-SIM controls, CDC).
- Formal runs the nonce with 4 samples per PUF run (`R3_FORMAL`); the production 256-sample width, the
  NSMP/32 rule and counter saturation are covered only by the host reference and its unit test, not by a
  proof or a production-size bench run.
- Formal batch run locally on the same RTL (all 37 runs) and judged by `scripts/ci/nightly_formal.py`:
  54/54 lines PASS (none: 22/22 tasks, covers 8/8, 11/11, 2/2, 4/4, 2/2; every control fails its rule).
  Not stamped; the stamped formal evidence is the `nightly-formal.yml` run on the PR head.
- One `verify_r3` run at 6a61f28 FAILED one line (the CDC gate still expected 4 rings; the bench had 5,
  all clean). The gate was corrected in 6be30ba and re-run; the stale 6a61f28 file was not committed
  (validator: non-data paths changed since).
- LUT: ESTIMATE from a Yosys `synth_xilinx` delta, not a Vivado number.

## Laptop hand-off (NOT done here)

1. Vivado synth/impl with `vlsi/r3/syn/build_r3.tcl`; check the u_ref crossing report and routed LUTs vs 24,450.
2. L-06: ref-ring placement / Pblock next to the sensing rings.
3. L-07 (board): read `pnonce` over N programmings (all distinct, nonzero); XADC code vs JTAG hw_sysmon;
   ref-ring noise budget; PUF re-enrolment if the netlist moved.
4. Host: `hw_stages` binds CALIB with `R3Board.bind_calib` (reads `pnonce`, sets/checks `blk_sel`). Not updated:
   `r3_gate` (its config identity changes per programming), `cm_check_c/d` and `freeze_runs` (old-bitstream
   harnesses). The host should report 0x00C4 bit 3 = 0 as "nonce not locked" rather than a generic UNCAL.

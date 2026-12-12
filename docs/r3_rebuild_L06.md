# R3 rebuild: Vivado synthesis and implementation (L-06, #7)

Tier: **POST-ROUTE**. Nothing here was run on the board; the on-chip checks are L-07 (#8).
Evidence: `results/r3/fa8d5e2_20261212T080840Z_L06_rebuild.json` (nonce `7e9046e55ae20ac6`) and the reports in
`results/r3/fa8d5e2_20261212T080840Z_L06_rebuild_raw/`, hashed in its `reports_sha256_lf` field.

Both variants were built with `vlsi/r3/syn/build_r3.tcl` from a clean tree at fa8d5e2, Vivado 2026.1, xc7a50t-1.

| Check | Target | prod | enrol |
|---|---|---|---|
| WNS | >= 0 ns | +1.356 | +1.407 |
| WHS | >= 0 ns | **+0.005** | **+0.001** |
| Slice LUTs | <= 24,450 | 21,458 | 21,576 |
| Ring/clk crossing classes timed, slack >= 0 | 85 of 85 | 85 | 85 |
| Crossing exceptions ignored | 0 | 0 | 0 |
| Bus skew violated (met) | 0 | 0 (476) | 0 (476) |
| Loop lock, 17 rings: LUTs / pins / routes | 51 / 68 / 12, no mismatch | 51 / 68 / 12 | 51 / 68 / 12 |
| Critical warnings / errors in the build log | - | 0 / 0 | 0 / 0 |
| Registers / DSP / BRAM (reported) | - | 20,518 / 19 / 0 | 20,523 / 19 / 0 |

Bitstream sha256:
- prod `95aca6d8ccd8548901b13aaf69d07ed14cb345b0045e31c467465ef34e97f156`
- enrol `1d92038c3eed468ad5d5f380e50da9fac6c69850d671527b6fbbc417800e819e`

**Hold slack is thin.** It was +0.047 / +0.049 ns in the 968e887 builds. The worst path in each variant is ordinary
`clk_25m` logic in `u_core/u_rec` (prod `cm_key_reg[72]` to `aes_key_reg[72]`, enrol `ks_reg[348]` to
`frame_body_reg[268]`), not a ring path. It meets the target in static timing; it has not been tested on the board.

## The reference ring is now locked

The first builds (968e887, bitstreams `bc1cd373` and `251976ef`) left the C-08 reference ring `u_ref` unlocked, and
prod and enrol placed and routed it differently. fa8d5e2 locks it the same way as the 16 PUF/sensing rings:
- its three loop LUTs (site, BEL, input pins) and three loop routes in `r3_ro_loop.tcl`, as ring index 16;
- the counter flop its last net also drives, in `r3_ro_loc.xdc`.

The values come from the 968e887 prod build. Compared on the routed checkpoints (site, BEL, input pins, loads and full
route of all 51 loop nets):
- prod and enrol are identical for all 17 rings;
- the same comparison on the unlocked 968e887 pair reports the three `u_ref` nets, so it does detect a difference;
- no PUF/sensing ring loop LUT or loop route moved from the 968e887 builds.

**Not optimised: distance.** `docs/r3_rebuild_rtl_C08.md` asked for placement next to the sensing rings. `u_ref` is at
SLICE_X4Y22/X5Y22, 16 slice positions (X + Y) from the nearest sensing-ring loop LUT (rings 8 and 9, SLICE_X1Y9). The
lock makes it the same in both variants; it does not move it closer.

## Note for L-07 (#8)

- The reference-ring lock is already built here. L-07 needs no further rebuild for it.
- Use only the two bitstreams above. `bc1cd373` and `251976ef` are superseded
  (`results/retired/968e887_20261212T064726Z_L06_rebuild.json`).
- Identical placement and routing is a netlist fact, not a measured frequency match. Whether `u_ref` runs at the same
  frequency in prod and enrol, and its noise, still have to be measured.

## Critical warning at `r3_ro_loc.xdc:136-137`: removed

The 968e887 builds reported `[Common 17-55] 'set_property' expects at least one object` for
`u_core/u_ro/g_ring[0].ripple[0]_i_2`. That cell is not a ring-loop cell, and it was already missing from the 2026-10-28
prod build (4f26323, bitstream `6698a72d`), whose log has the same warning. Inferred, not proven: it was the shared reset
inverter, renamed by synthesis after the counter RTL changed (011b802). fa8d5e2 drops the two dead lines, and neither
build log has a critical warning now.

## Methodology report

Critical classes, same in both variants: TIMING-2 (17), TIMING-4 (17), TIMING-17 (851). They come from the ring
prescalers: each ripple output is declared as a clock, and the flops before it have no timing clock. The 2026-10-28 prod
build had 16, 16 and 848; the extra 1, 1 and 3 are the reference ring's.

## Notes

- The first 968e887 enrol attempt was cut off in synthesis by a Windows crash (bugcheck 0xD1) and was restarted from the
  beginning. Both fa8d5e2 builds ran without interruption.
- In the committed reports the `Host` line is redacted and line endings are LF. Nothing else was changed.
- Not built: keyleak. `verify_r3 --stages resources` needs all three variants, so it was not run. It now expects 51 loop
  LUTs; keyleak has the same `u_ref` instance in RTL, but its build with the new lock is untested.

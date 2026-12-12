# R3 rebuild: Vivado synthesis and implementation (L-06, #7)

Tier: **POST-ROUTE**. Nothing here was run on the board; the on-chip checks are L-07 (#8).
Evidence: `results/r3/968e887_20261212T064726Z_L06_rebuild.json` (nonce `4968934514505cec`) and the reports in
`results/r3/968e887_20261212T064726Z_L06_rebuild_raw/`, hashed in its `reports_sha256_lf` field.

Both variants were built with `vlsi/r3/syn/build_r3.tcl` from a clean tree at 968e887, Vivado 2026.1, xc7a50t-1.

| Check | Target | prod | enrol |
|---|---|---|---|
| WNS | >= 0 ns | +1.662 | +1.403 |
| WHS | >= 0 ns | +0.047 | +0.049 |
| Slice LUTs | <= 24,450 | 21,458 | 21,578 |
| Ring/clk crossing classes timed, slack >= 0 | 85 of 85 | 85 | 85 |
| Crossing exceptions ignored | 0 | 0 | 0 |
| Bus skew violated (met) | 0 | 0 (476) | 0 (476) |
| Loop lock: LUTs / pins / routes | 48 / 64 / 9, no mismatch | 48 / 64 / 9 | 48 / 64 / 9 |
| Registers / DSP / BRAM (reported) | - | 20,518 / 19 / 0 | 20,523 / 19 / 0 |

Bitstream sha256:
- prod `bc1cd37342d906bcd5966f151bfbc2c40fe2abf09a2515d542795c4917ca98e8`
- enrol `251976ef20de4476f02e4a2bbc706d4f50269fd80f80075cbcb09125f1482d3b`

## Critical warning at `r3_ro_loc.xdc:136-137`: explained, file unchanged

Both builds report `[Common 17-55] 'set_property' expects at least one object` for
`u_core/u_ro/g_ring[0].ripple[0]_i_2`.

- It is not new. The cell is also absent from the routed checkpoint of the 2026-10-28 prod build (4f26323,
  bitstream `6698a72d`), and that build's log has the same warning.
- It is not a ring-loop cell. The loop LUTs are locked by net in `r3_ro_loop.tcl`, with 0 mismatches above.
- Inferred, not proven: it was the shared reset inverter, which synthesis now names `g_ring[0].g_s1[13]_i_1`
  (a LUT1 driving 1,056 CLR pins). The file was last generated on 2026-10-22, before the counter RTL changed (011b802).
- Regenerating the file would re-place the rings and could change the PUF response, so it is kept. The two dead lines
  can be dropped in the next change that rebuilds both variants anyway.

## Open: the reference ring is not locked

The loop LUTs and routes of the 16 PUF/sensing rings are identical in prod and enrol. The C-08 reference ring
(`u_ref`) has no placement lock: it sits at SLICE_X4Y22/X5Y22 in prod and at SLICE_X5Y22 in enrol, with different routes.
Its frequency may therefore differ between the variants, so reference-ring data from one should not be applied to the
other. `docs/r3_rebuild_rtl_C08.md` listed its placement or Pblock as an L-06 hand-off; #7 does not require it and it was
NOT done. Adding a lock changes both bitstreams, so the owner should decide before L-07 starts.

## Methodology report

Critical classes, same in both variants: TIMING-2 (17), TIMING-4 (17), TIMING-17 (851). They come from the ring
prescalers: each ripple output is declared as a clock, and the flops before it have no timing clock. The 2026-10-28 prod
build had 16, 16 and 848; the extra 1, 1 and 3 are the reference ring's.

## Notes

- The first enrol attempt was cut off in synthesis by a Windows crash (bugcheck 0xD1). It wrote no bitstream; enrol was
  restarted from the beginning at the same commit.
- In the committed reports the `Host` line is redacted and line endings are LF. Nothing else was changed.
- Not built: keyleak. `verify_r3 --stages resources` needs all three variants, so it was not run.

# R3 rebuild: Vivado synthesis and implementation (L-06, #7)

Tier: **POST-ROUTE**. Nothing here was run on the board; the on-chip checks are L-07 (#8).
Evidence: `results/r3/771de1e_20261212T112019Z.json` (nonce `dfcfbf7fc7b72d95`, `verify_r3.py --stages resources`,
OVERALL PASS). Its `_raw/` directory has the reports, hashed in the line `post_route_reports_committed`; its
`_controls/` directory has the ring comparison and the test output. Targets were registered before the builds:
`docs/prereg_r3_l06_resources.md`.

All three variants were built with `vlsi/r3/syn/build_r3.tcl` from a clean tree at 771de1e, Vivado 2026.1, xc7a50t-1.

| Check | Target | prod | enrol | keyleak |
|---|---|---|---|---|
| WNS | >= 0 ns | +1.404 | +1.341 | +1.351 |
| WHS | >= 0 ns | +0.050 | +0.050 | +0.037 |
| Slice LUTs | <= 24,450 | 21,423 | 21,602 | 21,445 |
| Ring/clk crossing classes timed, slack >= 0 | 85 of 85 | 85 | 85 | 85 |
| Worst crossing slack (reported) | >= 0 ns | +1.452 | +1.740 | +1.387 |
| Crossing exceptions ignored | 0 | 0 | 0 | 0 |
| Bus skew violated (met) | 0 | 0 (476) | 0 (476) | 0 (476) |
| Loop lock, 17 rings: LUTs / pins / fixed routes | 51 / 68 / 13, no mismatch | 51 / 68 / 13 | 51 / 68 / 13 | 51 / 68 / 13 |
| Loop nets that differ from prod | 0 of 51 | - | 0 | 0 |
| Critical warnings / errors in the build log | - | 0 / 0 | 0 / 0 | 0 / 0 |
| Registers / DSP / BRAM (reported) | - | 20,518 / 19 / 0 | 20,523 / 19 / 0 | 20,523 / 19 / 0 |

| Variant | Bitstream sha256 | Routed checkpoint sha256 |
|---|---|---|
| prod | `8abbed7b692124b8954aa3491be94d3752a0496f33b47dd6540abaf6ba7c27fa` | `8215a3b01932fd6cb850cf4cdbb31fd28c73ee9f624e50ec343efc05403bcfdd` |
| enrol | `6f2a0568ff9673730afe321033296dc6bc3684a20d7b028b6f985c3ddd465122` | `c2bc14f2b12a91123b5dd147d5909ac5de48df9671194c0afaaf20bc22c49d71` |
| keyleak | `29b7081ffab338ced9e6473fbeb06f790f548b5325fc7156ff7f14746efdb22c` | `d9b017580677f2930387d69d7dab61fbd33286f6350bb8d90f2290be6a27215d` |

keyleak has the key guard turned off (`KEY_GUARD=0`). It is the mutation control for the gate and must never be deployed.

## Decision to rebuild

#7 says to decide the rebuild after the Session A and B results. Neither session gave a verdict:
[#5 closed STOPPED / INCONCLUSIVE](https://github.com/V1702/hw-zerotrust-iot/issues/5#issuecomment-7600059762) and
[#6 closed as an OE-1 archive](https://github.com/V1702/hw-zerotrust-iot/issues/6#issuecomment-7616734090). The owner's
ruling to proceed given those outcomes is
[on #7](https://github.com/V1702/hw-zerotrust-iot/issues/7#issuecomment-7649075534).

## Reference ring: next to the sensing rings, and locked

`docs/r3_rebuild_rtl_C08.md` asks for `u_ref` next to the sensing rings. Its three loop LUTs are now at
SLICE_X4Y8/X5Y8, 4 slice positions (X + Y) from the nearest sensing-ring loop LUTs (rings 8 and 9, SLICE_X1Y9). It was
16 away in the fa8d5e2 builds. It is locked like the 16 PUF/sensing rings:
- LUT site, BEL, input pins and three loop routes in `r3_ro_loop.tcl`, as ring index 16;
- the counter flop its last net also drives, at SLICE_X0Y10, in `r3_ro_loc.xdc`.

## Ring comparison

Each build writes `r3_<variant>_ring_loops.txt`: one row per loop net with LOC, BEL, input pins, loads and full route.
`ring_compare.txt` in `_controls/` has the file hashes and results:

| Pair | Nets that differ, of 51 |
|---|---|
| 771de1e prod vs enrol, prod vs keyleak | 0, 0 |
| Control: 968e887 prod vs enrol (`u_ref` unlocked) | 3, all `u_ref` |
| Control: e240328 prod vs enrol, prod vs keyleak (failed batch) | 1, 1: ring 7 net 2, route |
| 968e887 prod and fa8d5e2 prod vs 771de1e prod | 3, 3, all `u_ref` (it was moved) |

The last row shows that the 48 PUF/sensing loop nets are unchanged from the first L-06 builds.

**The first batch failed this check.** At e240328 prod routed the counter-clock branch of ring 7 net 2 differently from
enrol and keyleak. The LUTs and pins of all rings were locked, but that net had no fixed route. The FAIL is kept in
`results/r3/e240328_20261212T103917Z.json`. dead935 fixes the route to the one the other builds share, and all three
variants were rebuilt. No target changed.

**38 of the 51 loop nets still have no fixed route.** They match in these builds, but a later build can route one
differently. Fixing all loop nets failed to route in an earlier attempt (`R3_PUF_LOCK_HANDOFF.md`), and was not retried.
Every rebuild must pass `ring_loops_identical_all_variants` before its bitstreams are used.

## Crossings, per class

Each build writes `r3_<variant>_xing_classes.txt`: 85 rows (17 rings x 5 classes) with the endpoints, the active timing
exception, the requirement and the worst slack. The rows come from the same routed design as the checkpoint hashed
above, and `verify_r3.py` judges each row again.

## Note for L-07 (#8)

- Use only the prod and enrol bitstreams above. The 968e887, fa8d5e2 and e240328 bitstreams are superseded
  (`results/retired/`).
- The reference ring is already placed and locked here. L-07 needs no further rebuild for it.
- `u_ref` now runs close to rings 8 and 9. Coupling between them was not checked and needs a look on the board.
- Identical placement and routing is a netlist fact, not a measured frequency match. The frequency of `u_ref` in prod
  and enrol, and its noise, still have to be measured.

## Critical warning at `r3_ro_loc.xdc:136-137`: removed

The 968e887 builds reported `[Common 17-55] 'set_property' expects at least one object` for
`u_core/u_ro/g_ring[0].ripple[0]_i_2`. That cell is not a ring-loop cell, and it was already missing from the 2026-10-28
prod build (4f26323, bitstream `6698a72d`), whose log has the same warning. Inferred, not proven: it was the shared reset
inverter, renamed by synthesis after the counter RTL changed (011b802). fa8d5e2 drops the two dead lines, and no
build log has had a critical warning since.

## Methodology report

Critical classes, same in all three variants: TIMING-2 (17), TIMING-4 (17), TIMING-17 (851). They come from the ring
prescalers: each ripple output is declared as a clock, and the flops before it have no timing clock. The 2026-10-28 prod
build had 16, 16 and 848; the extra 1, 1 and 3 are the reference ring's.

## Notes

- The first 968e887 enrol attempt was cut off in synthesis by a Windows crash (bugcheck 0xD1, cause unknown) and was
  restarted from the beginning. No later build was interrupted.
- In the committed reports the `Host` line is redacted and line endings are LF. Nothing else was changed.

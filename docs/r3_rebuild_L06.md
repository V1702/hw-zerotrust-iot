# R3 rebuild: Vivado synthesis and implementation (L-06, #7)

Tier: **POST-ROUTE**. Nothing here was run on the board; the on-chip checks are L-07 (#8).
Evidence: `results/r3/b685634_20261213T072637Z.json` (nonce `c3d9d6cebfe448f6`, `verify_r3.py --stages resources`,
OVERALL PASS). Its `_raw/` directory has the reports, hashed in the line `post_route_reports_committed`; its
`_controls/` directory has the ring comparison, the per-rule test output and the standalone full-suite record. Targets were registered before the builds:
`docs/prereg_r3_l06_resources.md` (batch 4, with the reviewer review and the owner approval linked).

All three variants were built with `vlsi/r3/syn/build_r3.tcl` from a clean tree at b685634, Vivado 2026.1, xc7a50t-1.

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
| prod | `90aae4d388bdf94a74f020ad53a829c7c29cbd5316b004e05a4c6d5c1fe59c4a` | `b3585b0873593c16033384c083616cd7fa3d348e306f22f949e64e29544f4833` |
| enrol | `5f547b33789fca19ec3f7592f3f29e91725bef12617f7b1f021353b335dffe4f` | `7fb0d55aa79a37a310ece18fab9b997a68c62ce05bd54d9a08146878c06e5080` |
| keyleak | `af7ee212e424e232946ad45259a572e27151757b3f7d0a4c8cdaedc32ce53065` | `d06eb45861c2814d00ac4da2d039913bb944325619d34144b7d1c0be1ed1fdf5` |

keyleak has the key guard turned off (`KEY_GUARD=0`). It is the mutation control for the gate and must never be deployed.

**Batches 3 and 4 repeat batch 2 under a stricter gate.** The review found that the gate accepted incomplete input
(fixed in 172384c), and then that bad input could abort it or pass (fixed in 27546c6 and 7335706). Each time the three
variants were rebuilt with unchanged constraints. Each batch 4 bitstream differs from its e35987d counterpart in 7 bytes,
all digits of the build date and time in the file header.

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
| b685634 prod vs enrol, prod vs keyleak | 0, 0 |
| e35987d vs b685634: prod, enrol, keyleak | 0, 0, 0 |
| Control: e240328 prod vs enrol, prod vs keyleak (failed batch) | 1, 1: ring 7 net 2, route |

Earlier comparisons, in `results/r3/e35987d_20261212T155155Z_controls/ring_compare.txt`:

| Pair | Nets that differ, of 51 |
|---|---|
| Control: 968e887 prod vs enrol (`u_ref` unlocked) | 3, all `u_ref` |
| 968e887 prod vs e35987d prod | 3, all `u_ref` (it was moved) |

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

- Use only the prod and enrol bitstreams above. The 968e887, fa8d5e2, e240328, 771de1e and e35987d bitstreams are superseded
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

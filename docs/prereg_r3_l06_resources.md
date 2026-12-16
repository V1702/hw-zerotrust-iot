# L-06 R3 rebuild: registration of the POST-ROUTE resource checks

Issue #7, PR #105. Docs-only commit, made before the three builds it governs. Review of 960ca5e asked for per-row
evidence and for `keyleak`; two checks are new and one is wider. No existing target changes.

- Code path: `verify_r3.py --stages resources` (`stage_resources`) at 533e7e2.
- Data: `prod`, `enrol` and `keyleak` from `vlsi/r3/syn/build_r3.tcl`, all built on the commit that adds this file.
- The 968e887 and fa8d5e2 builds of this PR were seen before this registration. They have another reference-ring
  placement and are not judged here.

| Check | Target (prod, enrol AND keyleak) | New? |
|---|---|---|
| `post_route_builds_all_variants` | WNS >= 0, WHS >= 0, LUTs <= 24,450, bitstream hash equals its provenance, built clean at HEAD | new; was prod only |
| `puf_ring_loops_locked_all_variants` | 51 LUTs, every pin and every listed route match | unchanged since fa8d5e2 |
| `ring_loops_identical_all_variants` | 0 of 51 loop nets differ in LOC, BEL, pins, loads or full route | new |
| `ro_crossings_constrained_all_variants` | 85 of 85 classes; now also re-judged from one committed row per class | wider |

These checks are deterministic, so there is no sampling error. Operating characteristic:
`tests/unit/test_r3_resources.py`. The good build passes; for each rule and each variant one bad value fails, and passes
once only that rule is disabled.

A missed target is recorded as FAIL. Any further constraint change is then a new commit with a new batch.

## Batch 2

The first batch, at e240328, is FAIL and is kept as `results/r3/e240328_20261212T103917Z.json`. One check missed its
target: `ring_loops_identical_all_variants`, 1 of 51 nets. Prod routed the counter-clock branch of ring 7 net 2
differently from enrol and keyleak. That net had no fixed route. Commit dead935 fixes it to the route that enrol and
keyleak used, which is also the route in the 968e887 and fa8d5e2 builds.

No target, check or test changes. Batch 2 is all three variants, built on the commit that adds this section, and it is
judged by every check above. 38 loop nets still have no fixed route, so the comparison can fail again; a miss is
recorded as FAIL.

## Batch 3

Round 2 of the review on PR #105 (review of 8e0e675) showed that the gate passed on incomplete input, and that batches
1 and 2 were registered without a linked owner approval. The batch 2 result (771de1e, PASS) is kept and superseded by
batch 3.

No target is loosened. Four checks now also fail on missing input:

| Check | Added requirement, for prod, enrol and keyleak |
|---|---|
| `ro_crossings_constrained_all_variants` | the 85 rows are exactly rings 0-16 x the 5 named classes; every column present and filled |
| `ring_loops_identical_all_variants` | ring, net, LOC, BEL, pins, loads and route columns all present and filled |
| `post_route_reports_committed` | all 8 reports and 2 exports of each variant present and not empty |
| `post_route_builds_all_variants` | the routed checkpoint is present and not empty |

- Code path: `verify_r3.py --stages resources` at 172384c. The full suite was run alone on that tree before the commit.
- Data: all three variants, rebuilt on the commit that adds this section. Constraints are those of batch 2.
- Seen before this registration: the batch 2 builds, judged with the new code, meet every rule except "built at HEAD".
- Operating characteristic: deterministic checks, no sampling error. `tests/unit/test_r3_resources.py` shows for each
  added requirement that the good build passes, the incomplete one fails, and it passes once only that requirement is off.
- Reviewer review: round 2 on PR #105. Owner approval: [on #7](https://github.com/V1702/hw-zerotrust-iot/issues/7#issuecomment-7653528621), given before the builds.

A missed target is recorded as FAIL.

## Batch 4

Registered 2026-12-13, before its builds; criteria frozen. Reviewer review of this section at 06332a8:
[accepted with one note](https://github.com/V1702/hw-zerotrust-iot/pull/105#pullrequestreview-6318241217). Owner approval:
[on #7](https://github.com/V1702/hw-zerotrust-iot/issues/7#issuecomment-7667178519). The builds are made on the commit that adds this paragraph.

Round 3 of the review on PR #105 (review of 41aedcc) showed that an empty or malformed export raised an exception before
any check ran, so no FAIL was recorded. The review of the first draft (e3710ee) found two more such aborts, and boolean
measurements that passed. The batch 3 result (e35987d, PASS) is kept; batch 4 supersedes it once stamped.

No target is loosened. Changes:

| Check | Change |
|---|---|
| `post_route_inputs_readable` (new) | for prod, enrol and keyleak: build record, provenance and both exports can be read and parsed; each export has exactly its expected columns, none repeated; the 16 counts in the build record are integers, WNS, WHS and BRAM tiles are finite numbers, and `ro_loc_locked` is a boolean. A miss names the variant and the file |
| every line judged from the build record | a missing or wrong-typed field is FAIL, not an exception or a pass. Prod's build record missing while another variant has one is FAIL; it was NOT-DONE. No build at all stays NOT-DONE in the stage; a standalone `--stages resources` run then still stops with an error at the stale-stamp control, because there is no JSON to alter |
| `post_route_reports_committed`, checkpoint, bitstream | a file that exists but cannot be read counts as missing |
| `ring_loops_identical_all_variants` | a table without exactly the seven columns is FAIL |
| `ro_crossings_constrained_all_variants` | exactly the nine columns; slack and requirement are finite numbers, requirement > 0 |
| `puf_ring_placement_locked`, bitstream hash | the lock flag must be exactly `true`; a missing bitstream no longer equals a null provenance hash |
| any other exception in the stage | recorded as a FAIL line, and the batch is still stamped |

- Code path: `verify_r3.py --stages resources` at 7335706. The full suite was run alone on that tree before the commit:
  2699 passed, 77 skipped, 0 failed.
- Data: all three variants, rebuilt on the registration commit. Constraints are those of batches 2 and 3. All checks above
  apply.
- Seen before this registration: the e35987d builds, judged by this code with HEAD pinned to e35987d, pass all 12
  resource lines.
- Operating characteristic: deterministic checks, no sampling error. `tests/unit/test_r3_resources.py` has, for each
  change, a bad input that must FAIL. The good batch, unreadable files, unexpected columns and boolean measurements also go
  through `main()`: the good batch returns 0 and stamps PASS, the others return 1 and stamp FAIL.
- Not checked: the contents of the 8 `.rpt` reports and of the checkpoint, only that they can be read and are not empty.
  The FF, BRAM and DSP budgets and the value of `ro_loc_locked` are judged for prod only, as before.

A missed target is recorded as FAIL.

## Batch 5

Drafted 2026-12-16, before its builds. C-42 (#116, PR #117, merged as 0f8bd3c) changes `xadc_r3.sv` and the generated
`r3_consts.svh`, so the batch 4 bitstreams do not contain the DRP watchdog. Batch 4 is kept and is superseded only by a
batch 5 PASS.

No target, check, test, constraint or build script changes. All checks of batch 4 apply.

- Code path: `verify_r3.py --stages resources` at 0f8bd3c.
- Data: `prod`, `enrol` and `keyleak`, built one at a time on the commit that records the owner approval of this section.
- Seen before this draft: the batch 4 results, the dead XADC boots on 90aae4d3, and a yosys estimate for the change
  (+19 LUT, +16 FF in `xadc_r3`). No Vivado build of this RTL has been made.
- Operating characteristic: unchanged, deterministic checks.

Reported, and a stop condition: each new `r3_<variant>_ring_loops.txt` is compared with the b685634 prod export (LF
sha256 `09346445e6879754f5614de6b0e429940c61c0f2156119bf0ba2adde95dabd72`). This is not a new pass rule for the batch: 38
loop nets have no fixed route and may move. If any net differs, the difference is recorded and no bitstream of this batch
is programmed until the owner has ruled on the PUF and calibration lineage.

A missed target is recorded as FAIL.

Owner approval of this section, before its builds: [on #118](https://github.com/V1702/hw-zerotrust-iot/issues/118#issuecomment-7762133717). The builds are made on the commit that adds this paragraph.

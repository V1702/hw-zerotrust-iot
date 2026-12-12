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

## Batch 4 (DRAFT: not registered, no build made)

Waits for the reviewer's review of this section and the owner's approval. The registration commit then replaces this
status with links to both, and the builds are made on that commit.

Round 3 of the review on PR #105 (review of 41aedcc) showed that an empty or malformed export raised an exception before
any check ran, so no FAIL was recorded. The batch 3 result (e35987d, PASS) is kept; batch 4 supersedes it once stamped.

No target is loosened. Three changes:

| Check | Change |
|---|---|
| `post_route_inputs_readable` (new) | build record, provenance and both exports of prod, enrol and keyleak are present, parse, and have every column; a miss names the variant and the file |
| every `post_route_*` and `puf_ring_*` line judged from the build record | a missing or wrong-typed field is FAIL, not an exception. Prod's build record missing while another variant has one is FAIL; it was NOT-DONE. No build at all stays NOT-DONE |
| `puf_ring_placement_locked`, bitstream hash | the lock flag must be exactly `true`; a missing bitstream no longer equals a null provenance hash |

- Code path: `verify_r3.py --stages resources` at 27546c6. The full suite was run alone on that tree before the commit:
  2584 passed, 77 skipped, 0 failed.
- Data: all three variants, rebuilt on the registration commit. Constraints are those of batches 2 and 3. All checks above
  apply.
- Seen before this registration: the e35987d builds, judged by the new code with HEAD pinned to e35987d, pass all 12
  resource lines.
- Operating characteristic: deterministic checks, no sampling error. `tests/unit/test_r3_resources.py` breaks the four input
  files in 14 ways, in each variant, and requires a FAIL naming that variant and file. Five of these also go through `main()`, which must write a
  stamped batch with OVERALL FAIL.
- Not checked: the contents of the 8 `.rpt` reports and of the checkpoint, only that they are present and not empty. FF,
  BRAM, DSP and `puf_ring_placement_locked` are judged for prod only, as before.

A missed target is recorded as FAIL.

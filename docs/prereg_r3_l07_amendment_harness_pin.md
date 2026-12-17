# L-07 (#8) amendment: harness pin for segment B1

Docs-only pin under D-13 and `docs/prereg_r3_l07_reverify.md` (ruling 8, corrections 14 and 15). Branch `L-07-r3-l07-board`.

| Field | Value |
|---|---|
| Segment (batch 4, superseded by the section at the end) | **B1 only** (ring lock, PUF enrolment, 20 boots). B2..B6 are not built (#111, C-41); each later stage gets its own smoke and its own pin. |
| Harness commit | `761804a842c4b04f36a0c86a72fc9f597c7f7968` (merge of PR #110, C-40, into `phase-r3-fixes`) |
| Restamped OC | `results/r3/761804a_20261215T070413Z_reverify_oc.json`, batch_nonce `e0cca227603ee0a3` |
| Superseded OC | `results/retired/91c6e12_20261214T142851Z_reverify_oc.json` (every entry identical except `git_sha` and `batch_nonce`) |
| Restamp environment | Python 3.13.14, numpy 2.4.2, scipy 1.17.1 |
| Bitstreams (L-06 batch 4, b685634) | prod `90aae4d388bdf94a74f020ad53a829c7c29cbd5316b004e05a4c6d5c1fe59c4a`; enrol `5f547b33789fca19ec3f7592f3f29e91725bef12617f7b1f021353b335dffe4f` |
| Board | serial 210292B578F2A |

## Board smoke (before this pin)

- Date: 2026-12-15 (UTC 06:11).
- Command: `python -m vlsi.r3.host.l07_session smoke` at the harness commit.
- Exit code: **0**.
- Output: outside the repo (`..\L07_smoke`), labelled **SMOKE - NOT EVIDENCE**. It judged nothing, led to no change of any rule, threshold or config, and is never reused.

## Rule

HEAD of the run checkout stays at the commit that adds this file, with no tracked change, until B1's last record. The harness refuses to start otherwise.

## Not covered

The harness does not record pre-registration blob hashes; this commit fixes them. No die-temperature or detector guard in B1.

## B1 on the batch 5 bitstreams (2026-12-16)

Replaces the table above for all further board data. See `docs/prereg_r3_l07_amendment_batch5_bitstream.md`.

| Field | Value |
|---|---|
| Segment (superseded by the section at the end) | B1 |
| Harness commit | `c8352e3e29edf51f3a8caa36b9da8f8e066574a1` (merge of PR #120 into `phase-r3-fixes`) |
| Restamped OC | `results/r3/b70e67c_20261216T130815Z_reverify_oc.json`, batch_nonce `31a40385a604ef91`; only the registered differences |
| Superseded OC | `results/retired/01c03ac_20261215T085041Z_reverify_oc.json` |
| Restamp environment | Python 3.13.14, numpy 2.4.2, scipy 1.17.1 |
| Bitstreams (L-20 batch 5, 2ec0141) | prod `98d7590dd5f4ea264a65ae7c0dd4793da0374de6fc6351977dc7db8dfe09207b`; enrol `ab76d3423833da98498f391e805053c827018dbf0d1a768932a61a35ce2efa9b` |
| Board | serial 210292B578F2A |

Board smoke before this pin: 2026-12-16 (UTC 10:21), `python -m vlsi.r3.host.l07_session smoke B1` at b70e67c (a docs-only commit
on the harness commit), exit code 0, output outside the repo, **SMOKE - NOT EVIDENCE**, judged nothing and is never reused.
The rule and the "Not covered" note above apply unchanged.

## B2 on the batch 5 bitstreams (2026-12-17)

Replaces the tables above for all further board data. B1 is complete on these bitstreams and is not pinned here.

| Field | Value |
|---|---|
| Segment | B2 |
| Harness commit | `81460e2a62506d714478b6244030cede87d98f32` (merge of PR #123 into `phase-r3-fixes`) |
| Restamped OC | `results/r3/b7c07ed_20261217T072316Z_reverify_oc.json`, batch_nonce `ee1925140c97743d`; only the registered differences |
| Superseded OC | `results/retired/b70e67c_20261216T130815Z_reverify_oc.json` |
| Restamp environment | Python 3.13.14, numpy 2.4.2, scipy 1.17.1 |
| Bitstreams (L-20 batch 5, 2ec0141) | prod `98d7590dd5f4ea264a65ae7c0dd4793da0374de6fc6351977dc7db8dfe09207b`; enrol `ab76d3423833da98498f391e805053c827018dbf0d1a768932a61a35ce2efa9b` |
| Board | serial 210292B578F2A |

Board smoke before this pin: 2026-12-17 (UTC 04:35), `python -m vlsi.r3.host.l07_session smoke B2` at the harness commit, exit code 0,
output outside the repo, **SMOKE - NOT EVIDENCE**, judged nothing and is never reused. Two earlier attempts the same morning
ended with exit code 4 on the first programming (no device on the JTAG chain; then Vivado exiting in `open_hw_manager`), with
no code change between the three.
The rule and the "Not covered" note above apply unchanged.

# L-07 (#8) amendment: harness pin for segment B1

Docs-only pin under D-13 and `docs/prereg_r3_l07_reverify.md` (ruling 8, corrections 14 and 15). Branch `L-07-r3-l07-board`.

| Field | Value |
|---|---|
| Segment | **B1 only** (ring lock, PUF enrolment, 20 boots). B2..B6 are not built (#111, C-41); each later stage gets its own smoke and its own pin. |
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

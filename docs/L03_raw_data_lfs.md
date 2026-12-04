# L-03: raw hardware data staged in Git LFS

Issue #4. Data only; no analysis, no gate, no verdict. Revised after review REJECT
on PR #59 (round 1 fix list items 1-3; round 2 item 1 and the CI record).

## Scope: board-measured raw files only

Only files written by a board session (MEASURED-HW) are in scope. The following were
removed from this PR after review because they are not raw hardware files: verify_r3
`formal.json` / `sim.json` / `cdc.json` / `resources.json`, the alarm-witness
simulation replay (VCD, Yosys logs, scripts), the PUF loop-identity route dumps
(Vivado post-route, scripts), and the drift OC checkpoints in `r3_drift_raw/ckpt/`
(SW-SYNTHETIC).

## What is in LFS (branch tip)

| Set | Files | Source |
|---|---|---|
| Laptop-only raw run files (`hw_*.json`, `freeze_partial.json`, `step1a_summary.json`) | 24 | new |
| HL capture calibration runs (`vlsi/reports/r1_hlcap_calib/`) | 7 | moved to LFS at the tip |
| **Total in LFS** | **31** | 280,123,245 bytes (267.1 MiB) |

**25 manifested files are plain git, not LFS** (round 2 rulings, see below): the R1 capture
and the 24 files that tests read (drift smoke + leg 1, check C, check D calib, Phase A regime char,
5 rule-v2 calibrations, 14 `factor3_runs` CSVs). They are byte-identical to `phase-r3-fixes`
and keep `-text` in `.gitattributes` (the R1 capture got its own `-text` line in `b440a16`; without it a Windows
`autocrlf=true` checkout converted it to CRLF and its manifest hash failed). CI checks out without LFS, and pointers for these files
failed 56 tests, so they stay plain; the manifest still lists them with the same hashes.

`results/r1/522def7_diag_capture_raw.json` (261,071 bytes) is also plain git. `results/` is append-only (PR_ACCEPTANCE E1; CI fails a modified path
there), so the file keeps its original plain blob, byte-identical to
`origin/phase-r3-fixes`. The first revision had converted it to a pointer; that
conversion was reverted in `af409bc` + `24e716c`. Its LFS object stays stored (see Quota).

Moved files keep their exact committed bytes: each was written from its git blob
before being re-added through LFS. History was not rewritten: the old plain blobs
stay in earlier commits; only the tip stores pointers.

A clone without `git lfs` gets pointer files for these paths. Tests and analysis code
that read them (`factor3_runs`, check D, leg 1) need `git lfs pull` first.

## Manifests

- `results/r3/L03_raw_SHA256SUMS`: 56 lines, `sha256sum` format, one per manifested
  file (31 in LFS, 25 plain git).
  The leg 1 entry equals the registered `results/r3/drift_raw_manifest.jsonl` hash
  (`1aa050fc...`).
- `results/r3/L03_withheld_SHA256SUMS`: 21 lines, see "Withheld". Hashes only.

Verify in a clean clone:

    git -c core.autocrlf=false clone --branch L-03-lfs-raw-data <repo> d && cd d
    git lfs pull
    sha256sum -c results/r3/L03_raw_SHA256SUMS

Because every manifested file is `-text` (LFS or plain), and `results/` has its
own `-text` rules, checkouts no longer convert their line endings, whatever `core.autocrlf` is set to. The two manifests are
`text eol=lf`, so `sha256sum -c` reads them on a Windows `autocrlf=true` checkout too.

## Quota

GitHub LFS free tier: 1 GB storage, 1 GB bandwidth per month.

- Storage: the tip holds 267.1 MiB. Objects pushed by earlier revisions of this PR
  (the removed simulation files, the reverted R1 capture, and the 24 legacy files kept plain) stay stored too: about
  462 MB counted across all commits on the branch.
- Bandwidth: one full `git lfs pull` is 267.1 MiB, so about three full pulls a month
  fit. Use `git lfs pull --include=<path>` to fetch one set.
- No single file is over quota (largest 82.1 MB,
  `vlsi/reports/r3_cm_check_raw/hw_calibration.json`). Nothing needs a release
  asset or an external store now. If storage passes ~800 MB, move a closed phase's
  raw set to a release asset and keep its sha256 lines in these manifests.

## Withheld (owner ruling needed)

21 files are not pushed: every `hw_enrolment.json` and `hw_puf_reliability.json` in
the raw dirs. They hold raw per-boot PUF ring-oscillator counts. These counts are the
device's PUF response and the input to key derivation. The production design
deliberately exposes no raw-count interface. PR_ACCEPTANCE A forbids adding keys.
Their sha256 hashes are in `L03_withheld_SHA256SUMS`, so the files can be checked
later. A store for them (restricted storage, or LFS if the owner rules them
test-grade) needs the owner's decision.

## Not done

- 18 stale-SHA stamp JSONs next to the raw dirs (`results/r3/<sha>_<utc>*.json`)
  were not pushed: they would fail strict stamp validation.
- `vlsi/reports/tvla_*.json` are analysis outputs, not raw captures; not listed.
- `data/real_traces/ASCAD_*.h5` is a public third-party dataset; not pushed.

## Owner rulings (2026-12-04)

1. **PUF withheld files: restricted store.** The 21 files go to an encrypted archive
   outside GitHub, on a private drive held by the owner. Git keeps only
   `results/r3/L03_withheld_SHA256SUMS`. After restoring, check them with
   `sha256sum -c results/r3/L03_withheld_SHA256SUMS`.
2. **LFS quota: partial pulls.** No data pack. Fetch one set at a time, for example
   `git lfs pull --include="vlsi/reports/r3_drift_leg1_*"` or
   `git lfs pull --include="vlsi/reports/factor3_runs/**"`. A full `git lfs pull`
   (267.1 MiB) is for phase close only.
3. **CI: owner waiver for this PR (A6 only).** The ruling was recorded on the premise
   that CI is off. It is not: see the next section. The waiver does not cover
   PR_ACCEPTANCE E1/E2, and it needs re-confirming against the facts below.

## What CI actually did on this PR (run 47290894183, head `6ac1af0`)

The C-01 workflow (`ci.yml` on `phase-r3-fixes`) runs on every PR. It checks out with
`lfs: false`, so every LFS path is a pointer file in CI.

- `lint-stamps`: **failed** at the append-only step. `results/r1/522def7_diag_capture_raw.json`
  was a modified path. Fixed by `24e716c`. The stamp step after it did not run, and
  will fail: see "Stamps on archived raw files".
- `suite` shards 0, 1, 2: all three **failed**, each with the same totals,
  61 failed, 1757 passed, 66 skipped, 10 errors (557 s, 595 s, 587 s). Each shard
  collected 1892 items, the whole suite, because the PR head has no
  `scripts/ci/shard.py` (C-01 landed on `phase-r3-fixes` after this branch was cut),
  so the shard list was empty.
- 56 of those failures are caused by this PR. They are tests that read paths converted
  to LFS: at head with pointers, the 23 test files that reference those paths give
  56 failed, 562 passed, 5 skipped. At the merge-base (`8ccfc6c`) the same files give
  621 passed, 2 skipped, 0 failed. At head with the 24 converted files replaced by
  their base bytes (each hash-checked against `L03_raw_SHA256SUMS`): 621 passed,
  2 skipped, 0 failed. The failure is the pointers, nothing else.
- The remaining failures and errors (missing `config/r3_benign_gate.json`, `ca.env`,
  deployed-host preflight) are environmental and are not caused by this PR.

## Stamps on archived raw files

`ci.yml` runs `validate_stamps --data-commits-ok` on every added `results/*.json(l)` and
`vlsi/reports/*.json(l)`. The 24 newly added raw captures were written before stamps
existed. With LFS hydrated the validator exits 1 (`no git_sha; no batch_nonce`: the
SHA sits under `evidence`, not at top level). With pointers, as in CI, it crashes with
a JSON decode error. Stamping them would change their bytes and break the manifest
hashes; excluding them would weaken the guard. Neither was done. Their integrity record
is `L03_raw_SHA256SUMS`. Owner decision needed.

## Round 2 rulings applied (owner instruction: proceed with the best option)

- **(d) Pointer-caused test failures: legacy test-read files stay plain git.** 24 files restored from
  base (`8df40c4`), rule change in `45cfbec`. Evidence: at head with pointers 56 failed; at base and at head
  with base bytes, 621 passed 0 failed on the 23 test files that reference those paths.
- **(a) Stamps on archived raw captures: E2 waived for this PR only.** The 24 new `hw_*.json` captures
  predate stamps. Integrity record: `L03_raw_SHA256SUMS`. Follow-up (separate issue, C-01 file set): the
  validator skips paths listed in a hash manifest whose sha256 matches, with a negative test (listed file with a
  wrong hash still fails). Until then this PR's stamp check stays red by design.
- **(e) Branch merged with `phase-r3-fixes`** (merge commit, no rewrite) so CI shards correctly.

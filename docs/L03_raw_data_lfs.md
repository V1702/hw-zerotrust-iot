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

Every clone gets pointer files for these paths, with or without `git lfs`: the committed
`.lfsconfig` sets `lfs.fetchexclude = *` (round 3), so no checkout downloads an LFS
object. Code that reads an LFS-backed file pulls that path first, for example one
HL calibration run, or the whole set:

    git lfs pull -I "vlsi/reports/r1_hlcap_calib/run01.json" -X ""
    git lfs pull -I "vlsi/reports/r1_hlcap_calib/**" -X ""

`-X ""` clears the default exclude for that one command; without it nothing is fetched.
The files that tests read (`factor3_runs`, check D, leg 1) are plain git (see above) and
need no pull.

## Manifests

- `results/r3/L03_raw_v2_SHA256SUMS`: **the current manifest.** 56 lines, `sha256sum`
  format, one per manifested file (31 in LFS, 25 plain git).
  The leg 1 entry equals the registered `results/r3/drift_raw_manifest.jsonl` hash
  (`1aa050fc...`).
- `results/r3/L03_raw_SHA256SUMS`: historical, the 114-line first manifest (d00d348),
  kept byte-identical because `results/` is append-only. It still lists the 65 files
  withdrawn in round 3; do not `sha256sum -c` it.
- `results/r3/L03_withheld_SHA256SUMS`: 21 lines, see "Withheld". Hashes only.

Verify in a clean clone (a full pull is 267.1 MiB of the 1 GB monthly bandwidth: only
at phase close, or pull one set with `-I` and check its lines):

    git -c core.autocrlf=false clone --branch L-03-lfs-raw-data <repo> d && cd d
    git lfs pull -I "*" -X ""
    sha256sum -c results/r3/L03_raw_v2_SHA256SUMS

Because every manifested file is `-text` (LFS or plain), and `results/` has its
own `-text` rules, checkouts no longer convert their line endings, whatever `core.autocrlf` is set to. The two manifests are
`text eol=lf`, so `sha256sum -c` reads them on a Windows `autocrlf=true` checkout too.

## Quota

GitHub LFS free tier: 1 GB storage, 1 GB bandwidth per month.

- Storage: the tip holds 267.1 MiB. Objects pushed by earlier revisions of this PR
  (the removed simulation files, the reverted R1 capture, and the 24 legacy files kept plain) stay stored too: about
  462 MB counted across all commits on the branch.
- Bandwidth: one full pull is 267.1 MiB, so about three full pulls a month fit. The
  repo is public since 2026-12-07, so strangers' downloads count too; `.lfsconfig`
  stops every default clone from downloading (strangers included, unless they override
  it). Pull one set with `git lfs pull -I "<path>" -X ""`. CI never pulls LFS.
- No single file is over quota (largest 82.1 MB,
  `vlsi/reports/r3_cm_check_raw/hw_calibration.json`). Nothing needs a release
  asset or an external store now. If storage passes ~800 MB, move a closed phase's
  raw set to a release asset and keep its sha256 lines in these manifests.

## Withheld (ruled 2026-12-04; archive made 2026-12-07)

21 files are not pushed: every `hw_enrolment.json` and `hw_puf_reliability.json` in
the raw dirs. They hold raw per-boot PUF ring-oscillator counts. These counts are the
device's PUF response and the input to key derivation. The production design
deliberately exposes no raw-count interface. PR_ACCEPTANCE A forbids adding keys.
Their sha256 hashes are in `L03_withheld_SHA256SUMS`, so the files can be checked
later. Store: owner-held encrypted archive outside GitHub (ruling 1 below; evidence in
"Current status").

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
   `git lfs pull -I "vlsi/reports/r1_hlcap_calib/**" -X ""` (since round 3 `.lfsconfig`
   excludes everything, so the `-X ""` is required). A full pull
   (`git lfs pull -I "*" -X ""`, 267.1 MiB) is for phase close only.
3. **CI: owner waiver for this PR (A6 only).** Historical: recorded on the premise that
   CI is off. It was not (next section), and CI is green on the current head (see
   "Current status"); no waiver remains open.

## Historical, round 1: what CI did on this PR (run 47290894183, head `6ac1af0`)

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

## Historical, round 1: stamps on archived raw files (resolved by C-33, #81)

`ci.yml` runs `validate_stamps --data-commits-ok` on every added `results/*.json(l)` and
`vlsi/reports/*.json(l)`. The 24 newly added raw captures were written before stamps
existed. With LFS hydrated the validator exits 1 (`no git_sha; no batch_nonce`: the
SHA sits under `evidence`, not at top level). With pointers, as in CI, it crashes with
a JSON decode error. Stamping them would change their bytes and break the manifest
hashes; excluding them would weaken the guard. Neither was done. Their integrity record
was `L03_raw_SHA256SUMS` (now `L03_raw_v2_SHA256SUMS`). Resolved: C-33 checks them by
manifest sha256, and `lint-stamps` is green on the current head.

## Round 2 rulings applied (owner instruction: proceed with the best option)

- **(d) Pointer-caused test failures: legacy test-read files stay plain git.** 24 files restored from
  base (`8df40c4`), rule change in `45cfbec`. Evidence: at head with pointers 56 failed; at base and at head
  with base bytes, 621 passed 0 failed on the 23 test files that reference those paths.
- **(a) Stamps on archived raw captures: E2 waived for this PR only.** The 24 new `hw_*.json` captures
  predate stamps. Integrity record: `L03_raw_SHA256SUMS`. Follow-up (separate issue, C-01 file set): the
  validator skips paths listed in a hash manifest whose sha256 matches, with a negative test (listed file with a
  wrong hash still fails). Historical: that follow-up is C-33 (#81, merged `be61899`); the
  waiver closed when `lint-stamps` went green on this PR (see "Current status").
- **(e) Branch merged with `phase-r3-fixes`** (merge commit, no rewrite) so CI shards correctly.

## Round 3 (2026-12-07): base rule RC-R3-13, LFS default, waiver closing check

- **New base rule.** After round 2, C-32 (RC-R3-13) made `lint-stamps` check every commit of a
  PR into `phase-*`. A throwaway merge with the base failed on 66 paths edited or removed in
  `dc8c801` (round-1 fix 1).
- **65 files withdrawn** by owner ruling (comment linked as `authority` in
  `results/retired/L03_scope_cut_dc8c801.json`). `kept_at` fbb9e75 still holds all of them
  byte-for-byte. None is on the base.
- **Manifest.** A withdrawal never excuses an edit, so `L03_raw_SHA256SUMS` is back to its d00d348
  bytes and the 56-line manifest is `L03_raw_v2_SHA256SUMS`, same bytes as at round 2.
- **`.lfsconfig`** (`lfs.fetchexclude = *`): no clone downloads LFS by default. Tested on a local
  clone: without it the checkout fetched the object, with it the pointer stayed, and
  `git lfs pull -I <file> -X ""` fetched exactly that file.
- **E2 waiver closing check:** #80 (C-33) merged, then `lint-stamps` green on this PR's head.
  C-33 accepts an LFS pointer only if a committed `*_SHA256SUMS` lists its path with the
  pointer's sha256 (no download). Evidence before C-33 merged: the throwaway merge with C-33's
  precheck printed `stamps: 24 LFS pointer(s) match a committed sha256 manifest`, `VALIDATOR PASS`,
  `PRECHECK OK`.

## Current status (round 3 response, 2026-12-07)

Everything above marked "Historical" is superseded by this section.

| Item | Status | Evidence |
|---|---|---|
| Current manifest | `results/r3/L03_raw_v2_SHA256SUMS`, 56 entries (31 LFS, 25 plain git). The 114-entry `L03_raw_SHA256SUMS` is historical (65 of its paths withdrawn) | this file, "Manifests" |
| E2 waiver | **closed**: C-33 (#81) merged as `be61899`; `lint-stamps` green on this PR | PR comment 7475485889 |
| CI on this PR's head | `lint-stamps`, `suite (0)`, `suite (1)`, `suite (2)` green | checks on the PR head |
| Nightly jobs on the exact base | RTL, Formal and Docker green on `phase-r3-fixes` | PR comment with run links (round 3 response) |
| (b) Encrypted archive of the 21 withheld PUF files | **done** by the owner: AES256 gpg, sha256 `4f2de326...fe911`, round trip 21/21 OK, two private copies | PR comment 7476395201 |
| (c) Laptop full suite, run alone, Docker up | 2,130 passed, 5 failed, 4 errors, 60 skipped. The 9 non-passes are environment (worktree has no deployed `certs/`; Windows file name with `"`), none in files this PR changes. Where they are covered: the 7 launcher cases pass in Nightly Docker; the quoted-path case passes in Linux CI; the P4.6 preflight case needs the deployed checkout and has no CI run | PR comment 7477896903 (replaces 7477043535); fix tracked in #84 (C-34), due before R3 close |

# L-03: raw hardware data staged in Git LFS

Issue #4. Data only; no analysis, no gate, no verdict. Revised after review REJECT
on PR #59 (fix list items 1-3).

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
| R3 raw already in plain git: drift smoke + leg 1, check C, check D calib, Phase A regime char, 5 rule-v2 calibrations | 10 | moved to LFS at the tip |
| HL capture calibration runs (`vlsi/reports/r1_hlcap_calib/`) | 7 | moved to LFS at the tip |
| R1 diagnostic capture (`results/r1/522def7_diag_capture_raw.json`) | 1 | moved to LFS at the tip |
| TVLA raw campaign CSVs (`vlsi/reports/factor3_runs/`, incl. `rejected/`) | 14 | moved to LFS at the tip |
| **Total** | **56** | 456,323,104 bytes (435.2 MiB) |

Moved files keep their exact committed bytes: each was written from its git blob
before being re-added through LFS. History was not rewritten: the old plain blobs
stay in earlier commits; only the tip stores pointers.

A clone without `git lfs` gets pointer files for these paths. Tests and analysis code
that read them (`factor3_runs`, check D, leg 1) need `git lfs pull` first.

## Manifests

- `results/r3/L03_raw_SHA256SUMS`: 56 lines, `sha256sum` format, one per LFS file.
  The leg 1 entry equals the registered `results/r3/drift_raw_manifest.jsonl` hash
  (`1aa050fc...`).
- `results/r3/L03_withheld_SHA256SUMS`: 21 lines, see "Withheld". Hashes only.

Verify in a clean clone:

    git -c core.autocrlf=false clone --branch L-03-lfs-raw-data <repo> d && cd d
    git lfs pull
    sha256sum -c results/r3/L03_raw_SHA256SUMS

Because every manifested file is in LFS (`-text`), checkouts no longer convert
their line endings, whatever `core.autocrlf` is set to. The two manifests are
`text eol=lf`, so `sha256sum -c` reads them on a Windows `autocrlf=true` checkout too.

## Quota

GitHub LFS free tier: 1 GB storage, 1 GB bandwidth per month.

- Storage: the tip holds 435.2 MiB. Objects pushed by the first revision of this PR
  (the removed simulation files) stay stored too: about 462 MB counted across all
  commits on the branch.
- Bandwidth: one full `git lfs pull` is 435.2 MiB, so about two full pulls a month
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
   (435.2 MiB) is for phase close only.
3. **CI: owner waiver for this PR.** `ci.yml` stays off; enabling CI is tracked
   separately as C-01. Evidence for this PR is the laptop suite and the clean-clone
   checks posted on the PR.

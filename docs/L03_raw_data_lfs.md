# L-03: laptop-only raw hardware data staged in Git LFS

Issue #4. Data only; no analysis, no gate, no verdict.

## What was moved

| Set | Files | Bytes | Where |
|---|---|---|---|
| Laptop-only raw run dirs (new) | 96 | 285,757,485 (272.5 MiB) | Git LFS |
| Raw hardware files already in plain git | 18 | 175,699,265 (167.6 MiB) | git blobs (unchanged) |

LFS paths (`.gitattributes`): `vlsi/reports/r3_*_raw/**`, `results/r3/*_raw/**`,
`results/r3/*_alarm_witness/**`, `results/r3/*_puf_loop_identity/**`.

Already in plain git before this change and listed in the manifest: drift smoke and
leg 1, check C, check D calibration, Phase A regime characterisation (`vlsi/reports/r3_*.jsonl`),
rule-v2 calibrations, HL capture calibration runs (`vlsi/reports/r1_hlcap_calib/`) and
the R1 diagnostic capture. They stay as plain blobs: moving them would rewrite history.

## Manifest

`results/r3/L03_raw_SHA256SUMS`, 114 lines, `sha256sum` format. Hashes are of the
committed bytes (blob bytes for plain-git files, original bytes for LFS files).
The leg 1 entry equals `results/r3/drift_raw_manifest.jsonl` (1aa050fc...).

Verify in a clean clone:

    git -c core.autocrlf=false clone <repo> && cd <dir>
    git checkout L-03-lfs-raw-data && git lfs pull
    sha256sum -c results/r3/L03_raw_SHA256SUMS

On a Windows checkout with `core.autocrlf=true`, 11 older plain-git files
(R1 HL calibration, R1 diag capture, check C, check D calib, regime char) are
CRLF-converted on checkout and fail the check. Clone with `core.autocrlf=false`.

## Quota

GitHub LFS free tier: 1 GB storage, 1 GB bandwidth per month. This change uses
272.5 MiB of storage; each full `git lfs pull` uses 272.5 MiB of bandwidth, so about
three full pulls a month fit. No single file is over quota (largest 82.1 MB,
`vlsi/reports/r3_cm_check_raw/hw_calibration.json`); nothing needs a release asset
or an external store now. If later raw sets push storage past ~800 MB, move closed
phases' raw dirs to a release asset per phase and keep their sha256 lines here.

## Withheld (owner ruling needed)

21 files were NOT pushed: every `hw_enrolment.json` and `hw_puf_reliability.json`
in the raw dirs. They hold raw PUF ring-oscillator counts, which are the input to
device key derivation. PR_ACCEPTANCE A forbids adding keys; these files are not
in the manifest. If the owner rules them test-grade and pushable, add them in a
follow-up data commit with their own sha256 lines.

## Not done

- Stamp JSONs next to the raw dirs (`results/r3/<sha>_<utc>*.json`, 18 files)
  were not pushed: they are stale-SHA stage files and would fail strict stamp
  validation. Their raw dirs are pushed.
- TVLA outputs (`vlsi/reports/tvla_*.json`) are analysis results already in git,
  not raw captures; not listed.
- `data/real_traces/ASCAD_*.h5` is a public third-party dataset; not pushed.

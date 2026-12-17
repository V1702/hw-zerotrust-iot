# L-07 amendment: the batch 5 bitstreams

2026-12-16, before any L-07 judged data on these bitstreams. Issue #8, harness issue #111.

## Change

L-07 moves from the L-06 batch 4 bitstreams to batch 5, which contains the C-42 XADC DRP watchdog (#117). Batch 5 is
`results/r3/2ec0141_20261216T073749Z.json` (resources PASS, merged in #119).

| | Batch 4 | Batch 5 |
|---|---|---|
| prod | `90aae4d388bdf94a74f020ad53a829c7c29cbd5316b004e05a4c6d5c1fe59c4a` | `98d7590dd5f4ea264a65ae7c0dd4793da0374de6fc6351977dc7db8dfe09207b` |
| enrol | `5f547b33789fca19ec3f7592f3f29e91725bef12617f7b1f021353b335dffe4f` | `ab76d3423833da98498f391e805053c827018dbf0d1a768932a61a35ce2efa9b` |

Changed fields: the bitstream hashes and their source in `config/r3_reverify_l07.json`; the prod hash, and the text that
names it, in `config/r3_cm_check_c_v2.json` and `config/r3_cm_check_d_v2.json`; the two hashes asserted in
`tests/unit/test_reverify_l07.py`.

## Unchanged

Judges, thresholds, sample sizes, procedures, stop rules, board serial. The ring loop exports of batch 5 are
byte-identical to batch 4. `config/r3_drift_legs_v4.json` (L-08) and `config/r3_benign_24h.json` (L-09) are not changed
here.

## Consequences

- No result on 90aae4d3 counts for batch 5. B1 is run again, with a new enrolment, before B2.
- The OC file is restamped after this is merged and before the pin, as before every board day. No OC number is expected
  to change; a difference other than `git_sha` and `batch_nonce` is a STOP.

## Seen before this amendment

The B1 results and the B2 smoke on 90aae4d3, and the L-20 soak on 98d7590d (register 0x00C0 liveness only, 65 boots over
two runs). No calibration, fail-closed, nonce or Sysmon-pair data on batch 5.

## Correction to the restamp comparison (before the restamp)

The restamp line under "Consequences" is wrong as written: the OC file records `config_sha256` of its five configs, and
this amendment changes three of them, so it cannot differ in `git_sha` and `batch_nonce` only.

The restamp is compared with `results/r3/01c03ac_20261215T085041Z_reverify_oc.json`. It must differ in exactly these fields,
and any other difference is a STOP:

- `git_sha`, `batch_nonce`
- `config_sha256` of `r3_reverify_l07.json`: `f5ab05eba091...`
- `config_sha256` of `r3_cm_check_c_v2.json`: `585e5db76311...`
- `config_sha256` of `r3_cm_check_d_v2.json`: `863e3ea3af35...`

The three values are the sha256 of the files as merged in c8352e3. Seen before writing this: a `--dry` run of the restamp
at c8352e3 (output outside `results/`), which differed in exactly these fields, with every entry identical.

## OC restamp for B2 (before the restamp)

The restamp for the B2 pin is compared with `results/r3/b70e67c_20261216T130815Z_reverify_oc.json`. #123 moved the L-08 and
L-09 configs to the batch 5 prod bitstream, and the OC file records their hashes. It must differ in exactly these fields,
and any other difference is a STOP:

- `git_sha`, `batch_nonce`
- `config_sha256` of `r3_drift_legs_v4.json`: `6cba3d53a164...`
- `config_sha256` of `r3_benign_24h.json`: `808b434be2b1...`

The two values are the sha256 of the files as merged in 81460e2. Seen before writing this: a `--dry` run of the restamp
at 81460e2 (output outside `results/`), which differed in exactly these fields, with every entry identical.

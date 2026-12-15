# L-07 (#8) amendment: B1 restamp after a test-only commit

Follows `docs/prereg_r3_l07_amendment_harness_pin.md`. Docs only. No rule, threshold, config or harness code changed.

## What happened
After the pin, CI on the pin PR (#112) failed one test: `test_unbuilt_segments_and_missing_pin_are_refused` assumed that the pin doc does not exist in the repo, so it failed on every commit that holds the pin (reproduced locally on the pin commit and on the data branch). The fix is in `tests/unit/test_l07_session.py` only: the test points `PIN_DOC` at a missing path. It failed before the fix (1 failed, 14 passed) and passes after (15 passed).

## What B1 was run with (unchanged)
| Item | Value |
|---|---|
| Harness code (what the board ran) | `761804a842c4b04f36a0c86a72fc9f597c7f7968`, no `vlsi/` or `config/` file changed since |
| Pin commit (HEAD during B1) | `8c65020b3729188c72b00b5a1822131e82097962` |
| B1 batch nonce | `67ab413f3bd3b528` |
| Raw | `vlsi/reports/r3_l07_B1_90aae4d388bdf94a_20261215T071309Z.jsonl`, sha256 `7960c2b6b4ee781837d9e81167905402499ab9f4e3fb8add51aed0b6e441897e` (LFS; fetched again from the remote and re-verified) |

## What was redone, and why
The test commit is a non-data path, so the stamps taken at 761804a and 93f9014 became stale under RC-R3-10. Both were redone from unchanged inputs; the earlier files are kept with `superseded` records.

| Step | Result |
|---|---|
| OC restamp at `01c03ac658bc22a860ddfb540da32e0b85523083` | `results/r3/01c03ac_20261215T085041Z_reverify_oc.json`, batch_nonce `7b8478e43c1527f4`; every entry identical to the 761804a and 91c6e12 files except `git_sha` and `batch_nonce` (same Python 3.13.14, numpy 2.4.2, scipy 1.17.1). Supersedes `results/r3/761804a_20261215T070413Z_reverify_oc.json`. |
| B1 analysis rerun at `efd6026828a441a093ca23f27969faefe816e330` | `results/r3/efd6026_20261215T085220Z_l07_b1.json`, batch_nonce `9f7fc384a5dd149c`; identical to the 93f9014 analysis in every field except `git_sha` and `batch_nonce`; ring_lock PASS, puf_enrol PASS, puf_reliability PASS. Supersedes `results/r3/93f9014_20261215T075249Z_l07_b1.json`. |

## Also recorded (not a rule change)
- One host error in B1 at boot_06 (Vivado programming failed after 6.8 s, output ends in `^C`, cause not established), one resume, boots 06..19 completed afterwards. Programming runs with `-nolog -nojournal`, so no Vivado log exists for that failure; for B2..B6 (#111) the harness should keep Vivado's output when programming fails.
- `results/r3/L07_B1_SHA256SUMS` has no extension, which the stamp validator does not accept after a stamp; the B1 data therefore travels in a PR stacked on the pin PR.
- B2..B6 are not built (#111). Each stage needs its own smoke, restamp and pin; the lid-close action of the host was Sleep and Windows updates were not paused during B1 (owner waived both).

## Not covered
No planted-stale validator run was repeated; the full suite ran in CI.

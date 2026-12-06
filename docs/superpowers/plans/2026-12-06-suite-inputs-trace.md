# Task 3: what the unit suite reads (2026-12-06)

Method: a full `tests/` run (`ZT_CI=1`, as in CI) under a pytest plugin that records every file a test opens/stats and every `git` call (scratch tooling, not committed). Local env lacks `tensorflow`, so 78 tf-dependent tests could not run here (50 failed + 28 errors, identical before and after the experiment below); their reads are covered by the textual check instead.

## History-dependent tests (always run, never reused)
They call git against the real repo and depend on HEAD or history: `tests/security/test_tls_verification.py`, `tests/unit/test_r3_drift_legs.py`, `tests/unit/test_r3_stamp_fail_closed.py`, `tests/unit/test_r3_validate_stamps.py` (also at collection: `HEAD`, `HEAD~1`, root commit), `tests/unit/test_result_store_clean_tree.py`.
Reusable despite touching git: `test_r3_schr_v2/v3.py` (`git show <fixed old sha>:docs/schr.md`, immutable) and `test_settings.py` (`git check-ignore .env`, a function of the tracked tree).
Listed in `scripts/ci/check_inputs.json` as `suite.always_run`.

## Docs excluded from the suite hash
`suite` hashes every tracked file except `docs/superpowers/**` and any `.md` (outside `results/`) whose file name appears in no tracked source text (`.py .yml .sh .cjs .json ...`). A test that starts naming a doc changes a source file, so the doc counts again at once. 54 of 137 `.md` files qualify today; no test globs for `*.md`.

## Proof
Appended a line to all 54 excluded docs and re-ran the whole suite: **50 failed, 28 errors, 94 skipped, same as the unmutated run; passed 1733 -> 1739, the +6 being the new manifest tests added between the runs.** The failing files are the tensorflow-dependent ones only (ai_defense, ai_inference, triage_*, quarantine_queue, ...), none reads a doc. Docs-reading tests (`test_r3_schr_v2/v3`, PKI/HSM doc checks) stayed green with the docs changed.

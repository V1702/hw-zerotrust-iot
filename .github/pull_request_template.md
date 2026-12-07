Closes #<n> — backlog id **<ID>**.

<!-- docs/process/WORKFLOW.md §6 (on main): every section below is required. Write "none" rather than deleting one. -->

## Check table

| Target | Actual | Met? | Evidence tier | Note |
|---|---|---|---|---|
|  |  |  |  |  |

## Full suite (run alone)

<!-- passed / skipped / failed / errors counts. Every non-pass: exact cause, where it passes, and its tracking issue. -->

## Stamp validator

<!-- strict, planted-stale, and --data-commits-ok where relevant: output pasted verbatim. -->

## Negative checks

<!-- each guard shown failing with the guard disabled, plus its paired accepts-good case. -->

## Review findings

<!-- One row per review thread. The reviewer resolves a thread after verifying it; merge is blocked until all are resolved. "Outdated" alone is not proof. -->

| Finding | Fix SHA or evidence | Thread |
|---|---|---|
|  |  |  |

## NOT done / NOT checked

<!-- Before the first push: branch is up to date with phase-r3-fixes (git rev-list --count HEAD..origin/phase-r3-fixes = 0, or the base merged in), and python scripts/ci/precheck.py passed. Batch pushes (docs/CI.md MANDATORY). -->

CI plan: <what ran locally (precheck, tests), which CI checks will run for real vs reuse an earlier green result, and why>

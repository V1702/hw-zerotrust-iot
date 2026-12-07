# Workflow

How an issue becomes merged work. Applies to every contributor.

## 1. Roles

| Role | Does | Never does |
|---|---|---|
| Owner | Approves registrations, amendments and phase closes; merges PRs; runs Sprint L | — |
| Reviewer | Reviews each PR against PR_ACCEPTANCE.md and the evidence; writes fix lists | Approves its own work |
| Builder (any contributor) | Implements one issue per branch and PR | Merges; changes a registered criterion; touches the board from the cloud |

A builder's claims are not evidence. The reviewer checks them against the committed
results and command output pasted in the PR.

## 2. Picking up an issue

1. Take only issues in your execution lane: cloud builders take `exec:cloud`; laptop
   sessions take `exec:laptop`. Never take an issue labelled `blocked`.
2. Check `DEPENDENCIES.md` and the issue's "Depends on" links: every dependency must
   be closed. If not, pick another issue from the same or an earlier wave. Board issues
   run one at a time.
3. Claim it: assign yourself and comment `claimed` with the branch name. One builder per
   issue; two builders never work on the same files at once. Do not claim while a
   post-merge nightly check (§7.1) or a waiver closing check (§7.5) is open.
4. Read: this file, `DEPENDENCIES.md`, `PR_ACCEPTANCE.md`, `current_state.md`, and every doc the issue names.
5. If the issue turns out to need the board, Vivado or the deployed host, stop and
   comment; the owner moves it to Sprint L. Never simulate the board and call it a
   board result.

## 3. Branches and commits

- Cloud sessions start on an auto-named `claude/...` working branch. Never push it. Before
  the first commit, create `<issue-id>-<short-slug>` and push only that branch.
- Branch from the phase branch named in the issue (R3 work: `phase-r3-fixes`), never
  from or onto `main`. Name: `<issue-id>-<short-slug>`, e.g. `C-08-rebuild-rtl`.
- `main` changes only by an owner-approved merge from a phase branch at phase close.
- Conventional Commits. Author is the repo's configured identity. No AI attribution
  lines, trailers or footers anywhere.
- Run the full test suite alone before every code commit.
- CI (every branch, every session): follow `docs/CI.md` "MANDATORY" on the phase branch.
  Run `python scripts/ci/precheck.py` before every push, batch pushes, keep the
  proof-reuse steps in every workflow, and put a `CI plan:` line in every PR. Judge
  `lint-stamps` only on PR runs. Git LFS: never a bare `git lfs pull`; fetch only the
  paths you read with `git lfs pull -I "<path>" -X ""` (1 GB/month, repo public).
- Commit order when results are produced: (1) code and config (including
  `config/r3_amendments.json`, which the analysis path reads), (2) data alone,
  (3) docs. A registration commit contains docs only.
- Never rewrite published history. Never force-push a shared branch.
- `CLAUDE.md`, `AGENTS.md`, `.claude/`, `.codex/` and any other tool-instruction files
  stay out of the repo (they are in `.gitignore`).

## 4. Pre-registration flow (any check that produces evidence)

1. Draft the pre-reg as `docs/prereg_<phase>_<name>_DRAFT.md`: criterion, operating-
   characteristic check (P(PASS | true effect at the registered minimum) and
   P(PASS | null)), STOP/INCONCLUSIVE rules, sample sizes, run counts, board hours.
2. Code the OC check with unit tests that can fail. A gate that cannot fail, or cannot
   reasonably pass, is a defect.
3. Reviewer review, owner approval, then a registration commit (docs only) with the
   header: date, criteria frozen, analysis code path + SHA, OC result path + nonce,
   harness SHA.
4. Only then take data. FAIL or INCONCLUSIVE stops the run; no retry on that bitstream.
5. Corrections found before data exists are recorded as amendments (RC-<phase>-n) in
   `config/r3_amendments.json` (append-only).

## 5. Board sessions (Sprint L)

- Pre-flight checklist (`docs/r3_board_session_preflight.md`): board serial
  210292B578F2A, bitstream hash, registration SHA, detached harness,
  resume-from-checkpoint, STOP rules.
- No deployed-system change during the window; the PKI scheduled task must have run
  clean before the window starts and is never disabled.
- Raw files are hash-manifested at write time and pushed via Git LFS straight after
  the session so the cloud can analyse them. The cloud reads them per path (`git lfs pull -I "<path>" -X ""`),
  never with a full pull; CI checks them by their manifest sha256 (C-33).

## 6. Reporting in the PR

Every PR description contains, verbatim:

1. The issue it closes (`Closes #n`) and its backlog id.
2. A check table: target -> actual -> met? -> evidence tier -> note.
3. Full-suite result (passed / skipped / failed counts).
4. Stamp validator output (strict, planted-stale, and `--data-commits-ok` where
   relevant), pasted verbatim.
5. Every negative check shown failing with its guard disabled, and its paired
   accepts-good case.
6. What was NOT done or NOT checked.

## 7. Review and merge

1. CI must be green (C-01). Nightly jobs (C-02..C-04) must be green on the PR's base.
   A PR that adds a nightly job must be green on its own head; after merge, the job must
   be green on the phase branch (its push run or a manual run) before the next issue is
   claimed. First rollouts are covered by this rule and need no waiver.
2. The reviewer returns APPROVE / APPROVE WITH NOTES / REJECT with a fix list.
3. The owner merges (squash is not allowed when it would change stamped SHAs: use a
   merge commit or rebase-free fast-forward).
4. Close the issue with links to the result files.
5. An owner waiver of any rule here or in `PR_ACCEPTANCE.md` names its closing check (the
   command or run that closes it). Before the next issue is claimed, every open closing
   check is run and its output pasted on the PR or issue that granted the waiver. One open
   or failed check blocks new claims.

## 8. Phase close

A phase is done only when: the verify batch is all-PASS on a clean tree at one SHA;
every stage file is stamped `git_sha == HEAD` + batch_nonce and validated strictly
(planted stale file must fail); hardware raw data is re-analysed at close from the
hash-manifested raw files (RC-R3-5); every metric meets its target; results are
append-only; `current_state.md` is updated; a tag exists; and the owner approves.

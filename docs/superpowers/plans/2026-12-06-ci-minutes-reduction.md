# CI Minutes Reduction Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cut billed Actions minutes and wall time per PR review round with no loss of check accuracy, proven end to end before anything reaches `phase-r3-fixes`.

**Architecture:** One manifest of per-check input globs feeds one hash tool. CI uses the hash to reuse an earlier green result (A); real runs are made cheaper (B); the same hash and checks power a portable pre-push script `precheck.py` that works in laptop and cloud sessions (C).

**Tech Stack:** GitHub Actions (`actions/cache`, composite action), Python 3.13 stdlib + pytest + ruff 0.17.6, `gh` CLI for measurement, node `--test` where workflows already use it.

**Spec:** `docs/superpowers/specs/2026-12-06-ci-minutes-reduction-design.md`

## Global Constraints

- No job-level `if:` anywhere (owner rule 2026-12-06; `tests/unit/test_workflows_no_skipped_jobs.py` must stay green). Skipping is step-level only.
- Reuse only when inputs are byte-identical; any changed listed input runs the real check.
- Only green runs may produce a reusable proof.
- CI must be correct and cheaper without anyone running `precheck.py`.
- `precheck.py`: Python stdlib + ruff only; no Docker, `gh`, bash, or laptop paths; works on Windows (no WSL) and Linux.
- Hash from git objects (`git ls-tree` of the tested commit), never the working tree, so CRLF/autocrlf cannot change it.
- `results/` is append-only; stamps follow the per-batch `git_sha` rule; never write files with Python `write_text` CRLF (use `newline="\n"`).
- Free plan 2,000 min/month; Actions spending limit stays $0. Heavy spike runs go to a PUBLIC scratch repo (free minutes) with synthetic workflows only; no repo content is pushed there.
- Work on branch `ci-minutes-reduction` from `origin/phase-r3-fixes` in a worktree. Nothing merges to `phase-r3-fixes` before Task 9 passes. Commit only when the owner asks or the executing skill requires it; no AI attribution lines other than the repo's configured commit trailer.

## Review Focus

- Failed or cancelled run must never become reusable (test: red job leaves no proof; cancelled formal leaves none).
- Changing the workflow file, Dockerfile or requirements must miss the cache (pins are in the hash).
- Evicted cache (7-day idle) must fall back to a real run, not fail.
- Windows CRLF checkout must give the same hash as Linux for the same commit.
- Two concurrent runs with the same hash must both end green (second may run the real check; no race failure).

---

### Task 0: Spike - cache semantics on a public scratch repo

**Files:**
- Create: `docs/superpowers/plans/2026-12-06-ci-spike-result.md` (findings + decision)
- Scratch (not in this repo): public repo `V1702/ci-cache-spike` with `.github/workflows/spike.yml`

**Interfaces:**
- Produces: decision `MECHANISM = cache | api`, recorded in the result file; Tasks 4-5 read it.

- [ ] **Step 1:** Create the public scratch repo and a synthetic workflow `spike.yml` (triggers: `pull_request` to `main`, `push` to `main`, `workflow_dispatch`) that: computes a hash of `inputs.txt`, runs `actions/cache` with key `proof-spike-<hash>` on `proof.json`, prints `cache-hit`, and (parameterised by a `FAIL` file) can fail after writing `proof.json`.
- [ ] **Step 2:** Run these cases and record `cache-hit` for each: (a) PR run 1 miss, (b) PR run 2 identical inputs = hit, (c) PR run with changed `inputs.txt` = miss, (d) failing job then re-run same inputs = miss (proves success-only save), (e) merge PR to `main`, then push-run on identical inputs = hit or miss, (f) a second PR from a different branch, identical inputs = hit or miss, (g) cancelled run then identical = miss.
- [ ] **Step 3:** Write the result file: table of a-g, and the decision. If (e) is a miss, `MECHANISM = api` (reuse via `gh run list --status success` + artifact `proof.json` carrying the hash, needs `actions: read`); else `cache`.
- [ ] **Step 4:** Gate: show the owner the table. Commit the result file.

### Task 1: Baseline measurement

**Files:**
- Create: `scripts/ci/minutes_report.py`, `tests/unit/test_minutes_report.py`
- Create: `docs/superpowers/plans/baseline-2026-12.json`

**Interfaces:**
- Produces: `job_minutes(run: dict) -> float` (sum of job `completed_at - started_at`, each job rounded up to whole minutes as GitHub bills); `summarize(runs: list[dict]) -> dict[str, dict]` keyed `"<workflow>|<event>"` with `runs`, `job_min`, `cancelled_job_min`; CLI `python scripts/ci/minutes_report.py --since <iso> [--branch B] [--json out]`.

- [ ] **Step 1:** Failing tests with fixture run dicts: a 61.2 s job bills 2 min; a 3-job run sums per-job-rounded minutes; cancelled minutes counted separately; empty input gives `{}`.
- [ ] **Step 2:** Run `pytest tests/unit/test_minutes_report.py -q`, expect FAIL.
- [ ] **Step 3:** Implement using `gh api repos/V1702/hw-zerotrust-iot/actions/runs/<id>/jobs` (the CLI lists via `gh run list --json`); stdlib only.
- [ ] **Step 4:** Run tests, expect PASS. Run the CLI for `--since 2026-12-04`, save to `baseline-2026-12.json`; print per-PR round counts (5-8 `ci` runs/PR is the number to beat).
- [ ] **Step 5:** Commit.

### Task 2: Input manifest and hash tool

**Files:**
- Create: `scripts/ci/check_inputs.json`, `scripts/ci/inputs_hash.py`, `tests/unit/test_ci_inputs_hash.py`

**Interfaces:**
- Produces: `inputs_hash(check: str, rev: str = "HEAD", manifest: Path = DEFAULT) -> str` (hex sha256 over sorted `path\0blob_sha` of files at `rev` matching the check's `include` globs minus `exclude`, plus each `pins` path); CLI `python scripts/ci/inputs_hash.py <check> [--rev R]` prints the hash. Manifest shape: `{"<check>": {"include": [...], "exclude": [...], "pins": [...]}}` for checks `formal`, `rtl`, `docker`, `suite`, `lint_stamps`.
- Consumes: nothing.

- [ ] **Step 1:** Failing tests (temp git repo fixtures): stable across runs; independent of file order; changes when any included file's content changes; unchanged when an excluded or unlisted file changes; changes when a pin changes; identical for CRLF vs LF working trees of the same commit; unknown check raises `KeyError`.
- [ ] **Step 2:** Run, expect FAIL.
- [ ] **Step 3:** Implement with `git ls-tree -r -z <rev>` and `fnmatch`-style globs (`**` supported). Seed the manifest: `formal` = the exact path list already in `nightly-formal.yml` `paths:` plus pins (the workflow file, `Dockerfile.formal`, `requirements-vlsi.txt`); `rtl` = RTL/tb/Makefile/`nightly-rtl*` paths from `nightly-rtl.yml`; `docker`/`suite`/`lint_stamps` filled in Task 3.
- [ ] **Step 4:** Add the mutation test `test_each_listed_path_changes_hash` over the real repo manifest: for each include glob, touch one matching blob in a temp copy of the tree and assert the hash changes; and `test_manifest_covers_workflow_paths` asserting every `paths:` entry of the formal and RTL workflows is in the manifest.
- [ ] **Step 5:** Run, expect PASS. Commit.

### Task 3: Trace the suite inputs

**Files:**
- Modify: `scripts/ci/check_inputs.json` (suite, lint_stamps, docker)
- Create: `docs/superpowers/plans/2026-12-06-suite-inputs-trace.md`
- Test: `tests/unit/test_ci_inputs_hash.py` (add)

**Interfaces:**
- Produces: `suite.exclude` = paths proven not read by any test (e.g. `docs/**/*.md` only if proven), and `suite.history_dependent` = list of test files that call `git show`/`HEAD~1`/read stamps by git history; these always run (never reused).

- [ ] **Step 1:** Grep tests for `git show`, `HEAD~1`, `git diff`, `subprocess` git calls and for reads of `docs/`, `results/`, `vlsi/reports/`; list them in the trace file.
- [ ] **Step 2:** Proof by experiment: for each proposed exclude path, alter it in a clean checkout and run the full suite ALONE; expect the same pass/fail set as unaltered. Record both outputs in the trace file.
- [ ] **Step 3:** Failing test `test_suite_history_tests_never_reused` asserting `precheck`/workflow reuse logic marks those tests always-run (implemented in Task 5); here assert the manifest lists them.
- [ ] **Step 4:** Run, expect PASS. Commit.

### Task 4: Reuse (A) for formal, RTL, Docker via a composite action

**Files:**
- Create: `.github/actions/proof/action.yml`, `scripts/ci/proof.py`, `tests/unit/test_ci_proof.py`
- Modify: `.github/workflows/nightly-formal.yml`, `nightly-rtl.yml`, and the C-04 Docker workflow once merged (same pattern)

**Interfaces:**
- Consumes: `inputs_hash(check)`; `MECHANISM` from Task 0.
- Produces: `proof.py hash <check>` (prints key `proof-<check>-<hash>`), `proof.py write <check> --run-id N` (writes `.ci-proof/<check>.json` with hash, run id, UTC time), `proof.py summary <check> <hit|miss>` (appends to `$GITHUB_STEP_SUMMARY`: "reused run <id>, inputs <hash>" or "ran real check"). Composite action outputs `hit` (`true|false`); every heavy step in the workflow gets step-level `if: steps.proof.outputs.hit != 'true'`; final step writes the proof (only reached on success).

- [ ] **Step 1:** Failing tests for `proof.py`: key format; `write` then `read` round-trips; `summary` text for hit and miss; refuses to write if `--status` is not success.
- [ ] **Step 2:** Run, expect FAIL.
- [ ] **Step 3:** Implement `proof.py` and the composite action (checkout stays; hash step, `actions/cache`, then outputs). If `MECHANISM=api`, the action looks up the latest successful run of the same workflow whose uploaded `proof.json` hash matches.
- [ ] **Step 4:** Edit the three workflows; keep `test_workflows_no_skipped_jobs.py` green (run it).
- [ ] **Step 5:** Replay on the public scratch repo with copies of the workflow structure (synthetic heavy step `sleep`): identical rerun = hit and near-zero minutes; one-byte change in a listed input = real run; forced failure = no proof; cancelled = no proof; two concurrent same-hash runs both green. Record minutes in the spike result file.
- [ ] **Step 6:** Commit.

### Task 5: Reuse (A) for `ci` (suite shards + lint-stamps)

**Files:**
- Modify: `.github/workflows/ci.yml`, `scripts/ci/shard.py` (accept `--skip-history`), `tests/unit/test_ci_proof.py`

**Interfaces:**
- Consumes: Task 3 `suite.history_dependent`; composite action from Task 4.
- Produces: shard run order = history tests first and always; remaining tests skipped on hit. `lint_stamps` keyed on its own inputs plus the merge-base sha (it diffs against base).

- [ ] **Step 1:** Failing test: with a hit, `shard.py --skip-history N 3` output equals only the history-dependent tests of that shard; without hit, output equals current behaviour (golden test against today's `shard.py N 3`).
- [ ] **Step 2:** Run, expect FAIL. Implement. Run, expect PASS.
- [ ] **Step 3:** Wire `ci.yml` with the composite action per shard (key includes shard index); keep every job unconditional.
- [ ] **Step 4:** Scratch replay as in Task 4 step 5, plus: a docs-only push after a green run reuses; a push editing a test file runs the shards.
- [ ] **Step 5:** Commit.

### Task 6: Cheaper real runs (B)

**Files:**
- Modify: `.github/workflows/ci.yml`, `nightly-formal.yml`, `nightly-rtl.yml`, `scripts/ci/durations.json`, `scripts/ci/formal-image.sh`

**Interfaces:**
- Produces: `ci` installs once per job via cached venv keyed on `hashFiles('requirements.txt')`; shards rebalanced from fresh per-test durations; Docker build uses `--cache-from/--cache-to type=gha`; `cancel-in-progress: true` for formal/RTL/Docker.

- [ ] **Step 1:** Measure first: from Task 1 data, per-job time split (checkout/install/test) for 5 recent `ci` runs; record in the trace file.
- [ ] **Step 2:** Failing test `test_shard_balance`: max shard seconds - min shard seconds <= 15% of mean using `durations.json`; regenerate durations (run the suite ALONE, on a quiet machine) until it passes.
- [ ] **Step 3:** Apply the install/Docker cache and concurrency changes. Verify a cancelled formal run leaves no `formal-out` artifact marked success and no proof (Task 4 test already forbids it).
- [ ] **Step 4:** Scratch replay for install cache and layer cache: second run job-min lower; record numbers.
- [ ] **Step 5:** Commit.

### Task 7: Portable pre-push script (C)

**Files:**
- Create: `scripts/ci/precheck.py`, `tests/unit/test_precheck.py`
- Modify: `.github/workflows/ci.yml` (`lint-stamps` calls `python scripts/ci/precheck.py --ci`)

**Interfaces:**
- Consumes: `inputs_hash`, `proof` key format.
- Produces: `precheck.py [--base REF] [--ci] [--install-hook]`; exit 0/1; steps in order: ruff on changed `.py` (same rule set `E9,F`, `--isolated`), `results/` append-only, stamp validator per `git_sha`, unit tests affected by the diff (tests whose manifest inputs changed, else none), then prints `FORECAST: <check>: reuse|run ~Nmin` for formal/RTL/docker/suite (reuse decided by `gh` only if available; otherwise "run if inputs changed since last pushed commit"). `--install-hook` writes `.git/hooks/pre-push` calling it.

- [ ] **Step 1:** Failing tests in a temp git repo: lint error in a changed file exits 1; edited file under `results/` exits 1; added stamp with wrong `git_sha` exits 1; clean docs-only diff exits 0 and forecast says suite reuse; touching a formal path forecasts `formal: run ~81min`; runs with `PATH` lacking `gh` and `docker`; runs with CRLF working tree.
- [ ] **Step 2:** Run, expect FAIL. Implement (reuse `validate_stamps` module; do not copy its logic).
- [ ] **Step 3:** Run tests; then run the script on Windows laptop and inside a fresh `git clone` of the repo into a temp dir (stand-in for a cloud session); both must give the same verdict on the last 3 merged PRs' diffs.
- [ ] **Step 4:** Equivalence proof: replay the 13 failed `ci` runs' head commits; report how many `precheck.py` would have caught locally.
- [ ] **Step 5:** Commit.

### Task 8: Docs and builder-brief template

**Files:**
- Modify: `docs/CI.md`, `docs/process/WORKFLOW.md` (from `origin/main`), builder-brief template used for C-04
- Test: `tests/unit/test_ci_docs_numbers.py` (docs cite only numbers present in the final report)

- [ ] **Step 1:** Document: how reuse works and how to read "reused run X", when it cannot reuse, the pre-push command for laptop and cloud, and the measured savings (filled in Task 9).
- [ ] **Step 2:** Add "run `python scripts/ci/precheck.py` before every push" to the brief template; both streams.
- [ ] **Step 3:** Commit.

### Task 9: End-to-end proof, then apply

**Files:**
- Create: `docs/superpowers/plans/2026-12-06-ci-e2e-proof.md`

**Interfaces:**
- Consumes: everything. Produces: the go/no-go for merging.

- [ ] **Step 1:** On a private branch of the real repo, replay one PR lifecycle under the OLD workflows (current `phase-r3-fixes`): push A (formal path edit), push B (docs-only), push C (test-only), push D (one-line comment in a formal file). Record billed job-min per push with `minutes_report.py`. Cost cap: stop and report if old-workflow replay would exceed 400 min; then estimate the old side from baseline data instead and say so.
- [ ] **Step 2:** Same four pushes under the NEW workflows. Required results: B reuses everything except history tests; C reruns suite only; D reruns formal (listed input changed); total new job-min <= 50% of old, and wall time to green per push lower.
- [ ] **Step 3:** Negative proof under the NEW workflows: a deliberately broken formal input and a broken unit test both go red, leave no proof, and the next identical push does not reuse.
- [ ] **Step 4:** Write the report with a before/after table. If any required result fails, stop and fix; do not open the merge PR.
- [ ] **Step 5:** Open one PR into `phase-r3-fixes` with the report in the body; wait for owner approval; merge with a merge commit so cited SHAs survive. Update Task 8 docs numbers from the report.

---

## Self-review notes
- Spec coverage: goals 1-4 map to Tasks 4-5, 6, 7, 1+9; anti-goals covered by Review Focus, Task 4/5 replays, Task 9 step 3; Phase 0 spike is Task 0; open builder items (globs, shard rebalance, mechanism, hook, docs) are Tasks 2/3, 6, 0, 7, 8.
- Known cost: Task 9 steps 1-2 spend real private-repo minutes (about 81 + 20 + 4 per formal-touching push on the old side); capped as stated.

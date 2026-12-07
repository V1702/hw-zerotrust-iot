# CI minutes reduction: design (2026-12-06)

Repo V1702/hw-zerotrust-iot, default branch `phase-r3-fixes`. Status: awaiting owner approval.

## Intent
Review-fix rounds re-run every check from scratch. Measured 2026-12-04..06 (81 runs): formal ~323 wall-min, ci ~306 wall-min (x3 shards billed), Nightly Docker ~147, RTL ~79; each PR gets 5-8 `ci` runs; 3 formal runs were cancelled mid-way (36 min wasted); 13 `ci` runs failed on things a local run would catch. Free plan is 2,000 min/month; December is on pace for ~3,100. Owner wants the same accuracy with far fewer Actions minutes and less waiting, in both the laptop stream and the Claude Code online (cloud) stream.

## Goals
1. A check whose inputs are byte-identical to an earlier green run passes by pointing at that run (owner-approved reuse). Job still runs and shows green.
2. Every real run is cheaper (one install, layer caches, correct cancellation).
3. One portable pre-push script gives the same lint/stamp/affected-test verdict anywhere, so failures are caught before they cost minutes.
4. Measured proof of each step, then the same proof end to end.

## Non-goals
No change to what is checked, no weaker thresholds, no new scheduled runs, no billing/plan changes, no branch-protection changes (owner-only).

## Anti-goals (failure even if it "works")
- A stale pass: a changed input that still reuses an old green result.
- Any job showing "skipped" (owner rule 2026-12-06: no job-level `if:`; guard test stays green). Only steps may be skipped.
- A laptop-only dependency: CI must be correct and cheaper without anyone running the local script.
- Reuse that hides why a check passed: the job summary must name the earlier run and the input hash.

## Constraints
- `actions/cache`: saved only when the job succeeds (good: only green results are reusable); a PR run reads caches from its own ref and the base branch, not from sibling PRs; entries unused 7 days are evicted; 10 GB cap per repo.
- `ci` tests call `git show <sha>:...` and `HEAD~1`, so some tests depend on git history, not just file contents.
- `results/` is append-only; stamps are validated against `git_sha`.
- Windows laptop (no WSL) and Linux cloud sessions: scripts must be Python (stdlib) plus ruff, no bash-only or Docker requirement for the local gate.

## Approaches considered
| | what | verdict |
|---|---|---|
| A+B+C | result reuse by input hash, cheaper real runs, portable pre-push script | **chosen by owner** (2026-12-06) |
| A only / B only | less coverage of the waste | dropped |
| D: skip by file type | e.g. no suite on docs-only | dropped: tests read some docs/stamps, and `paths:` is judged on the whole PR diff |
| C laptop-only | local gate as a git hook only | replaced by the portable C below, because cloud sessions are fresh clones and cannot rely on a laptop hook |

## Design
**Shared core** `scripts/ci/check_inputs.json` + `scripts/ci/inputs_hash.py`: for each check (formal, rtl, docker, suite, lint-stamps) a list of globs it reads, plus pins (its own workflow file, Dockerfiles, requirements). Hash = sha256 over sorted (path, git blob sha) at the tested commit. One source of truth for A and C.

**A, reuse.** Each workflow's first steps: checkout, compute hash, `actions/cache` lookup keyed `proof-<check>-<hash>`. On hit: heavy steps are skipped at *step* level, a proof step writes the summary ("reused run <id>, inputs <hash>"). On miss: real run; a last step writes the proof file, and the cache saves it only if the job is green. Mechanism risk: cache scope means a push to `phase-r3-fixes` after merge cannot see a PR's cache, so the 81-min formal could re-run at merge. **Phase 0 spike decides**: if cache scope blocks it, use a successful-run lookup through the Actions API (artifact holding the hash) instead. Suite shards: the history-dependent tests are identified; either they are always run (small subset) or their git inputs join the key. Decided by measurement, not guess.

**B, cheaper real runs.** `ci`: one install job producing a cached venv (pip cache keyed on requirements) instead of three installs; shards rebalanced from `durations.json`. Formal/RTL/Docker: Docker layer cache for the image build. `cancel-in-progress: true` on formal/RTL/Docker per ref (the 36 wasted min), applied only after confirming a cancelled run leaves no partial evidence.

**C, portable pre-push** `scripts/ci/precheck.py` (stdlib + ruff; no Docker, gh, or laptop paths). Runs ruff on changed .py, the results append-only rule, the stamp validator, and the unit tests affected by the diff (via the manifest). Prints a **CI forecast**: for each cloud check, "will reuse run X" or "will run, ~N min". The CI `lint-stamps` job calls this same script, so local and cloud cannot drift. Optional `--install-hook` adds a git pre-push hook (laptop). Cloud sessions run it by instruction in the builder brief and WORKFLOW doc. CI does not depend on it, so A+B work in both streams regardless.

## Proof plan (each step tested before the next)
0. Spike on a *public* scratch repo (free minutes): cache scope, success-only save, hit/miss across PR and push.
1. `inputs_hash.py`: unit tests (stable, order-independent, changes on any listed input, ignores unlisted); mutation test per check: touch each input, hash must change.
2. A per workflow: replay on scratch: identical input reuses; one-byte input change runs the real check; a deliberately broken input still goes red; failed run is never reusable.
3. B: before/after job-min per run from the Actions API.
4. C: forecast agrees with what CI then does, on laptop and in a cloud-session clone.
5. End to end: a real PR replay (original push + 3 review-fix pushes: doc-only, test-only, formal-path) comparing billed minutes against the same sequence under the current workflows. Only then apply to `phase-r3-fixes`.

## Left to the builder
Exact glob lists per check (found by tracing what each check reads), shard rebalance, cache-vs-API choice after the spike, hook details, doc updates (`docs/CI.md`, WORKFLOW, builder-brief template).

# CI on GitHub Actions: what runs, when, and why

Repo: `V1702/hw-zerotrust-iot` (private, GitHub Free plan: about 2,000 runner-minutes a month).
Default branch: `phase-r3-fixes`. Keep it the default until `main` has the workflow files (see "Cron" below).
Last updated 2026-12-06.

## The five workflows

| workflow | file | starts on | what it checks | cost per run |
|---|---|---|---|---|
| ci | `.github/workflows/ci.yml` | every PR into `main` or `phase-**`; manual | `lint-stamps` (ruff on changed `.py`, `results/` append-only: for PRs into `phase-*` in every commit (`validate_stamps --pr-history`, RC-R3-13; a recorded withdrawal passes), into `main` at the net diff, stamp validator per `git_sha`; records in `results/retired/` are not stamps) + full unit suite in 3 shards (`ZT_CI=1`) | ~20 job-min (3 shards × 5-7 min + lint) |
| Nightly RTL | `.github/workflows/nightly-rtl.yml` | every push to `phase-r3-fixes` (any file); PRs into `phase-**` touching RTL/testbench/Docker paths; manual (an external cron dispatched it until 2026-12-06) | cocotb RTL regression in Docker | ~4 job-min |
| Nightly formal | `.github/workflows/nightly-formal.yml` (C-03, PR #69) | push to `phase-r3-fixes` or PRs into `phase-**` that touch the formal, RTL or tooling paths listed in the file; manual | SymbiYosys proofs, covers and the 36-mutant matrix (24 + 12 C-08), judged by `verify_r3.stage_formal` | ~81 job-min |
| Nightly R3 sim | `.github/workflows/nightly-r3-sim.yml` (C-08, PR #62) | push to `phase-r3-fixes` or PRs into `phase-**` touching `vlsi/r3` RTL, benches, CDC, the sim host scripts or `verify_r3.py`; manual | `verify_r3.py --stages sim,cdc`: R3 cocotb benches, RTL-SIM mutation controls, CDC bench + proof | not yet measured |
| Nightly Docker | `.github/workflows/nightly-docker.yml` (C-04, PR #71) | push to `phase-r3-fixes` or PRs into `phase-**` that touch `deployment/**`, `core/zerotrust/**`, `core/hsm/**`, `gateway/**` or the job's own files; manual | CI stack **regression** checks (never durability, latency or gate evidence) with a TEST-GRADE SoftHSM CA made inside the job: launcher tests (`ZT_DOCKER_STACK=1`), SCHR fuzz 1000 + replay of every admissible capture window + the 39 required harness checks, emulated power loss (34 post-ack points), SIGKILL window campaign, and mutation controls that must go red; judged by `scripts/ci/nightly_docker.py judge` against the rules registered in `docs/prereg_c04_nightly_docker.md` | ~18-24 job-min warm, ~26 cold |

Notes:
- `ci` does **not** run on push, only on PRs (and the manual button).
- On a PR, GitHub matches the `paths:` filter against the **whole PR diff**, not the newest commit. Once a PR touches a formal path, every later push to it (docs included) re-runs the 81-minute formal job, so batch pushes.
- The "Nightly" names are historical. None runs nightly by GitHub's own scheduler (see below).
- A failed run shows as a red check on the PR or commit, and GitHub emails the person who triggered it. There are no separate alarm jobs.
- **Rule (owner, 2026-12-06): no job may show as "skipped".** A job-level `if:` is the only way a job gets skipped, so none is allowed in any workflow. `tests/unit/test_workflows_no_skipped_jobs.py` enforces this in `ci` on every PR. The old `report-failure` jobs (which opened an issue when a timed run failed, and were skipped on every PR) were removed in PR #69 for this reason.

## Push-triggered (the normal path)

Push or open a PR, and the matching workflows start by themselves. Nothing outside GitHub is needed.

Where to see it on github.com:
1. **On the PR:** the checks box at the bottom of the PR page, or the **Checks** tab. You'll see `ci / lint-stamps`, `ci / suite (0..2)`, and `Nightly formal / formal` or `Nightly RTL / regression` when their paths changed.
2. **Actions tab:** repo → **Actions** → pick a workflow in the left sidebar. Each run says how it started: `push`, `pull_request` or `workflow_dispatch` (manual or cron). The **Event** filter narrows the list.
3. **Which files trigger what:** the `on:` block at the top of each workflow file (`push:` / `pull_request:` with their `paths:` lists).
4. **Manual run:** Actions → workflow → **Run workflow** → branch `phase-r3-fixes`. This works only for a workflow file that is on the default branch.

## Cron: what it did, and why it is going away

**Why a timed run exists at all.** A push-triggered check only runs when *our* code changes. But a check can also break when nothing in the repo changed: every run rebuilds its Docker image from a fresh Ubuntu base and installs the current tool versions (Ubuntu packages, yosys/SymbiYosys, Python packages). A new upstream version can change results or break a check silently. A timed run (nightly or weekly) re-runs the same checks on a timer, so that kind of version drift shows up within a day or a week, not months later at the next push. That was the only purpose of the cron job: keep the checks running automatically over the long run and catch version changes. It never changed *what* is checked.

**Deleting the cron job removes only the timer.** Every check still runs the same way: automatically on push/PR to the watched paths, and by hand with **Run workflow**.

- **Problem (issue #23):** both Nightly workflows had a `schedule:` line, but GitHub never created a single `schedule` event in this repo, so nothing ran at night.
- **Fix (C-02, PR #65):** added `workflow_dispatch`. A free cron-job.org job sends `POST https://api.github.com/repos/V1702/hw-zerotrust-iot/actions/workflows/nightly-rtl.yml/dispatches` with body `{"ref":"phase-r3-fixes"}` at 02:00 IST. Auth is a fine-grained GitHub token stored only in cron-job.org, never in the repo. GitHub answers HTTP 204 and starts the run as event `workflow_dispatch`. A temporary `*/15` test cron was removed in PR #67. Unattended run 47520001931 passed.
- Dispatch needs the workflow file on the **default branch**, which is why the default stays `phase-r3-fixes`.
- One cron job dispatches one workflow. The formal workflow never had a cron job.
- **Owner decision 2026-12-06:** push-triggered only, to stay on the Free plan. The owner deleted the RTL cron job on 2026-12-06 (about 01:50 IST, after its dispatched runs had passed); its token should be deleted too, since nothing else uses it. The dead `schedule:` lines were removed from both workflows in PR #69; `workflow_dispatch` (the manual button, which the cron also uses) stays.
- **What is lost without a timed run:** drift from outside the code (the Docker images rebuild from a fresh Ubuntu base, so a tool update could break a check) is caught only on the next push to the watched paths or a manual run.
- **To bring a timed run back:** create a cron-job.org job as above, pointing at the workflow file's own `.../workflows/<file>.yml/dispatches` URL. Headers: `Accept: application/vnd.github+json`, `Authorization: Bearer <token>`, `X-GitHub-Api-Version: 2022-11-28`. Check the minutes first: a nightly formal run would be ~2,460 min/month on its own.

## Minutes budget

- Measured December 2026 (5 days): `ci` ~517 job-min, Nightly RTL ~64 job-min, so `ci` alone is on pace for ~3,100/month, over the Free plan's 2,000.
- One formal run: 80.05 min job time, 81 billed (run 47540977164).
- Nightly Docker (C-04), from job start/end times (`results/c04/05122df_20261206T084611Z.json`): cold 25.43 job-min (run 47573002281, image build 235 s), warm 17.75-23.5 job-min over 8 runs (builds 34-95 s with the GHA layer cache); the stack step is ~19 min. Billing rounds each job up to a whole minute (derived, not read from the billing API). Estimate ~130-330 min/month at the watched paths' change rate. Each push to a PR that touches those paths re-runs it, so batch pushes.
- Keep **Settings → Billing → Actions spending limit at $0**: when the free minutes run out, runs stop instead of being charged.
- Minutes here are taken from job start/end times; the billing API needs a token with the `user` scope, which the current `gh` token does not have.

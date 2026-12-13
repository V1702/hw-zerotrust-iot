# CI on GitHub Actions: what runs, when, and why

Repo: `V1702/hw-zerotrust-iot` (public since 2026-12-07, GitHub Free plan: standard runners are free for public repos; while private it had about 2,000 runner-minutes a month). The reuse and run-fewer-checks rules below still apply: they keep runs short and the queue clear. If the repo goes private again, minutes are billed again and the ruleset below stops being enforced on the Free plan.
Default branch: `phase-r3-fixes`. Keep it the default until `main` has the workflow files (see "Cron" below).
Last updated 2026-12-06 (reuse of green results, `precheck.py`).

## MANDATORY: how every branch and every billed run must work (owner rule, 2026-12-06)

This applies to **every branch, every PR, every workflow**, including all future issue branches and whatever reaches `main`. The old way (every push re-runs every check from scratch, no pre-push check) wastes about 100 billed minutes per push on a free plan of about 2,000 a month. It is not allowed.

1. **Before every push:** run `python scripts/ci/precheck.py` (laptop or cloud session). It catches the lint/stamp/`results/` mistakes that used to cost about 20 billed minutes per red run.
2. **Every billed workflow reuses identical green results:** a lookup step first (`uses: ./.github/actions/proof`), the heavy steps gated on `steps.proof.outputs.hit != 'true'`, and a `Record proof (success only)` step last with `continue-on-error: true`. A job is never skipped (no job-level `if:`); only steps are.
3. **Every new workflow or check** gets an entry in `scripts/ci/check_inputs.json` listing every file it reads. Missing one risks a stale green pass, so when unsure include more (a few minutes lost beat accuracy lost).
4. **Do not** go back to unconditional re-runs, add a billed workflow without the proof steps, split a check across runners except as rule 9 allows, or change the billing limit (keep the Actions spending limit at $0).
5. **Enforced by tests,** not memory: `tests/unit/test_workflows_use_proof_reuse.py`, `test_workflows_no_skipped_jobs.py`, `test_ci_inputs_hash.py`, `test_precheck.py`. A workflow that skips the rule fails CI.
6. **Start fewer runs:** the executing agent decides which checks a change needs, batches pushes, and avoids the long formal and Docker runs unless their inputs change or the change is a major feature or architecture change. See "Run fewer checks" below; state it in the PR as `CI plan: ...` (`.github/pull_request_template.md` pre-fills that line in every new PR).
7. **Git LFS (1 GB/month download bandwidth, shared with every stranger's clone since the repo went public):** never run a bare `git lfs pull`. Fetch only the paths the task reads: `git lfs pull -I "<path or glob>" -X ""`. The committed `.lfsconfig` (`lfs.fetchexclude = *`, from L-03 #59) keeps every clone and checkout on pointer files; cloud environments also set `GIT_LFS_SKIP_SMUDGE=1`. CI never pulls LFS: a raw file listed in a committed `results/**/*_SHA256SUMS` is checked by its sha256 (C-33). A full pull only at phase close. Owner checks LFS usage in Settings -> Billing -> Usage.
8. **Judge `lint-stamps` on PR runs only:** a manual (`workflow_dispatch`) `ci` run has no base branch, so precheck compares against `main` and goes red by design.
9. **Long checks run in parallel (owner, 2026-12-07; public repo, so runner minutes are free):** formal runs 3 mutation containers at once on its one runner; R3 sim runs the benches and each CDC ratio on their own runners. Keep both. A new or changed long check is parallelised the same way, and only after a trial on a PR shows identical verdicts to a one-at-a-time run on the same code and a shorter wall time; every time-boxed task must keep a wide margin (formal: longest proof under 60% of 1200 s) and a test must fail if a part drops out of a matrix. Never get speed by cutting runs, reads, depths or time limits. **If the repo goes private again,** minutes are billed: R3 sim's split costs about twice the minutes of one runner, so return it to one runner then (formal's costs nothing extra).

Numbers behind the rule (real runs): docs-only push 11 billed min instead of about 105; test-fix push 20; a first or input-changing push costs the same as before. Details and the measured experiments are in `docs/superpowers/plans/2026-12-06-ci-e2e-proof.md`.

## Run fewer checks: the executing agent decides (applies to every branch, every session)

Reuse (above) makes an identical re-run cheap. This section makes the agent avoid triggering billed runs at all, wherever that is safe. **Before each push the agent picks the smallest set of checks the change really needs, and says so.** Nothing is ever skipped by a job-level `if:` or by editing a check down; fewer billed runs come from pushing less often and from proof reuse.

**Decide from the change, not from habit:**

| Change | What to run | Billed CI to expect |
|---|---|---|
| Docs, comments, plan/report text only | `precheck.py` locally; one push | reuse: about 10 min, no formal or RTL run |
| Small fix in a covered area (a test, a script, one module) | `precheck.py` and the affected tests locally; one push | `ci` about 20 min; formal and RTL reuse |
| Change to a formal, RTL or Docker input | the matching local check if available; one push when it is final | that check runs for real (formal about 40 min, Docker about 25): unavoidable, so batch |
| **Major feature or architectural change** | everything: full local suite, and let every CI check run for real, including formal | full cost, accepted |
| Review comments | fix all of them, then **one** push | not one push per comment |

**Rules of thumb:**
1. **Do not trigger the long checks (Nightly formal, Nightly Docker) unless a change really reaches their inputs** (`scripts/ci/check_inputs.json` lists them; `precheck.py` prints a forecast). Do not use `workflow_dispatch` to re-verify something whose inputs did not change; reuse would answer anyway.
2. **Batch.** Commit locally as often as you like, but push once the work is ready. Every push to an open PR starts the checks. Prefer a draft PR, or no PR, until the first push is final.
3. **Do not push to "see if CI passes"** what `precheck.py` and local tests can tell you for free.
4. **If a long run is already in progress for the same inputs, wait for it** instead of pushing again (a push queues behind it, and a cancelled run's minutes are lost).
5. **When unsure, the agent chooses accuracy:** if a change might reach a formal, RTL or Docker input and you cannot tell, treat it as reaching it. A few billed minutes are cheaper than a missed regression, and a major feature or architecture change always gets the full set.
6. **State the decision** in the PR description as one line, `CI plan: <what ran locally, what CI will run, why>`, so the reviewer can check the judgement. The reviewer may ask for more checks.
7. Do not use `[skip ci]` on a PR: the required checks would stay pending and block the merge.

This policy is in addition to the mandatory rule above, not instead of it: reuse and `precheck.py` always apply; this decides how many runs are started in the first place.

## The workflows

| workflow | file | starts on | what it checks | cost per run |
|---|---|---|---|---|
| ci | `.github/workflows/ci.yml` | every PR into `main` or `phase-**`; manual | `lint-stamps` (ruff on changed `.py`, `results/` append-only: for PRs into `phase-*` in every commit (`validate_stamps --pr-history`, RC-R3-13; a recorded withdrawal passes), into `main` at the net diff, stamp validator per `git_sha`; records in `results/retired/` are not stamps; C-33: a raw file listed in a committed `results/**/*_SHA256SUMS` is checked by its sha256 instead of a stamp, using the LFS pointer's oid in CI (no LFS download) and the real bytes on the laptop, so both give the same verdict; an unlisted LFS pointer fails) + full unit suite in 3 shards (`ZT_CI=1`) | ~20 job-min (3 shards × 5-7 min + lint) |
| Nightly RTL | `.github/workflows/nightly-rtl.yml` | every push to `phase-r3-fixes` (any file); PRs into `phase-**` touching RTL/testbench/Docker paths; manual (an external cron dispatched it until 2026-12-06) | cocotb RTL regression in Docker | ~4 job-min |
| Nightly formal | `.github/workflows/nightly-formal.yml` (C-03, PR #69) | push to `phase-r3-fixes` or PRs into `phase-**` that touch the formal, RTL or tooling paths listed in the file; manual | SymbiYosys proofs, covers and the 36-mutant matrix (24 + 12 C-08), judged by `verify_r3.stage_formal` | ~43 job-min |
| Nightly R3 sim | `.github/workflows/nightly-r3-sim.yml` (C-08, PR #62) | push to `phase-r3-fixes` or PRs into `phase-**` touching `vlsi/r3` RTL, benches, CDC, the sim host scripts or `verify_r3.py`; manual | `verify_r3.py --stages sim,cdc`: R3 cocotb benches, RTL-SIM mutation controls, CDC bench + proof | ~42 min wall (five runners, ~115 job-min; one runner took 51-55 min) |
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
- One formal run, one container at a time: 80.05 min job time (run 47540977164). Since 2026-12-07 three run at once on the same runner: 37-run list 42 and 44 job-min against 115 (baseline run 47798040931; trial in PR #89), all 54 judged lines identical, longest proof 494-574 s of the 1200 s time-box. Four at once was rejected: it slows single proofs up to 2x. This runs in one job, so rule 4 (no splitting across runners) is unchanged.
- Nightly Docker (C-04), from job start/end times (`results/c04/05122df_20261206T084611Z.json`): cold 25.43 job-min (run 47573002281, image build 235 s), warm 17.75-23.5 job-min over 8 runs (builds 34-95 s with the GHA layer cache); the stack step is ~19 min. Billing rounds each job up to a whole minute (derived, not read from the billing API). Estimate ~130-330 min/month at the watched paths' change rate. Each push to a PR that touches those paths re-runs it, so batch pushes.
- Keep **Settings → Billing → Actions spending limit at $0**: when the free minutes run out, runs stop instead of being charged.
- Minutes here are taken from job start/end times; the billing API needs a token with the `user` scope, which the current `gh` token does not have.

## Reuse of green results (saves minutes on review-fix rounds)

Every review comment used to restart every check from scratch. Now a check whose inputs are **byte-identical** to an earlier **green** run passes by pointing at that run: the job still runs and shows green, only its heavy steps are skipped, and the job summary says `reused green run <id>`.

- **What counts as an input:** `scripts/ci/check_inputs.json` lists, per check (`formal`, `rtl`, `suite`), the files it reads. `python scripts/ci/inputs_hash.py <check>` prints the sha256 of those files' git blobs at the tested commit (git objects, so CRLF and untracked files cannot change it). Editing that file, `inputs_hash.py` or the workflow itself also changes the hash.
- **Proof:** a green run uploads the artifact `proof-<check>-<hash>` as its last step, so a failed, cancelled or skipped run never leaves one. A later run (any PR, or the push after merge) looks it up through the Actions API. Artifacts expire after 30 days; an expired or unreachable proof just means the real check runs.
- **Suite:** the `ci` unit suite keeps three shards. On a reuse hit each shard runs only the tests that read git history (`suite.always_run`: `test_tls_verification`, `test_r3_drift_legs`, `test_r3_stamp_fail_closed`, `test_r3_validate_stamps`, `test_result_store_clean_tree`); a shard with none skips install and pytest. `.md` files that no source file names, and `docs/superpowers/**`, are not suite inputs (proved by changing 54 of them and re-running the whole suite with an identical result).
- **`lint-stamps` is never reused** (about 1.5 min); it runs `scripts/ci/precheck.py --ci`.
- **What reuse does not do:** it does not re-detect drift from outside the repo (Docker base image, apt/pip upgrades). That was true of identical-input runs before, and there is no timed run now (see Cron). A manual **Run workflow** still forces nothing special: if the inputs match a proof it reuses it. To force a real run, change a pinned file (for example bump `SCHEME` in `inputs_hash.py`).
- **Changing what a check reads:** if a check starts reading a new file, add it to `check_inputs.json`, or a stale pass is possible. `tests/unit/test_ci_inputs_hash.py` fails if a workflow `paths:` entry is not in the manifest.
- **Trust:** a proof counts only if its producing workflow run finished `success` and ran in this repo, not a fork (`proof.py lookup` checks both). A branch can still run a green workflow of its own that uploads such an artifact, so a proof is as trustworthy as who can push branches (one owner today; the repo is public, but only collaborators can push). Fork PRs: their runs never count as proofs (`proof.py`), and their workflows wait for owner approval (`fork-pr-contributor-approval` = `all_external_contributors`). Ruleset `protect-phase-and-main` on `phase-r3-fixes` and `main`: PR required (0 approvals), required checks `lint-stamps`, `suite (0)`, `suite (1)`, `suite (2)`, no force-push, no deletion, no bypass. Allowed actions: GitHub-owned plus `docker/setup-buildx-action` and `docker/build-push-action`. Design: `docs/superpowers/specs/2026-12-07-public-repo-hardening-design.md`. If more people get push access, restrict lookup to runs on `phase-r3-fixes` or drop reuse.
- **Time-dependent checks:** reuse is of an exact-input green result, so a test that reads the clock (cert/CRL expiry via `datetime.now()`) or a 1200 s formal time-box is not re-rolled for up to 30 days. To re-roll everything, run the workflow with a pinned file changed (bump `SCHEME` in `inputs_hash.py`); a weekly forced run is a possible later addition.
- **Racing runs:** if two runs with the same hash both miss, the second `Record proof` upload hits a name conflict; that step is `continue-on-error` so it cannot turn a green check red.
- **Docker integration (C-04):** `nightly-docker.yml` uses the same two steps (`docker` manifest entry: everything except `docs/superpowers/**` and unreferenced `.md`, so any code change reruns it). The secrets guard always runs, even on a reuse hit.

## Before you push (laptop or cloud session)

```
python scripts/ci/precheck.py          # lint on changed .py, results/ append-only, stamps, affected tests, forecast
python scripts/ci/precheck.py --install-hook   # optional: run it automatically on git push
```

It needs only Python and ruff (no Docker, no `gh`), so a cloud session runs it exactly like the laptop. It prints a forecast per cloud check (`reuse likely` or `will run ~N min`). The `ci` `lint-stamps` job runs the same script with `--ci`, so the verdicts cannot drift. CI never depends on you running it: skipping it costs minutes, not correctness. Put this line in every builder brief.

# Task 0 spike result: how a green result can be reused (2026-12-06)

Scratch repo `V1702/ci-cache-spike` (public, synthetic workflow only, no project content). `hit` = the check found an earlier green result for identical inputs.

## Part 1: `actions/cache` keyed on the input hash

| case | what | hit? | run |
|---|---|---|---|
| a | PR, first run | miss | 47625137009 |
| b | same PR, docs-only push (inputs identical) | **hit** | 47625172244 |
| c | same PR, changed input | miss | 47625205484 |
| d1 | failing run (proof written, job red) | red | 47625243231 |
| d2 | same inputs again | **miss** (failed run saved nothing) | 47625279235 |
| g | run cancelled mid-job, then same inputs | **miss** (cancelled saved nothing) | 47625349169 |
| e | PR merged, push run on `main`, identical inputs | **miss** | 47626386210 |
| f | second PR, inputs equal to a first-PR result | **miss** (PR caches are not shared) | 47625416452 |
| f2 | second PR, inputs equal to a result already on `main` | hit | 47625452683 |

Finding: `actions/cache` works inside one PR, but a result produced in a PR is invisible to the push run after merge and to other PRs. For formal that means the 81-minute run repeats at merge. Cache alone is not enough.

## Part 2: artifact lookup (`MECHANISM = api`)

Each run computes the hash, asks `GET /repos/{repo}/actions/artifacts?name=proof-<check>-<hash>` for a non-expired artifact, and uploads that artifact as its **last** step (reached only on success). Needs `permissions: actions: read`.

| case | what | hit? | run |
|---|---|---|---|
| api1 | PR, first run, new inputs | miss | 47625538169 |
| api2 | same PR, docs-only push | **hit** | 47625565454 |
| api3 | PR merged, push run on `main`, same inputs | **hit** | 47625599902 |
| api4 | failing run | red, no artifact | 47625648499 |
| api5 | same inputs again after failure | miss (ran real check) | 47625687837 |
| api6 | different PR, inputs equal to an earlier green result | **hit** | 47625727791 |

Artifacts listed afterwards: one per distinct green hash, none for the failed-only hash until it later passed.

## Decision

`MECHANISM = api` (artifact-existence lookup). It is visible across PRs, merges and branches, and a failed or cancelled run cannot create a proof. `actions/cache` is not used for proofs. Retention 30 days; an expired proof just means a real run. Costs: each job needs `actions: read`; one API call per run.

## Part 3: the real composite action and `proof.py` (Task 4 replay)

Scratch repo (now private) with the repo's actual `.github/actions/proof`, `proof.py`, `inputs_hash.py`, and a synthetic 60 s "heavy check".

| # | case | outcome | job secs | run |
|---|---|---|---|---|
| 0 | push to `main`, new inputs | real run, proof recorded | 67 | 47630257221 |
| 1 | PR, new inputs | real run, proof recorded | 65 | 47630381593 |
| 2 | PR, docs-only push (same inputs) | **reused**: heavy skipped, job green | **6** | 47630493551 |
| 3 | PR, input changed | real run | 69 | 47630516042 |
| 4 | PR, broken input | red, **no proof** | 10 | 47630627888 |
| 5 | fix back to case-3 inputs | reused (inputs equal a green run) | 6 | 47630664279 |
| 6 | broken input pushed again | red again, never reused | 5 | 47630702534 |
| 7 | merge, push run on `main` | **reused** across PR to main | **5** | 47630739726 |
| 8 | proof deleted (simulated expiry), docs-only push | real run, proof re-recorded | 65 | 47630773582 |
| 9/10 | run cancelled mid-check, then same inputs | cancelled left no proof; next run real | 308 | 47630971710 |
| 11/12 | `actions: read` removed: lookup 403 | warning, real run both times, job green (fails open) | 67 / 68 | 47631472048 / 47631587671 |
| 13 | two concurrent runs, same new inputs | both real and green; two artifacts of one name, harmless | 65 / 66 | 47631729239 / 47631737387 |

Proofs on record after the sequence: one per green hash only, none for the broken inputs. Not yet exercised: the Docker workflow (C-04 is not merged into this base), and `ci.yml` (Task 5).

## Part 4: `ci.yml` suite job (Task 5 replay)

The replay workflow is generated from the real `ci.yml` suite job (only the install line and the lint job differ), with six 8-second tests and one history test (`always_run`).

| case | what | shard 0 / 1 / 2 | run |
|---|---|---|---|
| A | PR, new inputs | all install + pytest, proofs recorded (28 / 32 / 27 s) | 47632060468 |
| B | docs-only push | shard 0: install + **1 test (the history test)**; shards 1, 2: install and pytest skipped (9 / 6 / 15 s), job green | 47632142655 |
| C | test file edited | all three run in full again (27 / 29 / 27 s) | 47632191592 |

`lint-stamps` is left unchanged (ruling: about 1.5 min, depends on the merge-base, not worth the risk). GitHub bills each job in whole minutes, so the real saving on a hit is the 3 x ~7 min shards becoming roughly one 3 to 4 minute shard (the 170 s `test_r3_drift_legs`) plus two near-empty jobs.

## Part 5: `precheck.py` against the real failure history (Task 7)

All 13 failed `ci` runs since 2026-12-04 were replayed: 12 failed in `lint-stamps` (2 ruff, 10 stamps), 1 in the unit suite. Each of the 12 commits was checked out and `precheck.py --ci` run with that commit's own stamp validator, against the PR's base as it was before it merged (the first parent of the merge commit).

| result | runs |
|---|---|
| **Reproduced locally, same failing step as CI** | **9 of 12** (2 ruff F841/F401-class findings, 7 stamp/`results/` failures) |
| Passes with today's logic | 3 of 12 (all `bc121200`: the old inline step validated two stamp batches as one; the per-`git_sha` grouping that is now in the workflow accepts them. Current CI passes them too, so these were a since-fixed CI bug, not catchable failures) |
| Not catchable by design | 1 (unit-suite failure in C-01) |

Two traps found while replaying, both mistakes in the replay and not in the script: PRs that have since merged have an empty diff against today's base, and a missing PR lookup defaulted the base to `main`. Both would have produced false "pass" or false "fail" results; the final run uses the pre-merge base. One real catch worth keeping: at `961965e`/earlier commits a `results/r3_gate/report.jsonl` containing a plain-text line crashed the validator with a traceback; `precheck.py` now reports a crashed validator as a clean failure.

Equivalence: the same lint/results/stamps verdict (`PRECHECK OK`, 10 changed .py files) from the worktree and from a fresh clone of the branch (stand-in for a cloud session); only the forecast differs, because it depends on the branch's upstream.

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

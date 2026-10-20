---
name: verify-gate
description: Run one verify_<phase>.py harness alone and report PASS/FAIL tersely. Use when the user says "run the gate", "verify r3", "/verify-gate <phase>".
disable-model-invocation: true
argument-hint: <phase, e.g. r3 | r2 | workstream_d> [extra args/env for this run]
---
Run the gate for phase `$ARGUMENTS` (first word = phase; anything after it is extra args/env from the user and overrides the plan).

0. Phase constraints: read ONLY the `## Gate preconditions` section of `<PHASE>_PLAN.md` (uppercase phase) if the file and section exist. Apply what it lists: env vars, Docker containers that must be up, board programmed, run counts, an explicit-go requirement. If it requires a go (sims/formal/Vivado/board) and the user's message gave none, stop and ask. No section → use the defaults below.
1. If `verify_<phase>_result.json` exists at repo root, move it to `results/<phase>/` with a timestamp suffix (results/ is append-only; never delete). A stale result blocks the next run.
2. Check nothing else heavy is running (no pytest, no training). Harnesses have wall-clock checks that fail under load.
3. Run `python verify_<phase>.py 2>&1 | tail -40` in the FOREGROUND (never `&`), with the env/args from step 0.
4. Read the new result JSON. Report in ≤10 lines: overall PASS/FAIL, each failing check with measured value vs threshold, HEAD sha, and the preconditions applied. Quote numbers exactly; never round a FAIL into a PASS.
5. Do not fix anything, commit, or re-run. Stop and wait for the user.

# Hardware Zero-Trust IoT with Side-Channel AI Defense

Rules only. History lives in `*_RESULT.md`, `current_state.md`, `FUTURE_WORK.md`.

## Environment
- Windows 11, no WSL for the build. Bash = Git Bash; PowerShell 5.1. Python 3.13. Vivado at F:/2026.1.
- Verilator 5.020 / cocotb / Yosys live in Docker image `ztiot-vlsi:v9-r3` (repo mounted at /repo), not on the host. Lint: `docker run --rm -v "$PWD:/repo" -w /repo ztiot-vlsi:v9-r3 verilator --lint-only <file>`.
- Never write repo Markdown with PowerShell `Set-Content`/`Add-Content` (mojibake). Use Write/Edit.

## Workflow
- One backlog item per session: open it, close it (`/close-item`), stop. Split rather than spill.
- Plans live in the repo as `*_PLAN.md` (gates, traps, stuck-protocol), not in chat.
- Gates: `/verify-gate <phase>`. Results under `results/<phase>/` are append-only.
- Nothing is pushed. Commit locally only; push only on explicit user instruction.
- Deployment is batched at the end; "done, not promoted" is a normal terminal state.

## Tests
- Run the full suite ALONE (`python -m pytest -q`). `quiet_host` tests (test_ai_response::test_handle_attack_dispatch) are skipped unless `ZT_QUIET_HOST=1`; phase gates run the suite once with `ZT_QUIET_HOST=1` on a quiet host; the suite never inherits `ZT_ALERT_WEBHOOK_URL` unless `ZT_TEST_LIVE_WEBHOOK=1`.
- Report numbers exactly; label synthetic vs real-silicon data.

## Models
- Never use the driver's clean stage or probe through the driver script: it clobbers deployed v5.
- calib/adv screening overwrites deployed artifacts: back up + EXIT trap; never pair `&` with background runs.
- Deployed `.h5`/`.tflite` md5s are evidence; never fp16 the v6 aux gate.

## Hardware (Nexys A7-50T)
- Capture stimulus: BTNU only, never CPU-RESET.
- A corrupted ILA readback is recoverable; never reprogram the board to recover one.
- Re-synthesis, sims, formal and Vivado runs need an explicit user go.

## Secrets
- The ntfy topic in `ZT_ALERT_WEBHOOK_URL` is a secret; never commit or echo it.

## Hooks (`.claude/hooks/`)
- `guard.py` blocks the commands above. If it blocks prose (e.g. a heredoc mentioning a banned flag), write the file with Write instead; never weaken the guard.

## Review
- Non-trivial `vlsi/` diffs: run the `rtl-formal-reviewer` agent before committing.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

Rules:
- When graphify-out/graph.json exists, run `graphify query "<question>"` before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. Read raw files only for lines the graph or an earlier read already located. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
- A committed graphify-out/graph.json is rewritten whole on every build, so a large diff to it in a pull request is expected. Do not flag it as churn or suggest skipping the graph rebuild or its hooks.

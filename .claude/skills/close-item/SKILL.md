---
name: close-item
description: Close out the current backlog item: RESULT doc, short current_state.md, commit, memory update. Use when the user says "close it out", "wrap up", "/close-item".
disable-model-invocation: true
argument-hint: <ITEM name, e.g. R3>
---
Close out item `$ARGUMENTS`. One item per session; after this, stop.

1. Run the full suite ALONE: `python -m pytest -q -p no:cacheprovider 2>&1 | tail -5`. Record N passed / M failed. If a known wall-clock test fails, re-run just it alone before calling it a regression.
2. Write `$ARGUMENTS_RESULT.md` (repo root): verdict on line 1, gates table with measured values, what was NOT done and why, open questions owed to the user. Label synthetic vs real-silicon data.
3. Update `current_state.md`: terse, ≤30 lines total. Verbose notes go in the RESULT doc.
4. Tick the item in `FUTURE_WORK.md` if it is there.
5. Stage only files this item touched (no `git add -A`); commit message leads with the verdict and ends with the suite count. Do NOT push.
6. Write/update ONE memory file for the item plus its one-line pointer in MEMORY.md; mark superseded entries.
7. Reply in ≤8 lines: verdict, commit sha, suite count, what is owed to the user.

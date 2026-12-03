# PR Acceptance Criteria

A pull request is merged only if **every** applicable item below is met. The reviewer
checks each one against evidence in the PR, not against the author's statements. One
unmet item means REJECT or APPROVE WITH NOTES with a fix list; it never means merge.

## A. Always

- [ ] Closes exactly one backlog issue (`Closes #n`, backlog id in the title).
- [ ] Head branch is named `<issue-id>-<slug>`; no `claude/...` (or other tool-named) branch is pushed.
- [ ] Branch is from the issue's phase branch; target is not `main` (except an
      owner-approved phase close).
- [ ] The issue's execution lane was respected: no board, Vivado or deployed-host
      work in an `exec:cloud` issue, and no board result simulated or mocked.
- [ ] Full test suite run alone before the code commit; counts pasted.
- [ ] CI (unit suite, lint, stamp validator) green.
- [ ] No secrets, keys, certificates, tokens or PINs added (gitleaks clean).
- [ ] No AI attribution in commits, trailers, PR text, docs, code comments or tags.
      Author is the repo's configured identity.
- [ ] No tool-instruction files (`CLAUDE.md`, `AGENTS.md`, `.claude/`, `.codex/`).
- [ ] No patent text in the repo.
- [ ] No history rewrite, no force-push of a shared branch.
- [ ] The PR states what was NOT done and NOT checked.

## B. Evidence and claims

- [ ] Every number in docs, README or PR text cites a committed result file and
      carries its evidence tier: MEASURED-HW, POST-ROUTE, GATE-SIM, RTL-SIM, FORMAL,
      SW-MEASURED, SW-SYNTHETIC, MOCKED, DESIGNED-ONLY, NOT-DONE.
- [ ] No tier upgraded (simulated = RTL-SIM, not MEASURED-HW; a replay of recorded
      data = SW-MEASURED replay, never gate evidence).
- [ ] Exploratory analyses are labelled EXPLORATORY and carry no PASS/FAIL.
- [ ] No mocks on any path behind a latency, rate, durability or end-to-end claim.
- [ ] No latency/rate/durability figure taken from a CI runner or cloud container.
- [ ] Over-claims removed: nothing stronger than the evidence ("silicon-proven",
      "sub-100 ms", "inter-device unique") unless measured at that tier.

## C. Gates, thresholds and pre-registration

- [ ] No acceptance threshold changed after data exists. A missed target stays missed.
- [ ] Any correction made before data exists is an append-only amendment entry
      (RC-<phase>-n) with its reason.
- [ ] Every new acceptance check is pre-registered and committed before its data,
      with an operating-characteristic check coded and unit-tested.
- [ ] No gate that cannot fail; no gate that cannot reasonably pass (OC shown).
- [ ] FAIL/INCONCLUSIVE results are recorded as such and the run stopped; no retry on
      the same bitstream.
- [ ] Latency claims: >= 3 runs of >= 200, p50/p95/p99/max per run, gate met in EVERY
      run, every event over SLA listed.

## D. Tests

- [ ] Every negative check ("refuses X") is shown failing with its guard disabled,
      and is paired with an accepts-good case.
- [ ] Mutation controls are per rule, not one switch for the whole guard.
- [ ] Bug fixes carry a test that failed before the fix.

## E. Results and stamps

- [ ] Results are append-only; no existing result file edited or deleted.
- [ ] Each result is stamped (git_sha + batch_nonce) and the validator output is pasted:
      strict at the code commit, planted-stale FAIL, and `--data-commits-ok` PASS after
      the data and docs commits.
- [ ] Commit order: code + config, then data alone, then docs; registration commits
      contain docs only.
- [ ] Raw hardware files are hash-manifested; manifests verified in a clean clone.

## F. RTL / hardware-specific

- [ ] RTL changes: lint clean, RTL-SIM regression and formal (P1-P7, P2F, covers,
      mutation matrix) green in the nightly job on the PR head.
- [ ] CDC: every new crossing constrained and listed.
- [ ] LUT estimate or post-route utilisation vs the 24,450 LUT budget stated.
- [ ] Secret-carrying registers: zeroization and key-cone properties updated.
- [ ] Bitstream changes: hash recorded; on-chip R3 checks re-run before any claim.
- [ ] Board sessions: pre-flight checklist complete; no deployed-system change during
      the window; serial and bitstream hash checked.

## G. Phase close only

- [ ] Verify batch all-PASS on a clean tree at one SHA.
- [ ] Strict stamp validation of every stage file; planted stale file fails.
- [ ] Hardware raw data re-analysed from hash-manifested raw files (RC-R3-5).
- [ ] Every metric meets its target.
- [ ] `current_state.md` updated; tag created; owner approval recorded.

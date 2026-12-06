# Task 6: measured before optimizing (2026-12-06)

Average step time over the latest green runs (6 `ci`, 2 formal, 4 RTL):

| workflow | step | avg |
|---|---|---|
| ci / suite | unit suite shard 0 / 1 / 2 | 289 / 229 / 231 s |
| ci / suite | Install (pip cache already on) | 53 s |
| ci / suite | setup-python, checkout | 12 s, 7 s |
| formal | proofs, covers, mutation matrix | 4200 s |
| formal | build formal image | 122 s |
| RTL | Verilator lint + sim | 197 s |

Whole-job times of recent `ci` shards: 230-412 s.

## Rulings
- **Shard rebalancing: not done.** GitHub bills the sum of jobs (each rounded up to a minute), not the slowest shard, so a better balance changes wall time by about a minute and billed minutes by about zero.
- **Cached venv instead of 3 installs: not done.** 53 s per shard with the pip cache already on; restoring and unpacking a multi-GB venv is not faster, and it adds a cache that can go stale.
- **Docker layer cache: not done.** The formal image is 122 s of about 4,300 s (3%), RTL's is inside 197 s; the cache needs buildx setup and adds a staleness risk for small gain.
- **`cancel-in-progress: true` for formal/RTL: not done, and the plan's idea is reversed.** With proof reuse, a later push with identical inputs hits the proof of the run still in flight once it finishes; cancelling that run at minute 70 for a docs-only push would waste 70 minutes and re-run it. Waiting is free (the queued run takes seconds). A changed input does waste the stale in-flight run; that stays an owner trade-off (see the report).
- **Option left for the owner, not applied:** splitting the 24-mutant formal matrix into parallel jobs cuts wall time from about 81 min to about 25 min, but each extra job repeats the 122 s image build (about +8 billed min). That trades billed minutes for waiting time, which the owner ranked second.

Net: the large saving is A (reuse), measured in Tasks 4-5 and proven end to end in Task 9. B contributes nothing worth its risk.

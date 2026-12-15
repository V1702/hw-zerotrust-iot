# L-07 (#8) amendment: the L-07 run does not need the AC adapter all session

Docs-only record under `docs/prereg_r3_l07_reverify.md`. This changes a **host condition**, not a judge: no threshold, verdict or record of
`reverify_l07.py` / `l07_analyze.py` changes. Owner ruling 2026-12-15: sitting on AC for a 4 to 9 h run wears the battery. Like the B1 lid and
Windows-update waivers, it is recorded here and not edited quietly. Code: `vlsi/r3/host/l07_session.py` (`L07_HOST_RULES`, `power_gate`),
`vlsi/r3/host/r3_session.py` (`power_status`, a `rules` argument), tests `tests/unit/test_l07_battery.py`.

| Where | Before | After (L-07 only) |
|---|---|---|
| `start` / `run` host pre-flight | refuse unless AC is in (`r3_session` rule `ac`) | refuse unless AC is in **or** the battery is >= 50 %; an unknown percentage on battery, or a power probe that fails, is a refusal |
| `resume` | refused on battery | never refused for power (the watcher decides) |
| between blocks | nothing | the watcher logs `{utc, block, ac, pct, paused}` to `RAW.power.ndjson` (beside the raw; the raw and its records are unchanged) and, unplugged with the battery < 25 %, **pauses before the next block** (polls every 30 s, prints the plug-in request, resumes by itself when AC is back or the battery is >= 25 %) |

Rules of the watcher: it never STOPs, never reprograms, never touches the board and is no judge; a pause happens only between blocks, where every
B1/B2 block programs the board itself, so no block depends on the previous boot. A failed power read is logged and the run goes on. A pause can
last as long as the owner is away; a host that dies on a flat battery is a power loss like any other (a STOP on resume or a host error).
Accepted risks (review): the pause has no upper bound and the battery keeps draining while it waits, so if nobody plugs in, Windows' critical-battery action (about 5 %) ends the host and the board's USB power: that is a power loss like any other, not a verdict. An unplugged host whose percentage is unknown never pauses (logged, run goes on). The gap between blocks is unbounded; no B1/B2 judge assumes a bounded gap (every block programs the board itself and is judged on its own records), and the sidecar is the only record of a pause. The sidecar is committed with the raw in the data PR.

The shared `r3_session` rule `ac` is unchanged for the other sessions (A/B, drift legs).

Host settings for an L-07 day (owner, logged in the session notes): lid open; sleep never; hibernate off; lid-close action "Do nothing" on AC **and
on battery** (`powercfg /setdcvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0` then `powercfg /setactive SCHEME_CURRENT`; check with
`powercfg /q SCHEME_CURRENT SUB_BUTTONS LIDACTION`); screen off allowed; Windows-update active hours set. Owner practice: unplug at <= 80 % (or use the
vendor charge limit) and plug in when the pause message appears; do not sit at 100 % on AC.

The OC stamp goes stale with this code change; the restamp follows the merge and must print identical except `git_sha` and `batch_nonce`.

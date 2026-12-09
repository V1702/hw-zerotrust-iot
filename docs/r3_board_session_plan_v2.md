# Plan: two R3 board sessions on 6698a72d (v2, REGISTERED)

> **REGISTERED 2026-12-04 (batch L, C-27).** Owner approval 2026-12-04, PR #56 owner decisions comment (https://github.com/V1702/hw-zerotrust-iot/pull/56#issuecomment-7400551866),
> conditional on the fix list, this docs-only commit validating, and reviewer re-review. A6 (CI green) waived by the owner
> for C-27 only; compensating control: reviewer re-ran the R3 tests (68 passed) and the stamp validator. Session window:
> Session A on any day 2026-12-05..2026-12-13; Session B on a later calendar day, no later than 2026-12-20; missing the
> window means an amendment, not a void. Criteria below are frozen by this registration commit. Supersedes the VOID
> one-session plan of c8e4ec5 (`docs/r3_board_session_plan.md`, kept as the void record).
> Analysis code `vlsi/r3/host/prereg_oc_r3.py` and harness `vlsi/r3/host/r3_session.py` at e420671; OC
> `results/r3/e420671_20261203T195854Z_prereg_oc.json` (nonce bc0e3a4d749a8960); amendments SESSION-K1, RC-R3-12.
> **Re-registered 2026-12-09 (C-35, #96; owner approval https://github.com/V1702/hw-zerotrust-iot/pull/95#issuecomment-7543908500):**
> harness `vlsi/r3/host/r3_session.py` at ea33d11, which carries RC-R3-15 (HwIO.serial compared the board without its
> channel letter, so Session A's start was refused on 2026-12-09 before any data or programming); stamp validator
> `vlsi/r3/host/validate_stamps.py` at b1a1568, which carries RC-R3-13-note-3 (supersede hash, LF or CRLF form of a
> .json result). OC `results/r3/b1a1568_20261209T080445Z_prereg_oc.json` (nonce c8e9333a0ea8ef62), at the end of the
> restamp chain e420671 -> a7f98fd -> 9f2c854 -> b1a1568. Apart from the stamp fields (git_sha, batch_nonce):
> a7f98fd -> 9f2c854 and 9f2c854 -> b1a1568 are identical in every field. e420671 -> a7f98fd has the same counts, pass
> rates and verdicts, but 17 float values in h3_temp_step_oc differ (median_k, median_k_hw, resid_sd; largest relative
> difference 2.4e-11). Criteria, plan SHAs and analysis code unchanged.
> **Re-registered 2026-12-09 (C-36; owner approval given to the builder in the C-36 session on 2026-12-09, to be
> confirmed on the PR):** the afc75b3 registration's Session A (started 14:46 IST, nonce 160c274394f7dcdb) STOPPED at
> 16:09 IST in block 1 on a false "reprogram or power loss": a torn 48-bit cycle-counter read (the low word carried
> between the two word reads, +2^32 counts). The board stayed powered and was never reprogrammed. By rule that STOP is
> final for the afc75b3 registration; its raw (sha256 b1ea406b...a3c3) is kept uncommitted by owner decision and is not
> used by any analysis. Harness `vlsi/r3/host/r3_session.py` and `r3_hw.py` at 5aa6b89, which carries RC-R3-16
> (hi-lo-hi counter reads, steady session clock), RC-R3-17 (only a real board event stops a session: retry backoff and
> link reopen, sysmon restart, resume on the monotonic clock, bounded read loops, host pre-flight, Session B half-fit
> estimate), RC-R3-18 (a programming failure before t0 is an abort, not a STOP; owner ruling) and RC-R3-19 (start and
> run refuse off the registration commit; `preflight` command). OC `results/r3/5aa6b89_20261209T160250Z_prereg_oc.json`
> (nonce b3e141644f9e3c05), restamp chain b1a1568 -> 19fc056 -> 5aa6b89: identical to the b1a1568 stamp
> apart from git_sha and batch_nonce. Criteria, plan SHAs (A 4d335fc0, B ac33c956), analysis code and the session
> window unchanged.
> No board time is authorised by registration alone. Any result is EXPLORATORY characterisation, MEASURED-HW, loaded dev host.

## Sessions (K1)

Two sessions on separate calendar days. Each has its own measured power-off ≥ 60 min before programming (a pre-flight
step, not a harness check), one programming, one hold-off. Pre-regs: Session A `docs/prereg_r3_temp_step_v2.md`
(§3 steps, §3b recal cycles, RC-R3-11, RC-R3-12); Session B `docs/prereg_r3_effect_ladder_v2.md` (criteria unchanged, K3).

| | Session A | Session B |
|---|---|---|
| content | hold-off 2.0 h (first 10 min `recal_at_programming`), 8 plateaus ±2.0 °C, 9 recal cycles (R 2,5,10,5,10,2,10,2,5 min + 15 min serving) | hold-off 0.5 h (first 10 min `recal_at_programming`), 72 seeded waster on/off pairs (seed 20261103, order as in the void plan) |
| blocks | 11 | 4 |
| powered / total incl. power-off | 9.95 h / 10.95 h | 3.15 h / 4.15 h |
| plan SHA-256 (`r3_session plan A\|B`) | `4d335fc0eb0fd6fd28ed0f3ec94e869ce9bb0e1aae56fa543a03b0d9811cdcb7` | `ac33c9562583f3da12e3a410c887e1a4c381708f04b0ee82b3d4aec811d3cf88` |
| command | `r3_session start A` | `r3_session start B RAW_A` |

The cooldown segment is dropped: nothing follows the waster, and nothing waster-heated precedes the temperature data.
Session B refuses to start unless RAW_A is the raw of a complete, unstopped Session A with the same registration SHA and plan
SHA, hash-manifested to its last byte, and was run on another local calendar day (`r3_session.A_RULES`, one tested row each).

**Session dates (owner, 2026-12-04): Session A on any day 2026-12-05..2026-12-13; Session B on a later calendar day, no later than 2026-12-20. Missing the window means an amendment, not a void.** Session A first. The earlier dates (2026-11-04/05)
have passed. Start only after the `\ZTIOT-PKI-Renewal` task's scheduled run that day (10:00 from 2026-12-09; it was 09:00, moved by the owner on 2026-12-08 because the laptop missed 09:00 two days running) has completed clean (SESSION-D4); the task is never disabled.

## Checkpoints, resume, guards

Blocks are ≤ 1 h; each ends with a fsync'd checkpoint and a line in `RAW.sha256.jsonl`. Resume (`resume RAW`) re-attaches
without programming and restarts the interrupted block; one resume per block; no resume after power loss, reprogram, a hash
mismatch, HEAD moved, or a changed plan SHA. Analysis uses only the attempt of each block that reached its checkpoint
(`r3_session.final_attempt`, harness finding 7). A torn trailing line does not prevent resume (finding 8). A programming
failure or interrupt is a recorded STOP (finding 8). One harness per board: an OS-held lock (finding 9). Guards, one
mutation switch each (finding 12): reprogram, alarm, margin, state, die T outside 30-50 °C, 3 sysmon failures; identity:
serial, bitstream. BTNU only, never CPU-RESET. The board is never reprogrammed to recover anything.

## Not decided here

Any gate threshold or detection claim; whether a rebuild follows.

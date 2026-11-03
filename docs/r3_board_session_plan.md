# Registered plan: one R3 board session on 6698a72d (temperature steps + recal cycles + waster positive control)

> **REGISTERED 2026-11-03. Criteria frozen.** Owner decisions D1-D4 (`config/r3_amendments.json`: RC-R3-10-note-2-D1,
> EL-D2, RC-R3-11, SESSION-D4). Analysis code: `vlsi/r3/host/prereg_oc_r3.py` at 019098c. OC result:
> `results/r3/019098c_20261103T154237Z_prereg_oc.json`, nonce 3b78a3c36a03c3a6 (data commit e820823). Session
> harness: `vlsi/r3/host/r3_session.py` at 019098c. Registration commit: the last commit touching this file (the
> harness refuses any later change). No board time is authorised by registration alone. One run on 6698a72d; a
> STOP, FAIL or INCONCLUSIVE outcome is final, and a new attempt needs a new registration.

It combines three registered
pre-registrations into one programming of 6698a72d:

- `docs/prereg_r3_temp_step.md` §3 (temperature steps);
- `docs/prereg_r3_temp_step.md` §3b (F7 recal cycles with the output withheld);
- `docs/prereg_r3_effect_ladder.md` (waster on/off positive control).

Each keeps its own analysis and acceptance rules. Any result is EXPLORATORY characterisation, MEASURED-HW, loaded dev
host.

## Order and why

The waster heats the die. If it ran early, its heat would leak into the temperature-step and recal data. So:

1. temperature steps and recal cycles first;
2. then a cooldown to the baseline temperature;
3. then the waster pairs, last.

Die temperature and VCCINT are logged at every readout throughout (JTAG `hw_sysmon`, the leg 1 cadence, same in every
segment).

| # | segment | content | hours | blocks (≤ 1 h) |
|---|---|---|---|---|
| 0 | power-off | Measured unpowered ≥ 60 min before programming (as leg 1) | 1.0 (unpowered) | - |
| 1 | program + hold-off | One programming, never repeated. The first 10 min are marked `recal_at_programming` (nested 2/5/10-min means). Hold-off to t = 2.0 h | 2.0 | 2 × 1.00 h |
| 2 | temperature steps | base → warm → base → cool → base → warm → cool → base, 8 × 34.5 min (30 min plateau + transition share), **±2.0 °C about base (4 °C span, RC-R3-11)** | 4.6 | 5 × 0.92 h |
| 3 | recal cycles | At base: 9 cycles, R order 2, 5, 10, 5, 10, 2, 10, 2, 5 min, each + 15 min serving. Output closed | 3.1 | 4 × 0.775 h |
| 4 | cooldown to baseline | ±0.3 °C of the segment-3 mean die T and \|dT/dt\| < 0.05 °C/min held 10 min; cap 60 min | 0.5 nominal, ≤ 1.0 | 1 × ≤ 1.00 h |
| 5 | waster pairs | **72 pairs** of 1 min L0 / 1 min L1, order seeded (20261103) at plan time, never redrawn. T at every readout; per-pair ΔT reported | 2.4 | 3 × 0.80 h |
| 6 | close | End HEAD check, manifest, stamp | 0.25 | - |
| | **total** | | **13.85 (12.85 powered); 14.35 if the cooldown runs to its cap** | **15 blocks** |

**FLAG: the total exceeds 14 h if the cooldown runs to its 60-min cap (14.35 h).** Nominal is 13.85 h. The owner should
accept 14.35 h as the worst case, or shorten something before registration. No shortening is made here.

Hours and blocks are computed by the harness (`python -m vlsi.r3.host.r3_session plan`), not by hand.

**Start time (SESSION-D4).** Not before the `\ZTIOT-PKI-Renewal` run of **2026-11-04 09:00** has completed and
`logs/pki_lifecycle.log` shows a clean run. The task is not disabled. Earliest schedule on 2026-11-04:

| step | earliest (IST) |
|---|---|
| PKI run complete and log checked clean | 09:15 |
| pre-flight (`docs/r3_board_session_preflight.md`) | 09:15-09:45 |
| measured power-off starts | 09:45 |
| programming (t = 0) | 10:45 |
| end of close, nominal | ≈ 23:36 |
| end of close, cooldown at cap | ≈ 00:06 on 2026-11-05 |

The **waster burst caveat** (found while building the harness): `cm_check_d.burst()` turns the workload on with
`stim = False`, which clears the waster bit. The harness wraps the board so that on-halves keep `stim_req = 1` during
each burst (`vlsi/r3/host/r3_session.py` `_Stim`). Between bursts the workload is off, so the waster duty cycle in an
on-minute equals the burst duty (0.25 s burst at a ≈ 0.44 s readout cadence, about 57 %), as for every ring readout.

## Checkpointed 1-h segments, resume from checkpoint

- Segments 1-5 are cut into blocks of 1 h or less (15 blocks: hold-off 2, steps 5, recal 4, cooldown 1, waster 3).
- Each block appends to one stamped raw file (one SHA, one nonce for the whole session).
- At the end of each block, a checkpoint record is fsync'd: the block id, the last readout index, the step / recal /
  pair state, and the sha256 of the raw file so far.
- **Resume after a host fault (crash, sleep, host-link loss) while the board stays powered and programmed:**
  1. Re-attach without programming.
  2. Check that the core state is still uncalibrated, the output closed, and `stim_req` = 0.
  3. Check that the raw file's sha256 up to the checkpoint matches.
  4. Restart the interrupted block from its beginning. Its partial readouts stay in the raw file, marked
     `abandoned_partial`, and are excluded from the analysis.

  A waster pair cut mid-pair is redone in full. The pair seed sequence continues; it is not redrawn.
- **No resume (STOP, recorded) if:**
  - board power was lost, or the board was reprogrammed: the programming-time anchor and settling clock are gone, and
    reprogramming to recover is forbidden;
  - the raw sha256 does not match the checkpoint;
  - HEAD moved;
  - the interrupted block was resumed once already. That is the one retry per block. It is not a retry of a
    registered verdict, since no verdict is computed before the session ends.
- A corrupted readback is recovered as before. The board is never reprogrammed to recover one.

## Guards

These are the union of the three drafts:

- any calibrated state, output open, ALARM or margin_q → STOP;
- die temperature outside 30-50 °C → STOP;
- 3 consecutive failed sysmon reads → STOP;
- RC-R3-8 pre-flight;
- BTNU only, never CPU-RESET.

## Board hours vs separate sessions

Separately: temperature steps + recal ≈ 10.7 h, plus the waster positive control ≈ 2.75 h, so ≈ 13.45 h with two
power-offs and two programmings. Combined: ≈ 13.85 h (72 pairs, 4 °C span). The saving is one power-off, one programming and one hold-off
(net about 1 h, after adding the cooldown).

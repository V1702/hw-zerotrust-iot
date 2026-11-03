# DRAFT: one R3 board session on 6698a72d (temperature steps + recal cycles + waster positive control)

**Status: DRAFT plan for owner review. It authorises no board time and registers nothing.** It combines three DRAFT
pre-registrations into one programming of 6698a72d:

- `docs/prereg_r3_temp_step_DRAFT.md` §3 (temperature steps);
- `docs/prereg_r3_temp_step_DRAFT.md` §3b (F7 recal cycles with the output withheld);
- `docs/prereg_r3_effect_ladder_DRAFT.md` (waster on/off positive control).

Each keeps its own analysis and acceptance rules. Any result is EXPLORATORY characterisation, MEASURED-HW, loaded dev
host.

## Order and why

The waster heats the die. If it ran early, its heat would leak into the temperature-step and recal data. So:

1. temperature steps and recal cycles first;
2. then a cooldown to the baseline temperature;
3. then the waster pairs, last.

Die temperature and VCCINT are logged at every readout throughout (JTAG `hw_sysmon`, the leg 1 cadence, same in every
segment).

| # | segment | content | hours |
|---|---|---|---|
| 0 | power-off | Measured unpowered ≥ 60 min before programming (as leg 1) | 1.0 (unpowered) |
| 1 | program + hold-off | One programming, never repeated. The first 10 min are marked `recal_at_programming`, with nested 2/5/10-min means. Then hold-off to t = 2.0 h | 2.0 |
| 2 | temperature steps | base → warm → base → cool → base → warm → cool → base, 30 min each, plus transitions (temp-step §3) | 4.6 |
| 3 | recal cycles | At base (no fan, no enclosure): 9 cycles, R order 2, 5, 10, 5, 10, 2, 10, 2, 5 min, each followed by 15 min of serving (§3b). Output closed | 3.1 |
| 4 | cooldown to baseline | Wait until the die temperature is within ±0.3 °C of the **baseline**, and \|dT/dt\| < 0.05 °C/min has held for 10 min. The baseline is the mean die temperature of the segment-3 readouts. Cap: 60 min; if the criterion is not met, the waster segment is not run (temperature-confounded) and the session ends | 0.5 (est.; ≤ 1.0) |
| 5 | waster pairs | 30 pairs of 1 min L0 / 1 min L1, randomised order (ladder §3). Temperature at every readout; per-pair ΔT reported | 1.0 |
| 6 | close | End HEAD check, manifest append, stamp | 0.25 |
| | **total** | | **≈ 12.45 (11.45 powered); ≤ 12.95 if the cooldown runs to its cap** |

## Checkpointed 1-h segments, resume from checkpoint

- Segments 1-5 are cut into blocks of 1 h or less (13 blocks: hold-off 2, steps 5, recal 4, cooldown 1, waster 1).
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
power-offs and two programmings. Combined: ≈ 12.45 h. The saving is one power-off, one programming and one hold-off
(net about 1 h, after adding the cooldown).

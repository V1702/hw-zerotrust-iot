# R3 session test and verification plan (L-04 / C-36)

Row IDs are those of `docs/r3_session_failure_modes.md`. Tiers: SW-MEASURED replay or fake, never evidence of
the board.

## 1. Unit tests (no board)

| Rows | Test | File |
|---|---|---|
| S1, B8 | torn cycle / timestamp / seq reads against a live-split register fake | `tests/unit/test_r3_hw_split_reads.py` (3ce63f3) |
| S1b | `rd_hilo` with HI changing on every read raises after a bounded number of tries | `test_r3_session_robust.py` |
| S2, T1 | steady clock ignores a wall step; every board path uses it | `test_r3_session_clock.py` (3ce63f3) |
| S3, T2 | resume after a crash with a +30 s wall step in the gap is not a STOP; with a host reboot (monotonic went backwards) the wall clock is used | `test_r3_session_robust.py` |
| S8 | `RingFrozen` from a readout is one STOP naming the ring, with no retries | `test_r3_session_robust.py` |
| S12, B2 | a call that fails twice then works: no STOP, two `retry` records, waits of 1 s and 2 s on the session clock | `test_r3_session_robust.py` |
| S12, B3 | a dead handle that only a reopen heals: no STOP; with `recover` off: STOP | `test_r3_session_robust.py` |
| S13 | an enumeration miss raises (retried), a wrong serial still STOPs | `test_r3_session_robust.py` |
| S15 | one git failure at the end: end record; three: STOP | `test_r3_session_robust.py` |
| S11 | a dead Sysmon is restarted and the run goes on; with the restart off: STOP after 3 | `test_r3_session_robust.py` |
| B6 | burst with a workload that never stops raises instead of hanging | `test_r3_session_robust.py` |
| H1-H3 | session pre-flight refuses on battery, with a pending reboot, under 2 GB free; each rule off lets it through | `test_r3_session_robust.py` |
| H4 | `Recorder.append` survives two PermissionErrors | `test_r3_session_robust.py` |
| T7 | `run`/`resume` set the execution state in the process that runs the board | `test_r3_session_robust.py` |
| S4-S10, S16-S20, D1, D4 | existing guard, resume and Session B tests | `test_r3_session.py` |

Mutation check: every new guard or recovery has a test that fails with it switched off (monkeypatched back to
the 3ce63f3 behaviour).

## 2. Live-register fake (no board)

`tests/unit/r3_fake_board.py`: a `HostLink` stand-in (`read_reg`, `write_reg`, `read_block`, `transact_many`,
`close`) modelling r3_core's read decode on a virtual clock:
- `cyc` = 25 MHz x virtual time, decoded live as `cyc[31:0]` at 0x0C and `cyc[47:32]` at 0x10, no latch;
- `wl_en` (0x30 bit 0) drives `ops_done` (0x24) at the measured op rate;
- a 64-entry freeze ring (0x1000) of contiguous records that `r3_ref.freeze_record` decodes, `fz_status` /
  `fz_count`; SLVERR on diag reads while `diag_open` is clear;
- STATUS QUARANTINED, CM on; sticky ALARM / margin counters;
- every bus access advances the virtual clock 1 ms; `time.sleep` in `cm_check_d` and `HwIO.wait` advance it.

The real `HwIO.readout/status/counters/cycles/recover/close`, `R3Board`, `D.burst`, `frozen_window` and
`DL.compact` run over it. Not covered: the FTDI driver, pyserial, Vivado and JTAG timing.

Fault injection (each alone, then all together):
- a counter carry every 171.8 s, with the virtual clock pushed across it between the two word reads;
- wall-clock (NTP) steps of +-30 s;
- bus errors (`HLError`) below the 3-try limit; one dead handle healed by reopen;
- sysmon failures (1 or 2 in a row); one Vivado death;
- a crash (a BaseException) once in every block, then a resume in a fresh `Session`, with a wall step in the gap;
- one git failure at the end.

## 3. Soak (no board)

`ZT_R3_SOAK=1 pytest tests/unit/test_r3_session_soak.py`: the registered Session A plan at scale 1.0 (10.95 h,
11 blocks, ~83,000 readouts) in virtual time over the live-register fake, with every fault of §2 at once. Pass:
an `end` record, 11 checkpoints, no `stop`, every crash resumed, the manifest chain verifies, and `valid_readouts`
holds one final attempt per block. Without `ZT_R3_SOAK` the same test runs at scale 0.02 inside the suite.

Mutation runs of the soak: the 3ce63f3 torn read (lo then hi) must STOP; `time.time` as the session clock with
the NTP steps must STOP; `_call` without backoff and reopen must STOP.

## 4. Replay over recorded raws (no board, read-only)

- Leg 1 raw (manifest-checked) through `ReplayIO` at scale 1.0: unchanged runner, end record.
- The stopped Session A raw (sha256 b1ea406b...a3c3): copied to the scratchpad, never written in place; every
  readout's (cyc0, t_s) through the fixed `same_boot` with the recorded `cyc_off_s`: no false STOP. The torn
  value 128848862367 minus 2^32 lands 0.19 s after the previous readout. Re-hash the original at the end.

## 5. Hardware-in-the-loop (each needs the owner's explicit approval; none was run in this session)

| Step | Touches the board | Programs it | Power-off consequence | Purpose |
|---|---|---|---|---|
| H1 | yes: host link and JTAG sysmon, `HwIO.attach` + 30 min of readouts + `recover` + one Sysmon restart + `close`, on the board as left (no session registered) | no (attach only); if the board is unconfigured the link SYNC fails and the step ends | none (no registration open) | run `attach`, `recover`, the Sysmon restart and `close` on silicon for the first time |
| H2 | the enclosure and fan around the board, sysmon only | no | none | measure die T with the closed box (34 min) and with the fan, against the 30-50 degC limits, before registering |

## 6. Verification before the session is called done

1. Full suite alone (system python, `PYTHONPATH=F:/ztiot-c02/venv/Lib/site-packages`), before each code commit.
2. Each new guard's mutation test fails with the guard off.
3. The soak at scale 1.0 with all faults: end, no stop.
4. QPC vs wall drift slope over hours (scratchpad `qpc_drift.jsonl`), inside the T4 budget.
5. The stopped raw re-hashed: b1ea406b...a3c3, unchanged.

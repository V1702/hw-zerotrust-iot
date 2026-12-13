# R3 session failure modes (L-04 / C-36)

Scope: everything that runs during an R3 board session (`python -m vlsi.r3.host.r3_session run|resume`), read in
full at `3ce63f3`: `r3_session.py`, `r3_hw.py`, `hw_stages.py` (Run, enrolment, boot), `drift_legs.py` (same_boot,
host_facts, host_problems, compact), `regime_char.Sysmon`, `cm_check_c.Recorder`, `cm_check_d.burst`,
`drift_char.env_read`, `freeze_runs.frozen_window`, `hl_driver` / `hl_proto`, `validate_stamps._git`, and the
`r3_core.sv` read decode for every register the session reads (STATUS 0x08, CYC 0x0C/0x10, OPS 0x24, FUC 0x20,
ALARM_CNT 0xE0, MARGIN_CNT 0xE4, FZ_STATUS 0x98, FZ_COUNT 0x9C, FZ ring 0x1000, DIAG 0xEC, ID 0x00). Only the parts
of `cm_check_d.py` the session calls (lines 1-360) were read; the rest is check D's own run.

Evidence used, read-only: the stopped Session A raw (`wt-A35/vlsi/reports/r3_sessionA_6698a72d47d453be_20261209T091624Z.jsonl`,
10242 readouts, 1.38 h): readout period median 0.476 s, max 1.115 s; 0 sysmon gaps; sysmon read 0.015 s median,
0.346 s max; all readouts QUARANTINED / CM on / uncalibrated / closed; 0 bad ops, 0 margin_q, 0 both;
same_boot residual (window cyc0 vs t_s) -0.82..-0.18 s; crystal vs host wall clock -7.5 ppm. QPC
(`time.monotonic`) vs the NTP wall clock on this host: see section 3.

"Real" = a STOP the registration intends: the board lost power or configuration, or the device itself alarmed.
"False" = the host, the link, the tooling, or the operator caused the STOP while the board itself was fine. Any
STOP is final for the registration, so every false path is a lost registration.

Likelihood over one 10.95 h Session A: H = expected to happen, M = plausible (seen elsewhere in this project or
on this host), L = needs an unusual event, VL = needs a fault we have no sign of.

Status after this session (C-36 follow-up commits): **FIXED** = code change with a test; **PRE-FLIGHT** = a
checklist or operator item; **OWNER** = needs an owner decision (registered rule or a policy); **REAL** = a
STOP that should happen, so it is kept as is.

## 1. STOP rules (r3_session.RULES, identity, HEAD, resume)

| ID | Trigger | Code path | Behaviour at 3ce63f3 | Real / false | Lik. | Detection | Fix / mitigation | Test today |
|---|---|---|---|---|---|---|---|---|
| S1 | Torn 48-bit cycle read (low-word carry between CYC_LO and CYC_HI) | `R3Board.cycles` -> `_r_reprogram` | fixed in 3ce63f3 (hi-lo-hi) | false | H before the fix (one carry every 171.8 s) | STOP text | FIXED 3ce63f3; rd_hilo now bounded (S1b) | yes: test_r3_hw_split_reads |
| S1b | `rd_hilo` sees HI change on every try (link returning garbage) | `R3Board.rd_hilo` `while True` | hangs forever: no STOP, no data, no exit | false (hang) | VL | none: the process looks alive | FIXED: bounded to 8 tries, then raises into `_call` | new |
| S2 | Wall-clock (NTP) step > ~9 s during the run | `steady_clock` -> `_r_reprogram` | fixed in 3ce63f3 | false | M (root dispersion 8.3 s) | STOP text | FIXED 3ce63f3 | yes: test_r3_session_clock |
| S3 | Wall-clock step between a crash and its resume | `_resume` uses `steady_clock`, re-anchored to the wall clock in the new process | resume STOP "not the same boot" | false | L (needs crash + step) | STOP text | FIXED: `programmed` stores `mono_t0`; resume uses the monotonic clock when the host has not rebooted | new |
| S4 | Real reprogram, power loss, CPU-RESET | counter far behind host time | STOP | real | L | STOP text | REAL; BTNU only, never CPU-RESET (pre-flight) | yes |
| S5 | QPC rate error vs the board crystal accumulates > 10 s in 10.95 h | `same_boot` tolerance `RESUME_TOL_S` 10 s | STOP | false | VL: QPC vs NTP wall measured below 0.01 ppm (section 3); crystal vs wall -7.5 ppm, 0.3 s in 10.95 h | STOP text | budget in section 3; no change | new (soak) |
| S6 | On-die ALARM | `_r_alarm` | STOP | real | L | STOP text | REAL | yes |
| S7 | margin_q rise | `_r_margin` | STOP | real | L | STOP text | REAL | yes |
| S8 | Freeze ring froze (margin_q / ALARM) | `D.burst` raises `RingFrozen`; `_call` retries it 3 times and STOPs as "power or link loss" | STOP, wrong reason | real, mislabelled | L | STOP text | FIXED: `RingFrozen` becomes an immediate STOP naming the ring, no retries | new |
| S9 | State not QUARANTINED / CM off / calibrated / output open | `_r_state` | STOP | real | VL | STOP text | REAL | yes |
| S10 | Die T outside 30-50 degC | `_r_hot` | STOP | real by rule; foreseeable | L-M: hold-off 38.4-41.8 degC; WARM = closed box for ~34 min; COOL = fan | STOP text | OWNER: a bench check of the box and fan before the run (hardware step H2 in the test plan) | yes |
| S11 | 3 consecutive sysmon read failures | `_r_sysmon`; `Sysmon` is a Vivado Tcl process over JTAG; when it dies every later read fails | STOP | false if Vivado / hw_server died, real if JTAG power is gone | L (0 / 10242 in Session A; one Vivado process for 11 h is unproven) | STOP text | FIXED: a failed read restarts the Sysmon process (never programs); the restart is written into the readout's `env` | new |
| S12 | Link: 3 consecutive failed board calls | `Session._call` | 3 tries back to back (ms apart) with the same dead handle | false for a USB or scheduler hiccup; real for power loss | M | STOP text | FIXED: 1 s then 2 s between tries through `io.wait`; the host link reopened between tries (`HwIO.recover`, never programs); every retry written to the raw as `kind: retry` | partial (link-loss test) + new |
| S13 | Identity: serial mismatch from an enumeration miss | `HwIO.serial` returns "" when `find_port` is None | immediate STOP, no retry | false | L | STOP text | FIXED: an enumeration miss raises, so `_call` retries it | new |
| S14 | Identity: bitstream file unreadable or changed on the host | `HwIO.bitstream_sha` hashes the host build file each block | read error: retried; a changed file: STOP | false (host file, not the board) | L | STOP text | PRE-FLIGHT: nothing builds, checks out or LFS-smudges `vlsi/r3/build` during the run; OWNER: whether the check should hash once at start | yes |
| S15 | HEAD check fails at the end (git error under low memory) | `Session._head_check`, one try | STOP after 10.95 h | false | L (git failed under low memory on 2026-11-02) | STOP text | FIXED: 3 tries, 5 s apart (as `drift_legs.end_head_check`) | new |
| S15b | git fails at the start of a resume (found by the soak) | `_resume` called `io.head()` once, outside `_call` | traceback, resume aborted (not a STOP, but the run stays down) | false | L | traceback | FIXED: the resume uses the same retried `_head_check` | new (soak) |
| S16 | HEAD really moved (a checkout / commit in the run's worktree) | `_head_check` | STOP | real by rule | L | STOP text | PRE-FLIGHT: no git operations in the run worktree | yes |
| S17 | Raw differs from its manifest on resume | `_resume` | STOP | real (tamper) or false (someone edited / an editor saved it) | VL | STOP text | PRE-FLIGHT: never open the raw in an editor | yes |
| S18 | Second resume of a block | `resume_point` | STOP | real by rule | VL | STOP text | REAL | yes |
| S19 | Programming fails (Vivado, JTAG, 11 programmings before t0) | `programme` | was a STOP before any data; now an `abort`, rc 4 | false (no data yet) | L-M | ABORTED text | FIXED (RC-R3-18): owner ruled it not final; fresh run after the pre-flight | yes |
| S20 | Session B: Session A not clean / other day / plan | `session_a_problems` | REFUSED (nothing written) | real | - | REFUSED | REAL | yes |

## 2. Bus, USB, link

| ID | Trigger | Code path | Behaviour at 3ce63f3 | Real / false | Lik. | Detection | Fix / mitigation | Test today |
|---|---|---|---|---|---|---|---|---|
| B1 | Response lost or corrupt, scheduler stall < ~0.3 s | `HostLink._run` same-SEQ resend, 5 stalls | recovered inside the driver | - | H | `hl.stats` (not recorded) | none needed | hl tests |
| B2 | Stall > ~0.3 s (Defender, CPU load) | `_run` gives up -> `HLError` -> `_call` | 3 back-to-back tries | false | M | STOP text | FIXED by S12 backoff | new |
| B3 | COM handle dead (USB re-enumeration, FTDI reset) | pyserial `SerialException` on the same handle | every try fails | false if the board kept power | L | STOP text | FIXED by S12 reopen | new |
| B4 | COM port number changes after re-enumeration | `find_port` by VID/PID/channel B, not by number | reopen finds the new port | - | L | - | covered by S12 reopen | new |
| B5 | `HLBusError` (SLVERR) on a diag read: DIAG closed | ring reads need `diag_open`; ALARM entry closes DIAG | ALARM: `burst` re-opens DIAG; after a resume `k_ctl` is None, so re-open raises | real (ALARM), label only | L | STOP text | REAL; recorded reason may name the link (accepted) | partial |
| B6 | Workload never stops (lost write) | `D.burst` OPS settle loop `while o2 != o` | hangs | false (hang) | VL (exactly-once writes) | none | FIXED: bounded, then raises into `_call` | new |
| B7 | Partial burst frame / ring not contiguous | `frozen_window`, assert in `burst` | AssertionError -> `_call` retry | false | VL | retry record | covered by S12 | new (soak) |
| B8 | Two-word or read-modify reads | CYC (fixed), SEQ (hi-lo-hi), timestamps (hi-lo-hi); the session reads no other multi-word value; the ring records latch cyc per record in RTL | - | - | - | - | audited: none left | yes |

## 3. Clocks and time

| ID | Trigger | Behaviour | Real / false | Lik. | Fix / mitigation | Test today |
|---|---|---|---|---|---|---|
| T1 | NTP step mid-run | steady clock | false | M | FIXED 3ce63f3 (S2) | yes |
| T2 | NTP step between crash and resume | see S3 | false | L | FIXED (S3) | new |
| T3 | DST | India has none; the steady clock never steps anyway | - | - | none | - |
| T4 | QPC drift vs board crystal | budget: crystal vs wall -7.5 ppm -> 0.30 s in 39,420 s; QPC vs NTP wall measured on this host (scratchpad `qpc_drift.jsonl`, slope reported in the session report); readout latency <= 1.1 s; cyc_off at programming 0.64 s, removed. Total well under 10 s | false | VL | none | new (soak) |
| T5 | `time.sleep` overshoot | blocks end on the clock, not on sleeps; the last readout may run past the block end by one readout (0.5 s) | - | H | none needed | yes |
| T6 | 10.95 h duration, block arithmetic | 11 blocks; each starts after the previous checkpoint, so overheads add up (Session A at 3630.6 s for a 3600 s block) | - | H | none needed: the plan is per block | new (soak) |
| T7 | Host sleep / hibernate | the session process sets nothing; the host power plan decides; USB may lose power | false or real | H: this host entered S3 at 18:38-18:40 IST on 2026-12-09 (section 8) | FIXED: the `run`/`resume` process calls `SetThreadExecutionState(ES_CONTINUOUS \| ES_SYSTEM_REQUIRED)`; PRE-FLIGHT: lid stays open, AC in | new |
| T8 | Session B pair half overrun | `_fits_half` / `_overran` (finding 11) | - | - | as tested | yes |
| T9 | Session B: one slow recovery (retry backoff, Vivado restart) longer than a 60 s half enters the half-fit estimate | `est = max(est, ...)` in `Session.run` | no later readout fits any half: Session B ends with no data and no STOP | false (unusable data) | M once RC-R3-17's recoveries exist | none | FIXED: only readouts with no retry and no restart set `est` (`_clean_readout`) | new |

## 4. Host

| ID | Trigger | Behaviour at 3ce63f3 | Real / false | Lik. | Fix / mitigation | Test today |
|---|---|---|---|---|---|---|
| H1 | On battery (52 -> 24 % in 30 min on 2026-12-09) | no check | false | H if not plugged in | FIXED: `run`/`resume` refuse unless on AC (session pre-flight); PRE-FLIGHT: AC adapter firmly in | new |
| H2 | Windows Update reboot (default active hours end 17:00; a 09:00 start ends ~20:00) | no check | false | M: **a reboot was pending on this host on 2026-12-09** (real probe) | FIXED: `run` refuses while a reboot is pending (never `resume`); PRE-FLIGHT: reboot first, then pause updates for 7 days, active hours 08:00-23:00 | new |
| H3 | Disk full on the raw's drive (raw ~90 MB in 10.95 h) | `Recorder.append` raises -> crash, resumable | false | VL | FIXED: refuse under 2 GB free | new |
| H4 | Defender / another reader holds the raw at append | `open(...,'a')` PermissionError -> crash | false | L | FIXED: `Recorder.append` retries PermissionError 5 x 0.2 s; PRE-FLIGHT (OWNER): Defender exclusion for `vlsi/reports` | new |
| H5 | CPU load from other tools (EDA, pytest, docker) | `host_problems` refuses at start; nothing during the run | false | M | PRE-FLIGHT: start nothing heavy during the run; backoff (S12) absorbs short stalls | yes (start) |
| H6 | Pagefile / free RAM | 4 GB check at start | false | L | PRE-FLIGHT | yes |
| H7 | Single-instance lock | msvcrt lock on an open handle; released on death | - | - | none | yes |
| H8 | Watcher reads the whole raw every 15 s (`session_watch2.ps1`) | at 90 MB: ~100 MB+ string split every 15 s, CPU and memory load on the host that times the link | false (indirect) | M late in the run | FIXED (helper, outside the repo): `session_watch3.ps1` reads only new bytes from a saved offset; share mode ReadWrite,Delete as before | manual |
| H9 | `tail -F` / editors on the log or raw | a writer-denying open blocks appends | false | L | PRE-FLIGHT: only the watcher, never an editor | - |
| H10 | Detached stdout | `start` redirects to a log opened in append mode | - | - | none | - |
| H11 | A Python exception that is not a Stop | propagates out of `run`; `finally` closes the board (workload off); no stop record, so the run is resumable once per block | false | VL | PRE-FLIGHT: the watcher reports `PROCESS EXITED`; the owner resumes | yes (killed resume) |

## 5. Operator

| ID | Trigger | Effect | Fix / mitigation |
|---|---|---|---|
| O1 | Box or fan missing (owner has neither yet) | the temp-step plateaus are not run as registered: unusable data, not a STOP | PRE-FLIGHT: box and fan present and tried before registration |
| O2 | Fan powered from the laptop USB | fan inrush / noise on the same host controller as the FTDI; changes the host load | PRE-FLIGHT: fan on its own supply |
| O3 | Late or wrong action at an `OPERATOR:` prompt | the run does not wait: plateaus start late or with the wrong condition; the plateau-keep rule (§3) drops transitions, so a late action shortens a plateau | PRE-FLIGHT: owner at the bench at each of the 8 step times (from `plan A`); watcher pushes OPERATOR lines |
| O4 | Touching cable or buttons; CPU-RESET | link loss (S12) or a real reprogram STOP (S4) | PRE-FLIGHT: BTNU only, never CPU-RESET; cable strain-relieved |
| O5 | Nobody present at a prompt | as O3 | PRE-FLIGHT |

## 6. Data integrity

| ID | Trigger | Behaviour | Fix / mitigation | Test today |
|---|---|---|---|---|
| D1 | Torn JSONL line (killed mid-write) | resume ends the line, `read_records` keeps a placeholder | none | yes |
| D2 | fsync | every record flushed and fsynced | none | - |
| D3 | Crash between a checkpoint and its manifest line | resume accepts (append-only prefix still matches) | none | new (soak crash points) |
| D4 | Resume after a torn write inside manifested bytes | STOP | REAL | yes |
| D5 | New record kinds (`retry`, sysmon restart in `env`) | `final_attempt` / `valid_readouts` keep non-readout kinds; `session_a_problems` only reads start / end / stop; no other code parses session raws | none | new |
| D6 | Raw growth ~11 MB / 1.4 h -> ~90 MB | manifest hashes the whole prefix per block (< 1 s) | none | new (soak) |

## 7. HwIO methods never run on the board before Session A

`readout`, `counters`, `cycles`, `status` ran 10242 times in Session A (cycles was the torn one). `attach`
(resume), `recover` (new), the Sysmon restart (new) and `close` have never run on the board. They are exercised
against the live-register fake (test plan §2); the board step that would run them (H1 in the test plan) needs
owner approval.

## 8. Verification results (2026-12-09, no board)

- Unit tests: `tests/unit/test_r3_session_robust.py` (32): each fix passes and fails with the fix switched off; a
  real power loss, a wrong board and 3 real sysmon failures still STOP.
- Soak, full length (`ZT_R3_SOAK=1`): the registered Session A plan (11 blocks, 9.70 h of blocks) in virtual time on
  the live-register fake with every fault at once: end at t = 35,320 s, 11 checkpoints, 11 crashes each resumed on
  the monotonic clock, 13 retries, 15 sysmon restarts, at least 100 counter carries landing between the two word reads (asserted), no STOP. The same soak STOPs
  with the 4be10cf torn read, with the wall clock as the session clock, and without the backoff and reopen.
- Old vs new, no board: identical raw records and STOP reasons on 3ce63f3 and on this code for a fault-free run and
  each of the 11 registered STOP faults (ReplayIO over leg 1) and for a fault-free run on the live-register fake;
  the only additions are `programmed.mono_t0` and `retry` records before a link-loss STOP.
- Stopped Session A raw, read-only: sha256 still b1ea406b...a3c3; all 10,242 readouts pass the fixed same_boot; the
  torn value minus 2^32 is 0.194 s after the last readout.
- QPC vs the wall clock on this host, logged every 30 s for 1.46 h: 5.9 ppm before 18:38 IST (the wall clock
  slewing: w32tm reported "not synchronized", root dispersion 7.9 s) and 0.002 ppm after; one wall jump of -3.77 s
  relative to QPC when the host woke at 18:40:45. T4's budget: crystal -7.5 ppm (0.3 s in 9.8 h) + QPC rate
  (<= 6 ppm, 0.2 s) + readout latency (< 1.2 s), against 10 s.
- **Host S3 sleep happened during this session** (T7, measured): Power-Troubleshooter "returned from a low power
  state" at 18:40:45 IST, with Kernel-General +114.9 s "synchronized with the hardware clock". Idle sleep and idle
  hibernate are "never" on AC and DC on this host, so it was not an idle timeout (lid close, manual sleep, power
  button or a battery action). `keep_awake` blocks idle sleep only. PRE-FLIGHT: lid action "Do nothing" on AC, lid
  open, no manual sleep; the board is USB-powered, so S3 is a real power loss and a final STOP.

## 9. Owner rulings (2026-12-09)

- A programming failure or interrupt before t0 is not a final STOP (RC-R3-18): `abort` record, void raw, rc 4, fresh
  run after the full pre-flight (>= 60 min power-off).

# R3 board-session pre-flight (doc only; for Sessions A and B of `docs/r3_board_session_plan_v2.md`)

**Status: DRAFT checklist.** It authorises no board time and registers nothing. Each item must be ticked, with the
output pasted, before segment 0 (power-off) starts. Any unticked item means no session.

## 1. Board identity

- [ ] **Serial.** The FTDI serial read on the host is `210292B578F2A` and matches `boards.yaml`. Any other serial,
  or two boards attached: STOP.
- [ ] **Part.** xc7a50t-1csg324, read from the JTAG IDCODE.

## 2. Bitstream

- [ ] **Hash.** `sha256 vlsi/r3/build/r3_prod.bit` =
  `6698a72d47d453beb88803f3a0cd15f495862d8a1f3429dba287170d982e8ad8`. This must match
  `vlsi/r3/build/r3_prod.bit.provenance.json` (built from 4f26323).
- [ ] **One programming.** The harness programs from this path once and logs the hash it read. Any other file, or a
  second programming: STOP.

## 3. Registered pre-registrations quoted in every segment header

Every segment header record carries:

- the registered pre-reg file paths and the git blob SHA-1 of each (`git rev-parse HEAD:<path>`);
- HEAD;
- the batch nonce.

The harness refuses to start if any of the following holds:

- a path still ends in `_DRAFT.md`;
- a blob SHA differs from the one registered;
- HEAD has moved since registration.

The quoted pre-regs are:

1. Session A: temperature steps + recal cycles (`docs/prereg_r3_temp_step_v2.md`);
2. Session B: waster positive control + verdict check (`docs/prereg_r3_effect_ladder_v2.md`);
3. the session plan itself (`docs/r3_board_session_plan_v2.md`);
4. `config/r3_amendments.json` as of registration (it holds REG-VOID-c8e4ec5, RC-R3-12 and SESSION-K1). The pre-flight is repeated for each session; Session B also needs `RAW_A` (`r3_session start B RAW_A`), and runs on a different calendar day from Session A.

## 4. Detached harness

- [ ] The harness runs as a detached process that survives the terminal and the agent session (as for leg 1). Its
  PID and its start time are logged.
- [ ] The host never sleeps or hibernates: power plan set to "never" and logged. Windows Update active hours
  cover the window.
- [ ] The RC-R3-8 host pre-flight passes: free RAM, no heavy tools, 0 Docker containers.
- [ ] No Vivado GUI is open. The only JTAG client is the harness's `hw_sysmon` session.
- [ ] `ZT_BATCH_NONCE` is set in the shell that runs `start` (fresh `secrets.token_hex(8)`, recorded before the start).
  Session B and every resume reuse the same nonce. Unset, the start is refused (2026-12-09, first start).
- [ ] The acquisition checkout holds `vlsi/r3/build/r3_prod.bit` and `r3_enrol.bit` (gitignored build outputs; copy
  them from the build checkout with their `.provenance.json`, sha256 checked against both). The harness reads them
  from its own checkout; enrolment boots `r3_enrol.bit` before the one prod programming.
- [ ] With the board attached, `HwIO.__new__(HwIO).serial()` prints `210292B578F2A` (RC-R3-15; enumerates ports only).
- [ ] **Host (C-36, measured 2026-12-09).** AC adapter in, battery not discharging. (L-07 only: AC in, or battery >= 50 % at start, with lid action "Do nothing" on battery too; `docs/prereg_r3_l07_amendment_battery.md`.) Lid open, and the lid-close action
  "Do nothing" on AC (`powercfg /q SCHEME_CURRENT SUB_BUTTONS LIDACTION`): the host entered S3 on 2026-12-09 with idle
  sleep set to never, and S3 can cut the board's USB power (a real STOP). No manual sleep for the whole window.
- [ ] **Windows Update.** No reboot pending (reboot first if one is: `run` refuses while one is, RC-R3-17), then pause
  updates for 7 days and set active hours 08:00-23:00.
- [ ] **Run checkout.** The session runs from a checkout at exactly the registration commit, with nothing else running
  in it: no git operation, build or test run there until the end record. Free disk >= 2 GB (`run` refuses below).
- [ ] **Box and fan (Session A §3).** The cardboard box and the fan are at the bench before segment 0; the fan is not
  powered from the laptop's USB.
- [ ] **`preflight` GO (RC-R3-19).** In the run checkout, `python -m vlsi.r3.host.r3_session preflight` prints
  `PREFLIGHT GO` (checkout = registration commit and clean, nonce, host, bitstreams, board serial, session tests).
  Paste its output. `start` and `run` refuse off the registration commit in any case.
- [ ] **Watcher.** `L04_handoff/session_watch3.ps1` relays the log and the raw's non-readout records; the owner is at
  the bench for the 8 step prompts.

## 5. Resume-from-checkpoint test (SW-MEASURED replay; never evidence for any gate)

The harness is `vlsi/r3/host/r3_session.py` (`start A|B [RAW_A]` = detached, `resume RAW`). Its replay tests
(`tests/unit/test_r3_session.py`) run every STOP path, a crash resume and a killed-process resume on RECORDED leg 1
data. Before the session, re-run that file on the registered commit and paste the result.

Before the session, the new harness must pass this replay. It reads the RECORDED leg 1 raw
(`vlsi/reports/r3_drift_leg1_6698a72d47d453be_20261102T150113Z.jsonl`, sha256 `1aa050fc…e75e66d`, which must be
checked against the manifest first). A mock board stands in for the hardware.

1. Copy the raw to a scratch path. Never append to the manifest-listed file: `resume()` already refuses that.
2. Cut the copy after a checkpoint and in the middle of the next block. Run resume.
   - The partial block's readouts are kept and marked `abandoned_partial`.
   - The block restarts from its beginning.
   - The pair or step seed sequence continues; it is not redrawn.
3. Cut the copy and also change one byte before the checkpoint. Resume must refuse, because the raw sha256 no
   longer matches the checkpoint.
4. Cut the copy and set the mock board's cycle counter behind the checkpoint, as after a reprogramming. Resume
   must STOP and must not reprogram.
5. Resume the same block twice. The second resume must STOP (one retry per block).
6. Run the analysis on the resumed copy and on the uncut copy, with the abandoned readouts excluded. The two must
   give identical numbers for the readouts kept by both.

Label the output SW-MEASURED (replay of recorded data). It is written under the scratch directory and never under
`results/`. It is never cited as evidence for any gate.

## 6. Deployed system frozen during the window (SESSION-D4)

- [ ] **HARD STOP ITEM: PKI run first.** The session starts only after the `\ZTIOT-PKI-Renewal` scheduled task's
  **10:00 run on the session day** (09:00 before 2026-12-09) has completed and `logs/pki_lifecycle.log` shows a clean run: exit 0, no errors, and the
  renewals it was due to make. Paste the log tail and the `schtasks /query /tn \ZTIOT-PKI-Renewal /v` output. If the
  run has not happened, failed, or renewed nothing it should have, there is no session. **Do not disable the task.**
- [ ] **Owner check (manual).** Confirm that no PKI or deployed-system change is scheduled during the window. No
  `fix-p49-renewal` worktree was found in this repo (`git worktree list`, `git branch -a`, 2026-11-03). The owner
  confirms that none exists elsewhere that could run against the deployed system.
- No deploy, no flag flip, no model swap, no `setx` during the window. The deployed `.h5` / `.tflite` md5s are
  recorded before and after and must match.

## 7. STOP rules (recorded, no retry within the session)

| event | action |
|---|---|
| board power loss (USB drop, supply) | STOP. The programming anchor and settling clock are gone. Never reprogram to recover |
| any reprogramming, or a different boot seen on re-attach | STOP |
| guard trip: calibrated state, output open, on-die ALARM or margin_q, die T outside 30-50 °C, 3 consecutive sysmon read failures | STOP |
| raw sha256 differs from the checkpoint, HEAD moved, or a pre-reg blob SHA differs | STOP |
| second resume of the same block | STOP |
| CPU-RESET pressed | STOP (BTNU only is the stimulus rule) |
| corrupted ILA / readback | not a STOP. Recover as before; never reprogram |
| programming fails or is interrupted before t0 | not a STOP (RC-R3-18, owner 2026-12-09): `abort` record, raw void, rc 4. Power the board off >= 60 min and repeat the pre-flight, then a fresh `start` |
| host-link error, sysmon read failure, git failure at the HEAD check | not a STOP by itself: retried with backoff, link reopen or sysmon restart (RC-R3-17). STOP only when the retries fail |

After any STOP, the blocks completed so far are reported. Every unfinished pre-reg is INCONCLUSIVE, and a new
attempt needs a new registration.

## 8. Close

- End HEAD check, manifest append (sha256 of the raw), stamp.
- Run the validator in strict mode on the data commit.
- Model md5s re-checked.

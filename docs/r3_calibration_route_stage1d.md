# R3 calibration route, stage 1d (reviewer follow-up G1-G6; zero board hours)

**EXPLORATORY - not a gate, not pre-registered.** Offline analysis of committed MEASURED-HW raw data (leg 1, check D).
G4 and G6 are SW-SYNTHETIC simulations. Nothing here is a PASS or a FAIL of the system. A-R3-7 stays STOPPED, leg 1
stays INCONCLUSIVE (b317d73). No board, no Vivado, no re-synthesis.

- Code commit 78d8764 (suite 1790 passed, 16 skipped). Script `vlsi/r3/host/calib_route_stage1d.py`.
- Result `results/r3/78d8764_20261103T124112Z_calib_route_stage1d.json`, nonce `3e3c72d9b3c2ce56`, data commit
  f652718. Identical to the 53fae25 dry run apart from `git_sha` and `batch_nonce`.

## G1. Verbatim from `docs/r3_calibration_route_stage1c.md`

F2 Hamming-weight bullet (lines 41-42):

```
- The ladder draft measures L1 (waster on), host-switched mixtures, and plaintext Hamming weight. It needs about
  6.3 board hours. Not registered.
```

The Hamming-weight item it refers to (prereg draft at 53fae25, §2 (ii)): "(ii) Plaintext Hamming weight. This is a
data-dependent effect, not a supply attack, and its size is unknown." It is dropped from the G4 draft scope.

F4 first bullet:

```
- c0 is the mean of the first 10 min, a stand-in for the trusted programming-time calibration.
```

F6 table:

```
| block ops | block SD (pure √n) | thr_b | min detectable shift (pure √n) | window | added latency: window / 4 blocks |
|---|---|---|---|---|---|
| 11 | 1.79 (1.79) | 9.13 | 8.75 (8.75) | 2.08 ms | 0 / 0 |
| 22 | 1.278 (1.266) | 6.52 | 6.25 (6.19) | 4.16 ms | +2.1 / +0.5 ms |
| 44 | 0.921 (0.895) | 4.70 | 4.50 (4.38) | 8.31 ms | +6.2 / +1.6 ms |
| 88 | 0.675 (0.633) | 3.44 | 3.30 (3.09) | 16.6 ms | +14.6 / +3.6 ms |
```

F6 relabel: MODEL-PROJECTED is not an allowed tier. F6 is now **EXPLORATORY (model)**, numbers unchanged. Recorded
append-only as a "Record correction" section in the stage-1c doc and as `STAGE1C-F6-RELABEL` in
`config/r3_amendments.json`. The stamped b7a59eb JSON keeps its original string.

## G2. Code review of the RC-R3-10 validator diff

Reviewer: `rtl-formal-reviewer` agent on `vlsi/r3/host/validate_stamps.py` (b3e5254 diff). Findings:

1. **Blocking - rename detection.** `git diff --name-only` with default rename detection lists only the new path of a
   rename, so `git mv a.py docs/a.md` left only an allowed path. **Fixed:** `--no-renames`, both paths listed.
2. **Blocking - unvalidated `git_sha`.** Any string reached `git diff` (`--output=x` option injection, `HEAD~1`
   accepted, sibling-branch SHAs diffed). **Fixed:** must be 40 hex and an ancestor of HEAD (`merge-base
   --is-ancestor`, rc 0/1, anything else is a problem and FAILs).
3. Non-blocking: symlink mode changes are not distinguished; `results/` and `vlsi/reports/` are prefix-only, so a
   `.py` / `.tcl` there passes. Left as is, noted in `RC-R3-10-note-1`.
4. Non-blocking: net tree diff, so add-then-revert code is invisible; an empty diff fails closed.
5. Non-blocking: test gaps (rename, delete, bad SHA). Now covered.
6. Non-blocking: strict mode has no mutation control of its own (covered by test d with strict forced relaxed).
7. Style only.

Tests added (`tests/unit/test_r3_validate_stamps.py`, 35 pass):

- `docs/script.py` and `docs/data.json` after the stamp: **FAIL** (parametrized case b). `README.md`, `config.json`
  likewise FAIL.
- `git mv a.py docs/a.md`: **FAIL**; with `--no-renames` stripped (mutation) it PASSes, so the test can fail.
- `git rm a.py`: **FAIL**.
- `HEAD~1`, `--output=x`, `abc`: FAIL "not a 40-hex SHA"; sibling-branch SHA: FAIL "not an ancestor"; `0`×40: FAIL
  (git rc 128).

RC-R3-10 remains DRAFT pending owner approval.

## G3. XADC / temperature inventory

- **6698a72d has no XADC in RTL or constraints.** Die temperature and VCCINT come only from Vivado `hw_sysmon` over
  JTAG (`regime_char.Sysmon`, `get_property TEMPERATURE/VCCINT`), which reads the on-die SYSMON without RTL.
- Resolution as logged: 0.1 °C (the hardware LSB is ~0.123 °C: an assumption, not checked).
- Cadence: one read per readout, median 0.44 s, taken after the burst with the workload off.
- Leg 1 temperature came from this path (`drift_char.env_read`, `drift_legs.py:811/982`), 32,158 readouts.
- Check D recorded **no** temperature ("sysmon NOT RECORDED", `check_d_t_drift.py:261`).

## G4. Effect-ladder DRAFT made ready to register (not registered)

`docs/prereg_r3_effect_ladder_DRAFT.md` now: scope = waster on/off in CM-on only; 30 randomised pairs of 1 min,
seed 20261103; sysmon at every readout; d_min = -3.0 counts; PASS iff 95 % upper bound ≤ d_min/2 and half-width ≤ 0.5;
FAIL / INCONCLUSIVE / STOP fixed; no retry on the same bitstream. Still DRAFT.

Coded OC check (leg 1 raw, pseudo-pairs, 2000 sims; unit test fails if the bars are not met):

| true d (counts) | P(PASS) |
|---|---|
| -3.0 (d_min) | 1.0 |
| -1.5 | 0.024 |
| -1.0, 0 (null), +1.0 | 0 |

Bars: P(PASS | d_min) ≥ 0.95 and P(PASS | null) ≤ 0.05: runnable. Median half-width 0.129, CI coverage 0.946-0.956.
Mutation (unpaired analysis): half-width 0.261, coverage 0.44, so pairing is what makes it runnable.

## G5. One board session

`docs/r3_board_session_plan_DRAFT.md`: power-off 1.0 h, program + hold-off 2.0 h (recal at programming), temperature
steps 4.6 h, recal cycles 3.1 h, cooldown to the segment-3 mean (±0.3 °C, |dT/dt| < 0.05 °C/min for 10 min, cap 60
min, else no waster) ~0.5 h, waster pairs 1.0 h, close 0.25 h. **≈ 12.45 h (11.45 powered), ≤ 12.95 h.** 13 checkpointed
blocks of ≤ 1 h with resume rules; power loss or reprogramming = STOP. Separately: ≈ 13.45 h.

## G6. Recal escalation (SW-SYNTHETIC on leg 1 and check D)

Rule: a per-recal reject triggers one extended (2R) withheld-output recal; ALARM only on a cumulative-bound violation
or a second consecutive reject. Mutation: immediate ALARM on the first reject. Leg 1 is 4.0 h, so n is tiny; cp95 is
the one-sided 95 % upper bound on false ALARMs per 24 h.

| interval / recal | k | escalation | n | false ALARMs | escalations | FA / 24 h | cp95 / 24 h | availability lost % |
|---|---|---|---|---|---|---|---|---|
| 0.5 h / 5 min | 1 | on | 6 | 2 | 1 | 13.71 | 30.0 | 18.18 |
| | 1 | off (mutation) | 6 | 2 | 0 | 13.71 | 30.0 | 14.29 |
| | 2, 3 | on / off | 6 | 0 | 0 | 0 | 16.2 | 14.29 |
| 0.5 h / 10 min | 1 | on | 5 | 0 | 1 | 0 | 16.2 | 31.82 |
| | 1 | off | 5 | 1 | 0 | 7.2 | 23.7 | 25.0 |
| | 2, 3 | on / off | 5 | 0 | 0 | 0 | 16.2 | 25.0 |
| 1 h / 5 min | 1 | on | 3 | 1 | 1 | 7.38 | 19.2 | 12.2 |
| | 1 | off | 3 | 2 | 0 | 14.77 | 21.8 | 7.69 |
| | 2, 3 | on / off | 3 | 0 | 0 | 0 | 14.0 | 7.69 |
| 1 h / 10 min | 1 | on / off | 3 | 1 | - | 6.86 | - | 14.29 |
| | 2 | on | 2 | 0 | 1 | 0 | 16.0 | 25.0 |
| | 2 | off | 3 | 1 | 0 | 6.86 | - | 14.29 |
| | 3 | on / off | 3 | 0 | 0 | 0 | 13.0 | 14.29 |

Poison hiding (13-count hide, attacker at the accepted edge): **no configuration hides in the leg**; 0 attack ALARMs;
max displacement 1.99-3.71 counts (0.5 h / 5 min: 2.56 / 3.14 / 3.71 at k = 1 / 2 / 3).

Check D (23 reprogrammings, anchor carried across reprogramming, linear envelope only, 0.5 h / 5 min σ): false ALARMs
k = 1: 17 (cp95 0.88 per recal); k = 2: 7 (0.50); k = 3: 0 (0.12). Escalation is identical to the mutation there: a
re-read cannot rescue a reprogramming offset.

**Reading.** Escalation rescues some k = 1 benign rejects (0.5 h / 10 min: 1 → 0; 1 h / 5 min: 2 → 1) and costs
availability (18.2 vs 14.3 %, 31.8 vs 25 %). At k ≥ 2 the leg shows no benign ALARM, but n is too small to bound the
rate below 13-16 per 24 h. Across reprogramming the anchor must be re-taken (recal at programming); carrying it gives
false ALARMs at k = 1 and 2.

## Validator output, verbatim

```
== strict (HEAD 78d8764)
PASS results\r3\78d8764_20261103T124112Z_calib_route_stage1d.json 78d87644a9 3e3c72d9b3c2ce56 
VALIDATOR PASS
== planted stale (git_sha -> 53fae25)
FAIL ...\scratchpad\planted_stale_1d.json 53fae25572 3e3c72d9b3c2ce56 git_sha 53fae25572 != HEAD 78d87644a9
VALIDATOR FAIL
== planted stale, --data-commits-ok
FAIL ...\scratchpad\planted_stale_1d.json 53fae25572 3e3c72d9b3c2ce56 git_sha 53fae25572 is stale: 5 non-data paths changed since
VALIDATOR FAIL
== --data-commits-ok (HEAD f652718)
PASS results\r3\78d8764_20261103T124112Z_calib_route_stage1d.json 78d87644a9 3e3c72d9b3c2ce56 
VALIDATOR PASS
```

# R3 A-R3-7 v3 leg 1 record

Tracked copy of `vlsi/reports/r3_drift_raw/LEG1_DONE.md` (gitignored), copied 2026-11-03.
The source holds no key material; copied whole.

| Field | Value |
|---|---|
| Leg SHA (code) | e30c1e001c3abb90f5819a98eab0c5ff22466a92 |
| Stamped HEAD (data-only commits on the leg SHA) | ff148aad6323e65a5dd1c7d417f0addcf676073f |
| Batch nonce | 1f0ef58383e47d3c |
| Data commit (leg 1 raw + manifest + result) | b317d73 |
| Power-off before leg 1 | MEASURED-HW, 76.0 min absent, 2026-11-02T13:44:48Z to 15:00:49Z |
| Leg 1 start (programmed) | 2026-11-02T15:05:10Z (20:35:10 IST) |
| Leg 1 end (last contact, end_wall) | 2026-11-02T19:05:10Z (00:35:10 IST 2026-11-03) |
| Start die temp | 34.8 C |
| Readouts | 32158; guards 0 bad; output never open; head check at end ok |
| Verdict | **INCONCLUSIVE**, reason "in-leg noise re-check not runnable" |
| Slope statistic | 0.604 (bound 0.1), settles false |
| Delta (spread only) | PASS, spread 0.0034 (bound 0.03) |

Tier: MEASURED-HW, loaded dev host. CM on, QUARANTINED, never calibrated.

Leg 1 is not PASS. Per RC-R3-6 a leg needs the one before it PASSED, so leg 2 is refused: the run has stopped,
no retry. The leg 2 power-off procedure (power_off_reported) is not to be run.

## Outcome (added 2026-11-03)

A-R3-7 STOPPED: leg 1 INCONCLUSIVE (in-leg OC 0.60 < 0.95); leg 2 refused; amendment not adopted;
R3 calibration design open. Reviewer ruling: the STOP is final.

## Smoke before leg 1 (`results/r3/411a5c3_20261102T133817Z_drift_smoke.json`, data commit ff148aa)

| Field | Value |
|---|---|
| Verdict | PASS (the smoke is not a drift gate) |
| Readouts / ops | 673 (min 673) / 41053 |
| Cadence | median 0.411 s (config bound max_cadence_s 0.446; no per-run max is stored) |
| b0 seen | 4615..4631 (range 4591..4651) |
| Guards | not a field of the smoke result; commit message: CM off, output closed, never calibrated |
| Tier | MEASURED-HW, loaded dev host |

Host pre-flight before the smoke first refused: "Docker not idle: 1 containers running", the container
`zt-stage-b9d956f4-mosquitto-1` (eclipse-mosquitto:2.0) leaked by
`tests/integration/test_reissue_crl_stage_real.py` from a suite run at 2026-11-02 15:08:56 IST. It was gone
by the pre-flight re-run at 18:58 IST (0 containers). **Who removed it and with what command was not recorded.**

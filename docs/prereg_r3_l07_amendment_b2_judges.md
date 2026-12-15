# L-07 (#8) amendment: two judge changes before any B2 data

Docs-only record under `docs/prereg_r3_l07_reverify.md` ("a judge that looks wrong is fixed before data, through review"; plan rule 1).
Found while building the B2 harness (C-41, #111); no B2 data exists. Code: `vlsi/r3/host/reverify_l07.py` (two lines) and its tests.
The OC stamp goes stale with the code change and is restamped before the B2 pin; the restamp must print identical (no OC number
depends on either change: the XADC OC counter stays below 65536, and the OC's planted fail-closed fixture in `prereg_oc_reverify.py` is updated to the new good record, so its good record still passes and its three bad records still fail).

| # | Rule | Before | After | Why |
|---|---|---|---|---|
| 1 | `fail_closed.unlocked_calib_refused` | a REFUSED CALIB with `pn_lock` == 0 | a REFUSED CALIB (ack MAC ok) carrying the nonce an unlocked board reads (0), with `calibrated` 0 and `out_open` 0; `pn_lock` is recorded (0 or 1) and not required to be 0 | The nonce locks at the same KDF that makes the control channel usable (`rec_r3` ignores the doorbell before `keys_ready`), so on silicon an acked CALIB always sees `pn_lock` 1. The rule as written could not pass on a healthy board and would have been a STOP with no retry. The `pn_lock` 0 case (stuck, dead or glitching reference ring) is covered by the RTL-SIM `nonce_health_*` tests, not by silicon. |
| 2 | `xadc_vs_sysmon` counter advances | strictly increasing integer | an integer that changed modulo 2^16 since the previous pair | The register is a 16-bit counter of completed conversions (one per 26 ADCCLK at 6.25 MHz, wrap about 0.27 s). At Vivado round-trip cadence a raw read goes backwards on about every other pair, so a working sensor would FAIL. A counter that did not change is still stale. Limit: a counter that jumped backwards reads as a large step; the sensor-moves and bias rules still apply. |

Both changes keep the old fixtures failing: each term of rule 1 fails alone in `test_reverify_l07.py`, the guard-off mutations of both
rules still pass only with their guard off, and a wrapped counter passes while a repeated one fails. The harness writes the XADC counter as read.

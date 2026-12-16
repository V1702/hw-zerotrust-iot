# R3 XADC dead-boot soak of the batch 5 prod bitstream: registration

Drafted 2026-12-16, before the batch 5 builds and before any run of this soak. Tier: BOARD.

## Question

On bitstream 90aae4d3, register 0x00C0 read `0x00000000` for the whole boot in 5 of 20 programmings (exploratory, not
evidence). Does it still happen with the C-42 DRP watchdog?

## Procedure

- Board 210292B578F2A. Bitstream: batch 5 prod, sha256 checked against the batch 5 PASS record before the first programming.
- 40 programmings in one run. After each: read 0x00C0, wait 5 s, read it again. No Sysmon session is open.
- Both raw words of every programming are recorded.

## Rule

A boot is **alive** if the second word differs from the first in `t_cnt` (bits 31:16) and both codes (bits 11:0) convert
to 10..85 C by `code*503.975/4096 - 273.15`. Any other completed read pair is **dead**.

- PASS: 40 of 40 alive.
- FAIL: the first dead boot. The run stops there. No retry and no reprogramming to recover.
- A host or JTAG error before both reads complete is INCONCLUSIVE for the run and is reported; it is not counted as alive.
- Equal `t_cnt` by wrap-around (chance about 2^-16 per boot) is not excused.

## Operating characteristic

Boots are treated as independent. P(PASS) = (1-p)^40 for a per-boot dead rate p: about 1.0e-5 at p = 0.25 (the observed
rate), 1.5 % at p = 0.10, 13 % at p = 0.05. A PASS bounds p below 7.2 % (exact, one-sided 95 %). It does not show p = 0.

## Not covered

- A cause other than a lost DRDY, such as a missing EOC, is not fixed by the watchdog. A PASS does not identify the cause.
- enrol contains the same reader and is not soaked: no L-07 judge reads its temperature.
- Temperature accuracy. That is judged in L-07 against Sysmon.

## Approval

Owner approval, before the batch 5 builds and before any run of this soak: [on #118](https://github.com/V1702/hw-zerotrust-iot/issues/118#issuecomment-7762133717).

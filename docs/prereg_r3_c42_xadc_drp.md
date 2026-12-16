# Pre-registration: C-42 (#116), RTL-SIM gates for the XADC DRP watchdog

Written before the bench and the fix exist. Tier: RTL-SIM only. Nothing here is a claim about silicon.

DUT: `vlsi/r3/rtl/xadc_r3.sv` compiled **without** `R3_SIM`, against a behavioural `XADC` in `vlsi/r3/tb/` that can drop a DRDY.

| Gate (in `verify_r3` stage `sim`) | Passes when | Must fail for |
|---|---|---|
| `rtl_sim_xadc_drp` | with no drop, the counter advances and `temp` equals the modelled code; with the first DRDY after reset dropped, with one dropped mid-stream, and with several dropped in a row, reads resume within (drops x 2^16 + 2000) clocks; a DRDY delayed by less than the timeout completes with no second DEN | |
| `rtl_sim_mutation_xadc_no_watchdog_fails` | the same bench FAILS, on its "reader stalled" assertion, when the watchdog is removed | the pre-fix reader |

Operating characteristic: the bench is deterministic. It accepts the fixed reader and rejects the pre-fix reader with probability 1; both directions are run.

Not gated here: that a lost DRDY is what stalls the reader on silicon. That needs a rebuilt bitstream and a board soak, registered separately before its data.

REJECTED CAPTURES — not data, kept as evidence.

2026-08-02, FUTURE_WORK 4.8 L3. Eight arm/press cycles (run30..run37) on the
Nexys A7-50T. Six failed JTAG readback (the documented ~50% EMI corruption,
ENG_NOTES:207). run32 and run33 read back CLEAN but contain NO CAMPAIGN:
every dbg_strobe is 0 and dbg_sample holds 3 distinct values, i.e. the ILA
triggered on a bogus mark and recorded idle fabric.

Probable cause: the operator was asked to press CPU-RESET (C12, active-low
CPU_RESETN) before each BTNU. That resets the campaign FSM, so a reset landing
just after BTNU aborts the campaign mid-flight. The documented flow is BTNU
alone.

They live here, OUT of factor3_runs/, because v5rs_bridge.load_real_sequences()
globs run*.csv by default and would silently fold them into every published
real-silicon number -- the exact run20.csv trap.

# =====================================================================
# security_soc.xdc — timing constraints for the Security SoC top.
#
# Target: AMD/Xilinx Artix-7  xc7a100t-1csg324  (Nexys A7-100T class board).
# Single clock domain at 100 MHz (10 ns).  Pin LOCs are intentionally NOT
# fixed here: Phase V6 is synthesis + timing ESTIMATE only; board pin
# placement comes with implementation (Phase V7).  These constraints give
# synth a real clock + I/O budget so report_timing_summary is meaningful.
# =====================================================================

# ---- primary clock: 100 MHz ----
create_clock -name sys_clk -period 10.000 -waveform {0.000 5.000} [get_ports clk]

# Treat the asynchronous active-low reset as a false path (it is externally
# synchronised / held through reset; not a timed datapath).
set_false_path -from [get_ports rst_n]

# ---- I/O delays: budget ~20% of the period at each boundary ----
# Inputs (everything driven into the SoC except the clock port itself).
set_input_delay  -clock sys_clk 2.000 [filter [all_inputs] {NAME != clk}]

# Outputs (everything driven out of the SoC).
set_output_delay -clock sys_clk 2.000 [all_outputs]

# Modest clock uncertainty for the timing estimate.
set_clock_uncertainty 0.100 [get_clocks sys_clk]

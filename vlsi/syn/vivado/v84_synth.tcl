# =====================================================================
# v84_synth.tcl — Vivado synthesis for Phase V8.4 FPGA board wrapper.
#
# Target: xc7a100t-1csg324 (Nexys A7-100T)
# Top:    v84_fpga_top
#
# This is a BOARD-LEVEL design (not OOC): pin LOCs are set in the XDC
# so a real bitstream can be generated directly from implementation.
# The design is intentionally smaller than the full SoC — it only
# instantiates the two AES cores, power_proxy_sensor, and UART TX.
#
# Run from vlsi/ directory:
#   vivado -mode batch -source syn/vivado/v84_synth.tcl
# =====================================================================

# NOTE: the physically-connected board is a Nexys A7-50T (xc7a50t-1csg324),
# confirmed by JTAG IDCODE during programming.  Same csg324 package/pinout as
# the 100T the rest of the project targets for area/timing estimates, so the
# nexys_a7_v84.xdc pin LOCs are identical.  The V8.4 capture runs on this real
# 50T silicon; the design is ~4051 LUTs, well within the 50T's 32,600 LUTs.
set PART    "xc7a50t-1csg324"
set TOP     "v84_fpga_top"
set RTL     "rtl"
set RPT     "reports"
set OUTDCP  "syn/vivado/v84_post_synth.dcp"
set XDC     "constraints/nexys_a7_v84.xdc"

file mkdir $RPT
file mkdir "syn/vivado"

# ---- RTL sources (pkg first, then leaf modules, then top) -----------
set SRCS [list \
  "$RTL/security_pkg.sv" \
  "$RTL/crypto/aes_pkg.sv" \
  "$RTL/crypto/aes256_core.sv" \
  "$RTL/crypto/aes256_masked.sv" \
  "$RTL/sca_monitor/power_proxy_sensor.sv" \
  "$RTL/misc/uart_tx.sv" \
  "$RTL/top/v84_fpga_top.sv" \
]

puts "\[v84_synth\] reading [llength $SRCS] sources for $PART"
read_verilog -sv $SRCS
read_xdc $XDC

# Suppress expected combinational-loop warnings from RO rings (SIM_MODE=0)
set_msg_config -id {Synth 8-5435} -new_severity INFO
set_msg_config -id {Synth 8-5436} -new_severity INFO

# Board-level synthesis (with I/O buffers, not OOC).
# -flatten_hierarchy rebuilt keeps hierarchy visible in timing reports.
synth_design -top $TOP -part $PART \
    -include_dirs $RTL \
    -flatten_hierarchy rebuilt

report_utilization    -file "$RPT/v84_util_synth.rpt"
report_timing_summary -file "$RPT/v84_timing_synth.rpt" -max_paths 10

write_checkpoint -force $OUTDCP
puts "\[v84_synth\] done -> $OUTDCP"

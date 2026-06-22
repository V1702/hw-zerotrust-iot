# =====================================================================
# synth.tcl — AMD/Xilinx Vivado batch SYNTHESIS of the Security SoC top.
#
# Target part : xc7a100t-1csg324  (Artix-7, Nexys A7-100T class board)
#   - xc7a100t : 101,440 logic cells / 63,400 LUTs / 126,800 FFs / 4,860 Kb BRAM
#   - speed grade -1, csg324 package
#
# Run (from the vlsi/ directory):
#   vivado -mode batch -source syn/vivado/synth.tcl
#
# Produces:
#   reports/vivado_utilization.rpt
#   reports/vivado_timing_summary.rpt
#   syn/vivado/post_synth.dcp          (input to implementation, Phase V7)
#   reports/vivado_synth.json          {luts, ffs, wns_ns, part, ...}
# =====================================================================

set PART     "xc7a100t-1csg324"
set TOP      "security_soc_top"
set RTL      "rtl"
set RPT      "reports"
set OUTDCP   "syn/vivado/post_synth.dcp"
set XDC      "constraints/security_soc.xdc"

file mkdir $RPT
file mkdir "syn/vivado"

# ---- RTL sources (security_pkg first, package deps before users, top last) ----
set SRCS [list \
  "$RTL/security_pkg.sv" \
  "$RTL/crypto/aes_pkg.sv" \
  "$RTL/puf/ro_puf.sv" \
  "$RTL/trng/trng_ring_osc.sv" \
  "$RTL/crypto/aes256_masked.sv" \
  "$RTL/crypto/sha256_core.sv" \
  "$RTL/sca_monitor/power_proxy_sensor.sv" \
  "$RTL/sca_monitor/timing_counter.sv" \
  "$RTL/sca_monitor/feature_extractor_hw.sv" \
  "$RTL/sca_monitor/sca_monitor.sv" \
  "$RTL/control/secure_fsm.sv" \
  "$RTL/bus/axi4lite_slave.sv" \
  "$RTL/top/security_soc_top.sv" \
]

puts "\[synth.tcl\] reading [llength $SRCS] SystemVerilog sources for part $PART"
read_verilog -sv $SRCS
read_xdc $XDC

# ---- synthesis ----
# -include_dirs resolves the `include "security_pkg.sv" / "crypto/aes_pkg.sv"
# preprocessor directives used throughout the RTL.
synth_design -top $TOP -part $PART -include_dirs $RTL -flatten_hierarchy rebuilt

# ---- reports ----
report_utilization     -file $RPT/vivado_utilization.rpt
report_timing_summary  -file $RPT/vivado_timing_summary.rpt -max_paths 10
write_checkpoint -force $OUTDCP

# ---- parse LUTs / FFs / WNS for the verify JSON ----
set util [report_utilization -return_string]

proc grab {pattern str default} {
    if {[regexp $pattern $str -> v]} { return $v }
    return $default
}
# 7-series synth utilization rows: "Slice LUTs" and "Slice Registers".
set luts [grab {Slice LUTs\*?\s*\|\s*(\d+)}      $util 0]
set ffs  [grab {Slice Registers\s*\|\s*(\d+)}    $util 0]
# fall back to CLB naming if a newer report format is used
if {$luts == 0} { set luts [grab {CLB LUTs\*?\s*\|\s*(\d+)}      $util 0] }
if {$ffs  == 0} { set ffs  [grab {CLB Registers\s*\|\s*(\d+)}    $util 0] }

# worst negative slack (setup) after synthesis
set wns "null"
if {![catch {get_timing_paths -delay_type max -max_paths 1 -nworst 1} paths] && \
    [llength $paths] > 0} {
    set s [get_property SLACK [lindex $paths 0]]
    if {$s ne "" && $s ne "NA"} { set wns $s }
}

set bram [grab {Block RAM Tile\s*\|\s*([\d.]+)} $util 0]
set dsp  [grab {DSPs\s*\|\s*(\d+)}              $util 0]

set fp [open "$RPT/vivado_synth.json" w]
puts $fp "{"
puts $fp "  \"tool\": \"vivado\","
puts $fp "  \"part\": \"$PART\","
puts $fp "  \"top\": \"$TOP\","
puts $fp "  \"luts\": $luts,"
puts $fp "  \"ffs\": $ffs,"
puts $fp "  \"bram_tiles\": $bram,"
puts $fp "  \"dsps\": $dsp,"
puts $fp "  \"wns_ns\": $wns,"
puts $fp "  \"clk_period_ns\": 10.0"
puts $fp "}"
close $fp

puts "\[synth.tcl\] DONE  LUTs=$luts  FFs=$ffs  WNS=$wns ns  -> $RPT/vivado_synth.json"

# =====================================================================
# power.tcl — AMD/Xilinx Vivado batch POWER analysis of the routed SoC.
#
# Opens the post-route checkpoint and produces a vectorless (default toggle
# activity) on-chip power estimate. This is the baseline power evidence that
# Phase V8 (side-channel / power-analysis defense) builds on. No SAIF is
# applied, so figures are ESTIMATES — labelled as such.
#
# Run (from the vlsi/ directory):
#   vivado -mode batch -source syn/vivado/power.tcl
#
# Produces:  reports/vivado_power.rpt
#            reports/vivado_power.json   {total_on_chip_power_w, dynamic_w, static_w}
# =====================================================================

set RPT       "reports"
set INDCP     "syn/vivado/post_route.dcp"
set POWER_RPT "$RPT/vivado_power.rpt"
set POWER_JSON "$RPT/vivado_power.json"

file mkdir $RPT

if {![file exists $INDCP]} {
    puts "ERROR \[power.tcl\] missing $INDCP — run 'make impl-vivado' first."
    exit 1
}
puts "\[power.tcl\] open_checkpoint $INDCP"
open_checkpoint $INDCP

report_power -file $POWER_RPT
set ptxt [report_power -return_string]

proc grab {pattern str default} {
    if {[regexp $pattern $str -> v]} { return $v }
    return $default
}
set total   [grab {Total On-Chip Power \(W\)\s*\|\s*([\d.]+)} $ptxt 0]
set dynamic [grab {Dynamic \(W\)\s*\|\s*([\d.]+)}            $ptxt 0]
set static  [grab {Device Static \(W\)\s*\|\s*([\d.]+)}      $ptxt 0]

set fp [open $POWER_JSON w]
puts $fp "{"
puts $fp "  \"tool\": \"vivado\","
puts $fp "  \"stage\": \"power_routed_vectorless\","
puts $fp "  \"total_on_chip_power_w\": $total,"
puts $fp "  \"dynamic_w\": $dynamic,"
puts $fp "  \"static_w\": $static,"
puts $fp "  \"method\": \"vectorless default-activity estimate (no SAIF)\""
puts $fp "}"
close $fp

puts "\[power.tcl\] DONE  total=$total W (dyn=$dynamic, static=$static)  -> $POWER_JSON"

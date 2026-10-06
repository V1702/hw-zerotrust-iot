# =====================================================================
# v84_impl.tcl — Vivado implementation + bitstream for Phase V8.4.
#
# Flow:  open_checkpoint v84_post_synth.dcp
#        opt -> place -> phys_opt -> route -> phys_opt
#        report timing / utilisation
#        write_checkpoint v84_post_route.dcp
#        write_bitstream  v84_security_soc.bit
#        (Optional) open_hw_manager + program_hw_devices
#
# Run from vlsi/ directory:
#   vivado -mode batch -source syn/vivado/v84_impl.tcl
#
# After bitstream is generated, program via Vivado Hardware Manager or:
#   vivado -mode batch -source syn/vivado/v84_impl.tcl -tclargs program
# =====================================================================

set TOP       "v84_fpga_top"
set RPT       "reports"
set INDCP     "syn/vivado/v84_post_synth.dcp"
set OUTDCP    "syn/vivado/v84_post_route.dcp"
set BITFILE   "syn/vivado/v84_security_soc.bit"
set IMPL_JSON "$RPT/v84_impl.json"

# Tclargs: "program" causes script to also open hw_manager and flash
set do_program [expr {[llength $argv] > 0 && [lindex $argv 0] eq "program"}]

file mkdir $RPT
file mkdir "syn/vivado"

if {![file exists $INDCP]} {
    puts "ERROR \[v84_impl\] $INDCP missing — run v84_synth.tcl first."
    exit 1
}

puts "\[v84_impl\] open_checkpoint $INDCP"
open_checkpoint $INDCP

# ── Place & Route ─────────────────────────────────────────────────────
opt_design
place_design
phys_opt_design
route_design
phys_opt_design

# ── Reports ───────────────────────────────────────────────────────────
report_timing_summary -file "$RPT/v84_timing.rpt"  -max_paths 20
report_utilization    -file "$RPT/v84_util.rpt"

# WNS via the worst setup path's SLACK property (TNS is a design-level
# property, not a path property — read it off the design instead).
set wns [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]
set whs [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -hold]]
puts "\[v84_impl\] WNS = $wns ns  WHS = $whs ns  (target: both >= 0 at 25 MHz)"

write_checkpoint -force $OUTDCP
puts "\[v84_impl\] wrote $OUTDCP"

# ── Bitstream ─────────────────────────────────────────────────────────
write_bitstream -force -file $BITFILE
source [file join [file dirname [file normalize [info script]]] ../zt_provenance.tcl]
zt_write_provenance $BITFILE
puts "\[v84_impl\] bitstream -> $BITFILE"

# ── Save result JSON ──────────────────────────────────────────────────
set timing_ok [expr {$wns >= 0.0 && $whs >= 0.0}]
set fp [open $IMPL_JSON w]
puts $fp [format {{
  "top": "%s",
  "part": "xc7a50t-1csg324",
  "clk_mhz": 25,
  "wns_ns": %.3f,
  "whs_ns": %.3f,
  "timing_ok": %s,
  "bitfile": "%s",
  "note": "V8.4 board-level design; clk_25m (div-by-4 of 100MHz); SIM_MODE=0 RO power proxy"
}} $TOP $wns $whs [expr {$timing_ok ? "true" : "false"}] $BITFILE]
close $fp
puts "\[v84_impl\] wrote $IMPL_JSON"

# ── Optionally program the board ─────────────────────────────────────
if {$do_program} {
    puts "\[v84_impl\] programming Nexys A7..."
    open_hw_manager
    connect_hw_server -allow_non_jtag
    open_hw_target
    set dev [lindex [get_hw_devices xc7a*] 0]
    set_property PROGRAM.FILE $BITFILE $dev
    program_hw_devices $dev
    refresh_hw_device $dev
    puts "\[v84_impl\] board programmed — press BTNU (M18) to start campaign"
    close_hw_target
    close_hw_manager
} else {
    puts "\[v84_impl\] done.  To program: make program-v84"
    puts "               or rerun with tclargs 'program'"
}

# Measure the aggressor in v84's own routed checkpoint and in hl_emi_top's, with the SAME
# queries, so "identical to v84" is a measurement, not a reading of the RTL.
#   vivado -mode batch -source syn/compare_v84.tcl     (from vlsi/hostlink, after an emi build)
set fp [open build/v84_vs_hl_emi.json w]
puts $fp "\{"
set first 1
# v84 reference = HEAD's v84_fpga_top (9f9e142) synthesized with v84_synth.tcl's sources and
# flags, then opt_design: the netlist of the v84_ila.bit that ran every capture (git blob
# caa5a118). Written to build/, so no v84 file is touched. NOT v84_post_route.dcp (pre-
# redesign 1-LUT rings) and NOT v84_post_synth.dcp (stash c7977dd's abandoned 5-core WIP).
set R ../rtl
read_verilog -sv [list $R/security_pkg.sv $R/crypto/aes_pkg.sv $R/crypto/aes256_core.sv     $R/crypto/aes256_masked.sv $R/sca_monitor/power_proxy_sensor.sv $R/misc/uart_tx.sv     $R/top/v84_fpga_top.sv]
read_xdc ../constraints/nexys_a7_v84.xdc
synth_design -top v84_fpga_top -part xc7a50t-1csg324 -include_dirs $R -flatten_hierarchy rebuilt
opt_design
write_checkpoint -force build/v84_ref_opt.dcp
close_design
foreach {tag dcp} {v84 build/v84_ref_opt.dcp hl_emi build/hl_emi_top_routed.dcp} {
    open_checkpoint $dcp
    report_clocks -file build/${tag}_clocks.rpt
    set rl [llength [get_cells -hier -filter {NAME =~ *g_ring* && IS_PRIMITIVE && PRIMITIVE_GROUP == LUT}]]
    set rc [llength [get_cells -hier -filter {NAME =~ *g_ring* && IS_PRIMITIVE}]]
    set aes [llength [get_cells -hier -filter {NAME =~ *u_aes/* && IS_PRIMITIVE && PRIMITIVE_GROUP == LUT}]]
    set gate [llength [get_cells -hier -filter {NAME =~ *gate_cnt* && IS_PRIMITIVE}]]
    set ncore [llength [get_cells -hier -filter {REF_NAME =~ aes256_core*}]]
    set clks {}
    foreach c [get_clocks] { lappend clks "\"[get_property NAME $c]\": [get_property PERIOD $c]" }
    set aesclk [lsort -unique [get_property NAME [get_clocks -of_objects [get_cells -hier -filter {NAME =~ *u_aes/* && IS_SEQUENTIAL}]]]]
    set roclk  [lsort -unique [get_property NAME [get_clocks -of_objects [get_cells -hier -filter {NAME =~ *u_proxy/* && IS_SEQUENTIAL && NAME !~ *g_ring*}]]]]
    if {!$first} { puts $fp "," }
    set first 0
    puts $fp " \"$tag\": \{\"ro_luts\": $rl, \"ro_cells\": $rc, \"aes_luts\": $aes, \"aes_cores\": $ncore, \"gate_cnt_ffs\": $gate, \"clocks\": \{[join $clks {, }]\}, \"aes_clock\": \"$aesclk\", \"sensor_clock\": \"$roclk\"\}"
    close_design
}
puts $fp "\}"
close $fp
puts COMPARE_DONE

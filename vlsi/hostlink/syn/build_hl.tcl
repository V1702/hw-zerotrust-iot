# Non-project Vivado build of the host link for the Nexys A7-50T.
#   vivado -mode batch -source syn/build_hl.tcl -tclargs [BAUD] [quiet|emi]   (from vlsi/hostlink)
#   quiet -> build/hl_top.bit      the bridge + test register bank only
#   emi   -> build/hl_emi_top.bit  the same plus the v84 aggressor: AES-256 running
#            continuously and the 16-RO power_proxy_sensor gated per encryption.
#            The v84 RTL is READ from ../rtl, never modified.
#   cap   -> build/hl_cap_top.bit  the emi build + a capture BRAM: one whole v84 campaign
#            (2048 strobe rows) block-readable over the link (R1 fresh benign captures).
set baud    [expr {[llength $argv] > 0 ? [lindex $argv 0] : 12000000}]
set variant [expr {[llength $argv] > 1 ? [lindex $argv 1] : "quiet"}]
set out build
file mkdir $out
set hl {rtl/hl_uart.sv rtl/hl_bridge.sv rtl/hl_axil_regbank.sv rtl/hl_core.sv}
if {$variant eq "emi"} {
    set top hl_emi_top
    set_msg_config -id {Synth 8-5435} -new_severity INFO
    set_msg_config -id {Synth 8-5436} -new_severity INFO
    read_verilog -sv [concat ../rtl/security_pkg.sv ../rtl/crypto/aes_pkg.sv \
        ../rtl/crypto/aes256_core.sv ../rtl/sca_monitor/power_proxy_sensor.sv ../rtl/misc/uart_tx.sv \
        $hl rtl/hl_emi_top.sv]
    read_xdc constraints/hl_nexys_a7.xdc
    read_xdc constraints/hl_emi.xdc
    synth_design -top $top -part xc7a50tcsg324-1 -include_dirs ../rtl -generic BAUD=$baud
} elseif {$variant eq "cap"} {
    set top hl_cap_top
    set_msg_config -id {Synth 8-5435} -new_severity INFO
    set_msg_config -id {Synth 8-5436} -new_severity INFO
    read_verilog -sv [concat ../rtl/security_pkg.sv ../rtl/crypto/aes_pkg.sv \
        ../rtl/crypto/aes256_core.sv ../rtl/sca_monitor/power_proxy_sensor.sv ../rtl/misc/uart_tx.sv \
        rtl/hl_uart.sv rtl/hl_bridge.sv rtl/hl_cap_regbank.sv rtl/hl_cap_top.sv]
    read_xdc constraints/hl_nexys_a7.xdc
    read_xdc constraints/hl_cap.xdc
    synth_design -top $top -part xc7a50tcsg324-1 -include_dirs ../rtl -generic BAUD=$baud
} else {
    set top hl_top
    read_verilog -sv [concat $hl rtl/hl_top.sv]
    read_xdc constraints/hl_nexys_a7.xdc
    synth_design -top $top -part xc7a50tcsg324-1 -generic BAUD=$baud
}
opt_design
place_design
route_design
write_checkpoint -force $out/${top}_routed.dcp
report_timing_summary -file $out/${top}_timing_summary.rpt
report_utilization    -file $out/${top}_utilization.rpt
report_io             -file $out/${top}_io.rpt
report_drc            -file $out/${top}_drc.rpt
report_clocks         -file $out/${top}_clocks.rpt
report_clock_interaction -delay_type min_max -file $out/${top}_clock_interaction.rpt
set clk_json {}
foreach c [get_clocks] {
    set src [get_property SOURCE_PINS $c]
    lappend clk_json "{\"name\": \"[get_property NAME $c]\", \"period_ns\": [get_property PERIOD $c], \"source\": \"$src\", \"generated\": [expr {[get_property IS_GENERATED $c] ? "true" : "false"}]}"
}
set wns [get_property SLACK [get_timing_paths -delay_type max]]
set whs [get_property SLACK [get_timing_paths -delay_type min]]
set luts [llength [get_cells -hier -filter {PRIMITIVE_GROUP == LUT}]]
set fp [open $out/${top}_build.json w]
puts $fp "{\"top\": \"$top\", \"variant\": \"$variant\", \"vivado_version\": \"[version -short]\","
puts $fp " \"baud\": $baud, \"wns_ns\": $wns, \"whs_ns\": $whs, \"luts\": $luts,"
puts $fp " \"bram_tiles\": [llength [get_cells -hier -filter {REF_NAME =~ RAMB*}]],"
puts $fp " \"ro_sensor_luts\": [llength [get_cells -hier -filter {NAME =~ *g_ring* && PRIMITIVE_GROUP == LUT}]], \"ro_sensor_cells\": [llength [get_cells -hier -filter {NAME =~ *g_ring*}]],"
puts $fp " \"pin_uart_txd_in\": \"[get_property PACKAGE_PIN [get_ports uart_txd_in]]\", \"dir_uart_txd_in\": \"[get_property DIRECTION [get_ports uart_txd_in]]\","
puts $fp " \"pin_uart_rxd_out\": \"[get_property PACKAGE_PIN [get_ports uart_rxd_out]]\", \"dir_uart_rxd_out\": \"[get_property DIRECTION [get_ports uart_rxd_out]]\","
puts $fp " \"pin_clk\": \"[get_property PACKAGE_PIN [get_ports clk_100m]]\", \"clk_period_ns\": [get_property PERIOD [get_clocks clk_100m]],"
puts $fp " \"clocks\": \[[join $clk_json {, }]\]}"
close $fp
write_bitstream -force $out/${top}.bit
source [file join [file dirname [file normalize [info script]]] ../../syn/zt_provenance.tcl]
zt_write_provenance $out/${top}.bit

# Non-project Vivado build of the host link for the Nexys A7-50T.
#   vivado -mode batch -source syn/build_hl.tcl -tclargs [BAUD]     (run from vlsi/hostlink)
set baud [expr {[llength $argv] ? [lindex $argv 0] : 12000000}]
set out build
file mkdir $out
read_verilog -sv {rtl/hl_uart.sv rtl/hl_bridge.sv rtl/hl_axil_regbank.sv rtl/hl_core.sv rtl/hl_top.sv}
read_xdc constraints/hl_nexys_a7.xdc
synth_design -top hl_top -part xc7a50tcsg324-1 -generic BAUD=$baud
opt_design
place_design
route_design
report_timing_summary -file $out/timing_summary.rpt
report_utilization    -file $out/utilization.rpt
report_io             -file $out/io.rpt
report_drc            -file $out/drc.rpt
set wns [get_property SLACK [get_timing_paths -delay_type max]]
set whs [get_property SLACK [get_timing_paths -delay_type min]]
set fp [open $out/hl_build.json w]
puts $fp "{\"baud\": $baud, \"wns_ns\": $wns, \"whs_ns\": $whs,"
puts $fp " \"bram_tiles\": [llength [get_cells -hier -filter {REF_NAME =~ RAMB*}]],"
puts $fp " \"pin_uart_txd_in\": \"[get_property PACKAGE_PIN [get_ports uart_txd_in]]\", \"dir_uart_txd_in\": \"[get_property DIRECTION [get_ports uart_txd_in]]\","
puts $fp " \"pin_uart_rxd_out\": \"[get_property PACKAGE_PIN [get_ports uart_rxd_out]]\", \"dir_uart_rxd_out\": \"[get_property DIRECTION [get_ports uart_rxd_out]]\","
puts $fp " \"pin_clk\": \"[get_property PACKAGE_PIN [get_ports clk_100m]]\", \"clk_period_ns\": [get_property PERIOD [get_clocks clk_100m]]}"
close $fp
write_bitstream -force $out/hl_top.bit

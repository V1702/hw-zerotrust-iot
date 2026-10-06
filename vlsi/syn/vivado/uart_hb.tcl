# uart_hb.tcl — synth + impl + bitstream + program for the UART heartbeat
# diagnostic, in one shot.  Run from vlsi/:
#   vivado -mode batch -source syn/vivado/uart_hb.tcl            (build only)
#   vivado -mode batch -source syn/vivado/uart_hb.tcl -tclargs program
set PART    "xc7a50t-1csg324"
set TOP     "uart_hb_top"
set RTL     "rtl"
set BIT     "syn/vivado/uart_hb.bit"

set do_program [expr {[llength $argv] > 0 && [lindex $argv 0] eq "program"}]

read_verilog -sv [list "$RTL/misc/uart_tx.sv" "$RTL/misc/uart_hb_top.sv"]
read_xdc "constraints/uart_hb.xdc"

synth_design -top $TOP -part $PART
opt_design
place_design
route_design
report_timing_summary -file "reports/uart_hb_timing.rpt"
write_bitstream -force -file $BIT
source [file join [file dirname [file normalize [info script]]] ../zt_provenance.tcl]
zt_write_provenance $BIT
puts "\[uart_hb\] bitstream -> $BIT"

if {$do_program} {
    open_hw_manager
    connect_hw_server -allow_non_jtag
    open_hw_target
    set dev [lindex [get_hw_devices xc7a*] 0]
    set_property PROGRAM.FILE $BIT $dev
    program_hw_devices $dev
    refresh_hw_device $dev
    puts "\[uart_hb\] board programmed — UART should be streaming 0x55 now"
    close_hw_target
    close_hw_manager
}

# Program a host-link bitstream over JTAG (FT2232 channel A). Run from vlsi/hostlink:
#   vivado -mode batch -source syn/program_hl.tcl -tclargs [build/hl_top.bit | build/hl_emi_top.bit]
set bit [expr {[llength $argv] ? [lindex $argv 0] : "build/hl_top.bit"}]
open_hw_manager
connect_hw_server
open_hw_target
# Record WHICH board was programmed (target name embeds the JTAG serial).
puts "HW_TARGET [current_hw_target]"
set dev [lindex [get_hw_devices xc7a50t*] 0]
current_hw_device $dev
set_property PROGRAM.FILE $bit $dev
program_hw_devices $dev
puts "PROGRAMMED [get_property NAME $dev] $bit"
close_hw_target
disconnect_hw_server

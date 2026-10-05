# Program hl_top.bit over JTAG (FT2232 channel A). Run from vlsi/hostlink:
#   vivado -mode batch -source syn/program_hl.tcl
open_hw_manager
connect_hw_server
open_hw_target
set dev [lindex [get_hw_devices xc7a50t*] 0]
current_hw_device $dev
set_property PROGRAM.FILE build/hl_top.bit $dev
program_hw_devices $dev
puts "PROGRAMMED [get_property NAME $dev]"
close_hw_target
disconnect_hw_server

# =====================================================================
# v84_scan_only.tcl — READ-ONLY JTAG presence check (ATTACKED_CAPTURE_PLAN S0).
#
# Enumerates the hardware target and device and prints the identifying
# properties. It does NOT program the device, does NOT assert reset, does NOT
# arm or read an ILA, and writes nothing to the board. Its whole purpose is so
# that a result document can SAY the board leg is alive rather than assume it.
#
# JTAG is left at the 1 MHz the capture scripts force — the frequency is what
# makes the readback survive the design's own RO EMI, and this script must not
# leave the target in a different state than a capture run would find it.
#
# Run from vlsi/:
#   vivado -mode batch -source syn/vivado/v84_scan_only.tcl
# =====================================================================
open_hw_manager
connect_hw_server -allow_non_jtag

# MEASURED 2026-08-06: the FIRST `get_hw_targets` after a cold `connect_hw_server`
# returns EMPTY and raises `Labtoolstcl 44-199 No matching targets found`, because
# hw_server is still enumerating. A second attempt seconds later found the board.
# One sample is not evidence that a board is absent -- retry before concluding it.
set tgts {}
for {set try 1} {$try <= 5} {incr try} {
    catch { set tgts [get_hw_targets] }
    if {[llength $tgts] > 0} { break }
    puts "SCAN attempt $try: no target yet, waiting"
    after 3000
}
puts "SCAN targets: $tgts"
if {[llength $tgts] == 0} {
    puts "SCAN RESULT: NO TARGET — the board did not enumerate after 5 attempts"
    close_hw_manager
    exit 1
}
current_hw_target [lindex $tgts 0]
catch { set_property PARAM.FREQUENCY_HZ 1000000 [current_hw_target] }
open_hw_target
# Ask what the object HAS before asking for it. Item (3) lost a whole batch to a
# `get_property` on a name that did not exist, swallowed by a `catch`.
foreach p {NAME UID} {
    if {[catch {set v [get_property $p [current_hw_target]]} e]} { set v "<$e>" }
    puts "SCAN target $p = $v"
}
puts "SCAN target properties: [list_property [current_hw_target]]"
set devs [get_hw_devices xc7a*]
puts "SCAN devices: $devs"
if {[llength $devs] > 0} {
    current_hw_device [lindex $devs 0]
    foreach p {PART NAME} {
        if {[catch {set v [get_property $p [current_hw_device]]} e]} { set v "<$e>" }
        puts "SCAN device $p = $v"
    }
    puts "SCAN device properties: [list_property [current_hw_device]]"
}
puts "SCAN RESULT: OK"
close_hw_target
disconnect_hw_server
close_hw_manager
exit 0

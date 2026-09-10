# =====================================================================
# v84 — PROBE the board, and PROGRAM it if (and only if) it is blank.
#
# WHY THIS FILE EXISTS
# --------------------
# `v84_ila_livetraffic.tcl` (the live-traffic producer) deliberately contains
# NO `program_hw_devices`, and that is correct: reconfiguring the fabric
# mid-campaign destroys the very capture a recovery attempt would be trying to
# save (see that file's header, and vlsi/BUGS_FIXED.md 2026-08-07).
#
# But the consequence was never written down anywhere: the producer therefore
# REQUIRES the bitstream to be loaded ALREADY, and says nothing if it is not.
# On 2026-09-10 the board had been power-cycled since the August campaign and
# was BLANK. The producer would have armed against dead silicon and every arm
# would have come back inadmissible, with no error naming the real cause.
#
# Programming a blank part BEFORE any arm is a different act from reprogramming
# mid-campaign: there is nothing in flight to destroy. This script does the
# first and refuses the second.
#
# THE PROBE TRAP — DO NOT SKIP THE .ltx
# -------------------------------------
# `get_hw_ilas` returns an EMPTY list on a correctly configured board when
# `PROBES.FILE` is unset. An empty list without the .ltx associated is
# therefore NOT evidence of a blank part, and reading it as such leads to
# reprogramming a board that was fine. This script associates the .ltx BEFORE
# it draws any conclusion. (Also: `REGISTER.IR.BIT05_DONE` does not exist as a
# property on xc7a50t_0 in 2025.2 -- do not reach for it.)
#
# USAGE, from vlsi/ :
#   vivado -mode batch -log prog.log -journal prog.jou \
#          -source syn/vivado/v84_program_and_probe.tcl
#   vivado ... -source syn/vivado/v84_program_and_probe.tcl -tclargs probe
#
#   default     probe, and program ONLY if blank
#   probe       probe and report; never program
#   force       program unconditionally (power-cycled board, changed bitstream)
#
# EXIT: 0 on success, 1 on any failure. The board is left with the target
# CLOSED so the producer can open it cleanly.
#
# NEVER CPU-RESET (C12) to recover anything here. BTNU (M18) only.
# =====================================================================
set MODE "auto"
if {[llength $argv] >= 1} { set MODE [lindex $argv 0] }
if {[lsearch -exact {auto probe force} $MODE] < 0} {
    puts "PROG_RESULT=BAD_MODE: $MODE (want auto|probe|force)"
    exit 1
}

set HERE [file dirname [file normalize [info script]]]
set BIT  [file join $HERE "v84_ila.bit"]
set LTX  [file join $HERE "v84_ila.ltx"]
foreach f [list $BIT $LTX] {
    if {![file exists $f]} { puts "PROG_RESULT=MISSING: $f"; exit 1 }
}

open_hw_manager
catch { connect_hw_server -quiet }

# The FIRST get_hw_targets after a cold hw_server can legitimately return
# nothing -- the documented retry (v84_ila_livetraffic.tcl header, trap 1).
set tgts {}
for {set i 0} {$i < 3} {incr i} {
    catch { set tgts [get_hw_targets] }
    if {[llength $tgts] > 0} { break }
    after 1000
}
if {[llength $tgts] == 0} {
    puts "PROG_RESULT=NO_TARGET — board unplugged, powered off, or the Digilent"
    puts "                       driver did not enumerate. Check USB first."
    exit 1
}
current_hw_target [lindex $tgts 0]
puts "PROG_TARGET=[current_hw_target]"
if {[catch { open_hw_target } e]} { puts "PROG_RESULT=OPEN_FAILED: $e"; exit 1 }

set d [lindex [get_hw_devices] 0]
current_hw_device $d
puts "PROG_DEVICE=$d"

# Associate the probes file FIRST, then ask -- see "THE PROBE TRAP" above.
catch { set_property PROBES.FILE      $LTX $d }
catch { set_property FULL_PROBES.FILE $LTX $d }
catch { refresh_hw_device -quiet $d }
set ilas [get_hw_ilas -quiet -of_objects $d]
puts "PROG_ILA_COUNT_BEFORE=[llength $ilas]"

set need 0
if {$MODE eq "force"} {
    set need 1
} elseif {[llength $ilas] == 0} {
    set need 1
}

if {$MODE eq "probe"} {
    if {[llength $ilas] == 0} {
        puts "PROG_RESULT=BLANK — the fabric is NOT configured. The producer"
        puts "                    will NOT program it. Run this without 'probe'."
    } else {
        puts "PROG_RESULT=CONFIGURED"
    }
    catch { close_hw_target }
    exit 0
}

if {!$need} {
    puts "PROG_ACTION=none — already configured, left untouched"
} else {
    puts "PROG_ACTION=program"
    set_property PROGRAM.FILE $BIT $d
    if {[catch { program_hw_devices $d } e]} {
        puts "PROG_RESULT=PROGRAM_FAILED: $e"
        exit 1
    }
    catch { refresh_hw_device $d }
    set ilas [get_hw_ilas -quiet -of_objects $d]
}

puts "PROG_ILA_COUNT=[llength $ilas]"
if {[llength $ilas] == 0} {
    puts "PROG_RESULT=PROGRAMMED_BUT_NO_ILA — the bitstream loaded but no debug"
    puts "                    core came up. Do NOT start the campaign."
    exit 1
}
foreach ila $ilas {
    set depth "?"
    catch { set depth [get_property CONTROL.DATA_DEPTH $ila] }
    puts "PROG_ILA=$ila DEPTH=$depth"
    # 2048 is the admissibility bar (2048 rows, dbg_phase splitting 1024/1024).
    # A different depth means a different bitstream, and every committed
    # real-silicon figure assumes this one.
    if {$depth ne "2048"} {
        puts "PROG_RESULT=WRONG_DEPTH: $depth, expected 2048. This is not the"
        puts "                    bitstream the committed figures were taken on."
        exit 1
    }
}
catch { close_hw_target }
puts "PROG_RESULT=OK"

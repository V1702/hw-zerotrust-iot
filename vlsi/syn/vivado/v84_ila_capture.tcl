# =====================================================================
# v84_ila_capture.tcl — program v84_ila.bit, arm the ILA, capture the
# 2048-encryption campaign over JTAG, and export to CSV.
#
# Run from vlsi/:
#   vivado -mode batch -source syn/vivado/v84_ila_capture.tcl
# Then PRESS BTNU on the board when prompted ("ILA ARMED").
# =====================================================================
set BIT "syn/vivado/v84_ila.bit"
set LTX "syn/vivado/v84_ila.ltx"
set CSV "reports/v84_ila_capture.csv"

open_hw_manager
connect_hw_server -allow_non_jtag
# Lower the JTAG TCK to 2.5 MHz: the Digilent default (~30 MHz) is faster than
# the 25 MHz debug-hub clock, which corrupts ILA readback. TCK << hub clock.
current_hw_target [lindex [get_hw_targets] 0]
catch { set_property PARAM.FREQUENCY_HZ 1000000 [current_hw_target] }
open_hw_target
set dev [lindex [get_hw_devices xc7a*] 0]
current_hw_device $dev
set_property PROGRAM.FILE      $BIT $dev
set_property PROBES.FILE       $LTX $dev
set_property FULL_PROBES.FILE  $LTX $dev
program_hw_devices $dev
refresh_hw_device $dev

set ila [lindex [get_hw_ilas -of_objects $dev] 0]
reset_hw_ila $ila

# Depth, trigger at position 0, BASIC capture (storage qualification).
# TRIGGER_MODE is read-only (auto BASIC_ONLY since the core has no trig-in).
catch { set_property CONTROL.DATA_DEPTH       2048 $ila }
catch { set_property CONTROL.TRIGGER_POSITION 0    $ila }
set_property CONTROL.CAPTURE_MODE BASIC $ila

# Trigger on the first strobe; store ONLY strobe cycles (one per encryption).
set_property TRIGGER_COMPARE_VALUE eq1'b1 [get_hw_probes {dbg_strobe} -of_objects $ila]
set_property CAPTURE_COMPARE_VALUE eq1'b1 [get_hw_probes {dbg_strobe} -of_objects $ila]

# Export probes in decimal (UNSIGNED) so the CSV is trivial to parse.
foreach pn {dbg_sample dbg_phase dbg_group dbg_ctxor dbg_strobe} {
    catch { set_property DISPLAY_RADIX UNSIGNED [get_hw_probes $pn -of_objects $ila] }
}

run_hw_ila $ila
puts "=========================================================="
puts ">>> ILA ARMED — PRESS THE BTNU BUTTON (M18) ON THE BOARD <<<"
puts "=========================================================="
flush stdout

wait_on_hw_ila -timeout 300 $ila
upload_hw_ila_data $ila
write_hw_ila_data -csv_file $CSV -force [current_hw_ila_data]
puts "\[v84_ila_capture\] saved -> $CSV"

close_hw_target
close_hw_manager

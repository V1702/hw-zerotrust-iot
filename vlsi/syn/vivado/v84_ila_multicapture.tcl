# =====================================================================
# v84_ila_multicapture.tcl — capture the 2048-encryption campaign K times
# in ONE Vivado/hw_server session to characterise run-to-run TVLA variance
# on real silicon.  Each iteration reprograms the device (resets the FSM),
# arms the ILA, then waits for the user to press BTNU (M18).
#
# Output: reports/factor3_runs/run<NN>.csv  (NN = 02,03,...)
#
# Run from vlsi/:
#   vivado -mode batch -source syn/vivado/v84_ila_multicapture.tcl -tclargs 6 2
#     tclargs: <num_runs> <start_index>
# =====================================================================
set BIT "syn/vivado/v84_ila.bit"
set LTX "syn/vivado/v84_ila.ltx"
set OUTDIR "reports/factor3_runs"
file mkdir $OUTDIR

set NRUNS 6
set START 2
if {[llength $argv] >= 1} { set NRUNS [lindex $argv 0] }
if {[llength $argv] >= 2} { set START [lindex $argv 1] }

open_hw_manager
connect_hw_server -allow_non_jtag
current_hw_target [lindex [get_hw_targets] 0]
catch { set_property PARAM.FREQUENCY_HZ 1000000 [current_hw_target] }
open_hw_target
set dev [lindex [get_hw_devices xc7a*] 0]
current_hw_device $dev
set_property PROGRAM.FILE      $BIT $dev
set_property PROBES.FILE       $LTX $dev
set_property FULL_PROBES.FILE  $LTX $dev

for {set i 0} {$i < $NRUNS} {incr i} {
    set idx [expr {$START + $i}]
    set nn  [format "%02d" $idx]
    set CSV "$OUTDIR/run$nn.csv"

    puts "\n===== RUN $nn  ([expr {$i+1}]/$NRUNS) : programming device ====="
    program_hw_devices $dev
    refresh_hw_device $dev

    set ila [lindex [get_hw_ilas -of_objects $dev] 0]
    reset_hw_ila $ila
    catch { set_property CONTROL.DATA_DEPTH       2048 $ila }
    catch { set_property CONTROL.TRIGGER_POSITION 0    $ila }
    set_property CONTROL.CAPTURE_MODE BASIC $ila
    set_property TRIGGER_COMPARE_VALUE eq1'b1 [get_hw_probes {dbg_strobe} -of_objects $ila]
    set_property CAPTURE_COMPARE_VALUE eq1'b1 [get_hw_probes {dbg_strobe} -of_objects $ila]
    foreach pn {dbg_sample dbg_phase dbg_group dbg_ctxor dbg_strobe} {
        catch { set_property DISPLAY_RADIX UNSIGNED [get_hw_probes $pn -of_objects $ila] }
    }

    run_hw_ila $ila
    puts "=========================================================="
    puts ">>> RUN $nn ARMED — PRESS BTNU (M18) ON THE BOARD NOW <<<"
    puts "=========================================================="
    flush stdout

    # The fast 16x 3-stage rings intermittently inject EMI into the capture
    # clock -> corrupted JTAG readback (~50%).  Catch it, skip this run, and
    # continue; the next iteration reprograms and re-arms cleanly.
    if {[catch {
        wait_on_hw_ila -timeout 300 $ila
        upload_hw_ila_data $ila
        write_hw_ila_data -csv_file $CSV -force [current_hw_ila_data]
    } emsg]} {
        puts "\[multicapture\] run $nn CORRUPTED/skipped: $emsg"
        flush stdout
        # try to recover the hw connection for the next iteration
        catch { close_hw_target }
        catch { close_hw_manager }
        catch { open_hw_manager }
        catch { connect_hw_server -allow_non_jtag }
        catch { current_hw_target [lindex [get_hw_targets] 0] }
        catch { set_property PARAM.FREQUENCY_HZ 1000000 [current_hw_target] }
        catch { open_hw_target }
        set dev [lindex [get_hw_devices xc7a*] 0]
        current_hw_device $dev
        set_property PROGRAM.FILE      $BIT $dev
        set_property PROBES.FILE       $LTX $dev
        set_property FULL_PROBES.FILE  $LTX $dev
        continue
    }
    puts "\[multicapture\] run $nn saved -> $CSV"
    flush stdout
}

close_hw_target
close_hw_manager
puts "\[multicapture\] all $NRUNS runs done."

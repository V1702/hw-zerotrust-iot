# =====================================================================
# v84_ila_timed.tcl — L2 of QUEUE_VOLUME_PLAN.md.
#
# A copy of v84_ila_multicapture.tcl with the capture wrapped in
# `clock milliseconds` timestamps, so the board can VALIDATE the L1
# derivation (vlsi/sca/campaign_cadence.py).  THE RTL AND THE BITSTREAM ARE
# UNTOUCHED — same v84_ila.bit, same v84_ila.ltx, same 1 MHz JTAG frequency
# (which is what makes the readback survive the RO EMI).
#
# TWO INTERVALS ARE RECORDED PER RUN:
#   arm_to_full   — run_hw_ila -> ILA full.  INCLUDES the human's reaction
#                   time before BTNU, so it is an UPPER BOUND only.
#   trig_to_full  — first dbg_strobe (ILA leaves "waiting for trigger") ->
#                   ILA full.  Excludes human reaction; this is the interval
#                   that actually corresponds to the derived campaign
#                   duration.  Obtained by polling CORE_STATUS over JTAG, so
#                   its granularity is one poll round-trip (recorded).
# The poll is strictly ADDITIVE: whatever it does, the run still finishes
# through wait_on_hw_ila / upload_hw_ila_data exactly as multicapture does.
# Pass <poll>=0 to disable it if polling is found to disturb the capture.
#
# Run from vlsi/:
#   vivado -mode batch -source syn/vivado/v84_ila_timed.tcl -tclargs 6 1 1
#     tclargs: <num_runs> <start_index> <poll 0|1>
#
# Output: reports/timed_runs/run<NN>.csv  +  reports/timed_runs/timing.csv
# =====================================================================
set BIT "syn/vivado/v84_ila.bit"
set LTX "syn/vivado/v84_ila.ltx"
set OUTDIR "reports/timed_runs"
file mkdir $OUTDIR

set NRUNS   6
set START   1
set POLL    1
set REFRESH 10
if {[llength $argv] >= 1} { set NRUNS   [lindex $argv 0] }
if {[llength $argv] >= 2} { set START   [lindex $argv 1] }
if {[llength $argv] >= 3} { set POLL    [lindex $argv 2] }
if {[llength $argv] >= 4} { set REFRESH [lindex $argv 3] }

set LOG "$OUTDIR/timing.csv"
if {![file exists $LOG]} {
    set fh [open $LOG w]
    puts $fh "run,outcome,arm_to_full_ms,trig_to_full_ms,arm_to_trig_ms,polls,poll_rtt_ms,note"
    close $fh
}
proc logrow {log row} {
    set fh [open $log a]
    puts $fh $row
    close $fh
}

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

    # MEASURED 2026-08-06: with the default refresh rate, STATUS.SAMPLE_COUNT
    # is FROZEN between refreshes — it reported one constant value for the whole
    # capture and then jumped to FULL ~490 ms later in every run.  That ~490 ms
    # is the refresh period, NOT the campaign.  Turn the refresh down so the
    # fill level is actually re-read from hardware.
    if {[catch { set_property CORE_REFRESH_RATE_MS $REFRESH $ila } e]} {
        puts "\[timed\] CORE_REFRESH_RATE_MS not settable: $e"
    } else {
        puts "\[timed\] CORE_REFRESH_RATE_MS = [get_property CORE_REFRESH_RATE_MS $ila]"
    }
    flush stdout

    run_hw_ila $ila
    set t_arm [clock milliseconds]
    puts "=========================================================="
    puts ">>> RUN $nn ARMED — PRESS BTNU (M18) ON THE BOARD NOW <<<"
    puts ">>> BTNU ONLY.  NEVER PRESS CPU-RESET (C12).           <<<"
    puts "=========================================================="
    flush stdout

    set t_trig -1
    set t_full -1
    set polls 0
    set rtt -1
    set pnote "poll-disabled"

    if {$POLL} {
        set pnote "ok"
        # STATUS.SAMPLE_COUNT is the ILA's live fill level.  Polling it gives
        # the campaign's FILL RATE directly — strobes/s, which is exactly what
        # L1 derives — instead of only a duration, and it is free of the
        # human's reaction time because the clock starts at the FIRST STROBE,
        # not at the arm.  NOTE the property prefix: it is STATUS.CORE_STATUS /
        # STATUS.SAMPLE_COUNT.  Bare CORE_STATUS does not exist on hw_ila and
        # silently costs you the whole measurement.
        set r0 [clock milliseconds]
        catch { get_property STATUS.SAMPLE_COUNT $ila }
        set rtt [expr {[clock milliseconds] - $r0}]

        set FILL "$OUTDIR/fill$nn.csv"
        set fh [open $FILL w]
        puts $fh "t_ms,sample_count,core_status"
        set t0 [clock milliseconds]
        set deadline [expr {$t0 + 300000}]
        set last -1
        while {[clock milliseconds] < $deadline} {
            incr polls
            if {[catch {
                set sc [get_property STATUS.SAMPLE_COUNT $ila]
                set st [get_property STATUS.CORE_STATUS $ila]
            } e]} { set pnote "poll-error"; puts "\[timed\] poll error: $e"; break }
            set now [clock milliseconds]
            puts $fh "[expr {$now - $t0}],$sc,[string map [list , {;}] $st]"
            if {$polls <= 2} { puts "\[timed\] run $nn STATUS = '$st' count=$sc"; flush stdout }
            if {$sc > 0 && $t_trig < 0} { set t_trig $now }
            if {[string first "FULL" [string toupper $st]] >= 0} {
                set t_full $now
                break
            }
            # Before the trigger we may be waiting minutes for the human, so
            # throttle; once the campaign is filling, poll flat out — the
            # granularity of the fill-rate fit is one poll round-trip.
            if {$sc <= 0} { after 20 }
        }
        close $fh
        if {$t_full < 0 && $pnote eq "ok"} { set pnote "fill-poll-timeout" }
        puts "\[timed\] run $nn poll done: $polls polls, rtt ${rtt} ms, note=$pnote"
        flush stdout
    }

    # The fast 16x 3-stage rings intermittently inject EMI into the capture
    # clock -> corrupted JTAG readback (~50%).  Catch it, log it, and continue;
    # the next iteration reprograms and re-arms cleanly.  Corrupted runs are
    # REPORTED, never silently dropped (QUEUE_VOLUME_PLAN.md G3).
    if {[catch {
        wait_on_hw_ila -timeout 300 $ila
        upload_hw_ila_data $ila
        write_hw_ila_data -csv_file $CSV -force [current_hw_ila_data]
    } emsg]} {
        set t_end [clock milliseconds]
        puts "\[timed\] run $nn CORRUPTED/skipped: $emsg"
        flush stdout
        # flatten commas AND newlines: a multi-line Vivado error would
        # otherwise split into bogus extra CSV rows
        logrow $LOG "$nn,CORRUPTED,[expr {$t_end - $t_arm}],-1,-1,$polls,$rtt,[string map [list , {;} \n { } \r {}] $emsg]"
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
    set t_end [clock milliseconds]
    if {$t_full < 0} { set t_full $t_end }
    set a2f [expr {$t_full - $t_arm}]
    set t2f [expr {$t_trig >= 0 ? $t_full - $t_trig : -1}]
    set a2t [expr {$t_trig >= 0 ? $t_trig - $t_arm : -1}]
    puts "\[timed\] run $nn saved -> $CSV   arm_to_full=${a2f} ms  trig_to_full=${t2f} ms"
    flush stdout
    logrow $LOG "$nn,CAPTURED,$a2f,$t2f,$a2t,$polls,$rtt,$pnote"
}

close_hw_target
close_hw_manager
puts "\[timed\] all $NRUNS arms done. Validate every CSV by STROBE COUNT before use."

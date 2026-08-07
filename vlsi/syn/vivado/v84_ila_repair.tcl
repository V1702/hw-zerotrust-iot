# =====================================================================
# v84_ila_repair.tcl — close-out item (4b), task R1.
#
# A COPY of v84_ila_timed.tcl with a DIFFERENT OUTDIR.  Read this before
# changing anything:
#
#   v84_ila_timed.tcl writes reports/timed_runs/run<NN>.csv and APPENDS
#   reports/timed_runs/timing.csv.  BOTH ARE TRACKED AND COMMITTED, and
#   vlsi/sca/validate_timed_runs.py --check recomputes timed_runs_validation.json
#   from whatever is in that directory — a committed test runs it in a
#   subprocess.  A single new file under timed_runs/ makes committed evidence
#   drift and turns the suite RED.  Hence: NEW DIRECTORY, NEW EVIDENCE FILE,
#   nothing tracked moves.  Do not "fix" this by pointing OUTDIR back.
#
# WHY IT EXISTS.  ATTACKED_CAPTURE_RESULT.md §4.2 found that three of the SIX
# CANONICAL CAPTURES (factor3_runs/run01, run08, run11) hold 2048 rows but only
# 2047 strobes, splitting dbg_phase 1024/1023 — the ILA trigger-position
# artefact QUEUE_VOLUME_RESULT.md §4c characterised and used to reject arms 03,
# 04 and 23.  No committed number is materially affected (every consumer filters
# dbg_strobe == "1", so the null never entered a feature vector), but half the
# canonical set fails a bar the project wrote itself.  This script captures
# THREE fresh campaigns so that a fully-admissible six exists.  The three
# defective captures are NEVER touched, moved or deleted: they are the evidence
# that the defect was real.
#
# THE RTL AND THE BITSTREAM ARE UNTOUCHED — same v84_ila.bit, same v84_ila.ltx,
# same 1 MHz JTAG frequency (which is what makes the readback survive the RO
# EMI), same CORE_REFRESH_RATE_MS 10 (without it STATUS.SAMPLE_COUNT is frozen
# between refreshes and the poll measures the refresh period, not the campaign).
#
# THREE THINGS THIS ADDS OVER v84_ila_timed.tcl, all measured failures:
#   1. get_hw_targets RETRY.  The FIRST get_hw_targets after a cold
#      connect_hw_server returns EMPTY and raises Labtoolstcl 44-199 — hw_server
#      is still enumerating.  That is NOT an absent board.  Pattern lifted from
#      v84_scan_only.tcl.
#   2. STALE-FULL CHECK.  A FULL on the first poll after arming means the
#      PREVIOUS arm left the readback wedged (seen on arms 15 and 21 of item 3).
#      The arm is logged WEDGED, the device is reprogrammed, and the data is NOT
#      uploaded — it cannot be trusted.
#   3. ARM BUDGET.  Hard-capped: the operator has to physically press BTNU for
#      every arm and the measured yield is 31 % (16 arms -> 5 admissible).
#      12 arms for 3 good captures.  Past the cap the script STOPS rather than
#      keep asking.
#
# BTNU (M18) ONLY.  NEVER CPU-RESET (C12): reset aborts the campaign and still
# reads back "clean" with zero encryptions — 0/8 vs 4/8, see
# silicon_capture_btnu_only.  The prompt is printed and then the script waits
# ~5 s before the press is expected: arm 23 triggered at arming (arm->trig 5 ms)
# on a stray strobe and came out inadmissible.
#
# Admissible ONLY at 2048 rows with dbg_phase splitting exactly 1024/1024.
# Validate every capture by STROBE COUNT before use.  Never relax the bar, never
# silently drop a corrupted arm — every arm lands in the log.
#
# Run from vlsi/:
#   vivado -mode batch -source syn/vivado/v84_ila_repair.tcl -tclargs 12 1 1
#     tclargs: <num_arms> <start_index> <poll 0|1> [refresh_ms]
#
# Output: reports/repair_runs/run<NN>.csv  +  reports/repair_runs/timing.csv
#         reports/repair_runs/fill<NN>.csv
# =====================================================================
set BIT "syn/vivado/v84_ila.bit"
set LTX "syn/vivado/v84_ila.ltx"

# THE ONE LINE THAT MATTERS.  Not reports/timed_runs.  See the header.
set OUTDIR "reports/repair_runs"
file mkdir $OUTDIR

set NRUNS   12
set START   1
set POLL    1
set REFRESH 10
set ARMCAP  12
if {[llength $argv] >= 1} { set NRUNS   [lindex $argv 0] }
if {[llength $argv] >= 2} { set START   [lindex $argv 1] }
if {[llength $argv] >= 3} { set POLL    [lindex $argv 2] }
if {[llength $argv] >= 4} { set REFRESH [lindex $argv 3] }
# MEASURED THE HARD WAY 2026-08-07: `-log`/`-journal` placed AFTER `-tclargs` are
# swallowed into argv, so REFRESH silently became "-log", set_property
# CORE_REFRESH_RATE_MS failed into its catch, and the run would have proceeded
# with the FROZEN SAMPLE_COUNT this script exists to avoid. Vivado's own flags
# must come BEFORE -tclargs. Refuse the run rather than degrade it quietly.
foreach {vn vv} [list NRUNS $NRUNS START $START POLL $POLL REFRESH $REFRESH] {
    if {![string is integer -strict $vv]} {
        puts "\[repair\] FATAL: $vn = '$vv' is not an integer."
        puts "\[repair\] Vivado flags (-log/-journal) must come BEFORE -tclargs."
        exit 1
    }
}
if {$NRUNS > $ARMCAP} {
    puts "\[repair\] arm budget is $ARMCAP; clamping $NRUNS -> $ARMCAP"
    set NRUNS $ARMCAP
}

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

# Cold-connect enumeration retry.  One empty get_hw_targets is not evidence that
# the board is absent (Labtoolstcl 44-199); v84_scan_only.tcl measured it.
proc connect_with_retry {} {
    set tgts {}
    for {set try 1} {$try <= 5} {incr try} {
        catch { set tgts [get_hw_targets] }
        if {[llength $tgts] > 0} { break }
        puts "\[repair\] enumeration attempt $try: no target yet, waiting 3 s"
        flush stdout
        after 3000
    }
    if {[llength $tgts] == 0} {
        puts "\[repair\] NO TARGET — the board did not enumerate after 5 attempts"
        return 0
    }
    current_hw_target [lindex $tgts 0]
    catch { set_property PARAM.FREQUENCY_HZ 1000000 [current_hw_target] }
    open_hw_target
    return 1
}

open_hw_manager
connect_hw_server -allow_non_jtag
if {![connect_with_retry]} {
    catch { close_hw_manager }
    exit 1
}
set dev [lindex [get_hw_devices xc7a*] 0]
current_hw_device $dev
set_property PROGRAM.FILE      $BIT $dev
set_property PROBES.FILE       $LTX $dev
set_property FULL_PROBES.FILE  $LTX $dev

for {set i 0} {$i < $NRUNS} {incr i} {
    set idx [expr {$START + $i}]
    set nn  [format "%02d" $idx]
    set CSV "$OUTDIR/run$nn.csv"

    puts "\n===== ARM $nn  ([expr {$i+1}]/$NRUNS) : programming device ====="
    flush stdout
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

    # Without this the ILA's STATUS.SAMPLE_COUNT is FROZEN between status
    # refreshes: it reports one constant value for the whole capture and then
    # jumps to FULL ~490 ms later.  That 490 ms is the refresh period wearing the
    # campaign's clothes.  NOTE the STATUS. prefix on the reads below — a bare
    # CORE_STATUS raises Labtoolstcl 44-155 into a catch and silently costs the
    # whole measurement (QUEUE_VOLUME_RESULT.md §4b).
    if {[catch { set_property CORE_REFRESH_RATE_MS $REFRESH $ila } e]} {
        puts "\[repair\] CORE_REFRESH_RATE_MS not settable: $e"
    } else {
        puts "\[repair\] CORE_REFRESH_RATE_MS = [get_property CORE_REFRESH_RATE_MS $ila]"
    }
    flush stdout

    run_hw_ila $ila
    set t_arm [clock milliseconds]

    # PRE-PRESS TRIAGE, before the operator is asked for anything.  Two distinct
    # conditions, both of which make the press worthless, and both of which are
    # detectable at arming.  MEASURED 2026-08-07 on arms 01-04.
    #
    # (a) STALE FULL.  MUST BE RE-READ BEFORE IT IS BELIEVED.  A genuine FULL
    #     cannot survive `program_hw_devices` + `reset_hw_ila` + `run_hw_ila` —
    #     configuring the fabric clears the ILA.  What DOES survive is the status
    #     CACHE, which QUEUE_VOLUME_RESULT.md §4b established is refreshed only on
    #     the CORE_REFRESH_RATE_MS cadence and is frozen between refreshes.  So an
    #     immediate poll after arming reads the PRE-PROGRAM value.  Arms 01 and 04
    #     were both declared WEDGED on exactly that stale read — arm 04 within
    #     milliseconds of a full reconnect and reprogram, which cannot leave a
    #     real FULL behind.  Settle, re-read, and only then believe it.
    #
    # (b) PRE-TRIGGERED.  If the sample count is already > 0 before the operator
    #     has pressed anything, the ILA has stored its TRIGGER-POSITION sample —
    #     the null row with dbg_strobe = 0 (QUEUE_VOLUME_RESULT.md §4c).  This is
    #     ARITHMETIC, not a heuristic: the buffer holds 2048 slots, one is now
    #     spent, the campaign emits 2048 real strobes, so at most 2047 can be
    #     stored and the capture MUST come out 1024/1023.  Arm 02 is the worked
    #     example — count=1 at arming, and the CSV censused 2047 strobes.  Asking
    #     for a press on such an arm spends the operator's time on a capture that
    #     is already inadmissible.  THE BAR IS NOT RELAXED ANYWHERE: the doomed
    #     arm is skipped and logged, never accepted.
    set skip 0
    if {$POLL} {
        # One refresh period, then a second read, before any verdict.
        after 300
        set st0 ""; set sc0 -1
        catch { set st0 [get_property STATUS.CORE_STATUS $ila] }
        catch { set sc0 [get_property STATUS.SAMPLE_COUNT $ila] }
        if {[string first "FULL" [string toupper $st0]] >= 0} {
            puts "\[repair\] arm $nn first read says FULL — re-reading after settle"
            flush stdout
            after 700
            catch { set st0 [get_property STATUS.CORE_STATUS $ila] }
            catch { set sc0 [get_property STATUS.SAMPLE_COUNT $ila] }
        }
        puts "\[repair\] arm $nn settled poll: STATUS='$st0' count=$sc0"
        flush stdout

        if {[string first "FULL" [string toupper $st0]] >= 0} {
            set skip 1
            puts "\[repair\] arm $nn WEDGED — FULL persists after a settled re-read."
            puts "\[repair\] DO NOT PRESS.  Reprogramming; the data is not trusted."
            flush stdout
            logrow $LOG "$nn,WEDGED,-1,-1,-1,2,-1,FULL persisted after settled re-read; readback wedged; no press requested; not uploaded"
        } elseif {$sc0 > 0} {
            set skip 1
            puts "\[repair\] arm $nn PRE-TRIGGERED — count=$sc0 before any press."
            puts "\[repair\] The trigger-position null already holds a buffer slot, so"
            puts "\[repair\] this arm can only ever fill 2047 strobes (1024/1023)."
            puts "\[repair\] DO NOT PRESS.  Skipping an arm that is already inadmissible."
            flush stdout
            logrow $LOG "$nn,PRE-TRIGGERED,-1,-1,-1,2,-1,sample_count=$sc0 at arming; trigger-position null holds a slot so the capture can only reach 2047 strobes (1024/1023); no press requested; bar NOT relaxed"
        }
    }
    if {$skip} { continue }

    puts "=========================================================="
    puts ">>> ARM $nn ARMED.  WAIT FOR THE GO, THEN PRESS BTNU (M18) <<<"
    puts ">>> BTNU ONLY.  NEVER PRESS CPU-RESET (C12).              <<<"
    puts "=========================================================="
    flush stdout
    # Arm 23 of item (3) triggered on a stray strobe 5 ms after arming and came
    # out inadmissible.  Give the ILA a settling window before the press.
    after 5000
    puts ">>> ARM $nn : PRESS BTNU NOW <<<"
    flush stdout

    set t_trig -1
    set t_full -1
    set polls 0
    set rtt -1
    set pnote "poll-disabled"

    if {$POLL} {
        set pnote "ok"
        set r0 [clock milliseconds]
        catch { get_property STATUS.SAMPLE_COUNT $ila }
        set rtt [expr {[clock milliseconds] - $r0}]

        set FILL "$OUTDIR/fill$nn.csv"
        set fh [open $FILL w]
        puts $fh "t_ms,sample_count,core_status"
        set t0 [clock milliseconds]
        set deadline [expr {$t0 + 300000}]
        while {[clock milliseconds] < $deadline} {
            incr polls
            if {[catch {
                set sc [get_property STATUS.SAMPLE_COUNT $ila]
                set st [get_property STATUS.CORE_STATUS $ila]
            } e]} { set pnote "poll-error"; puts "\[repair\] poll error: $e"; break }
            set now [clock milliseconds]
            puts $fh "[expr {$now - $t0}],$sc,[string map [list , {;}] $st]"
            if {$sc > 0 && $t_trig < 0} {
                set t_trig $now
                puts "\[repair\] arm $nn TRIGGERED at [expr {$now - $t_arm}] ms after arming"
                flush stdout
            }
            if {[string first "FULL" [string toupper $st]] >= 0} {
                set t_full $now
                break
            }
            # Before the trigger we may wait minutes for the operator, so
            # throttle; once filling, poll flat out.
            if {$sc <= 0} { after 20 }
        }
        close $fh
        if {$t_full < 0 && $pnote eq "ok"} { set pnote "fill-poll-timeout" }
        puts "\[repair\] arm $nn poll done: $polls polls, rtt ${rtt} ms, note=$pnote"
        flush stdout
    }

    # The fast 16x 3-stage rings intermittently inject EMI into the capture clock
    # -> corrupted JTAG readback (~50 %).  Catch it, LOG it, and continue; the
    # next iteration reprograms and re-arms cleanly.  Corrupted arms are
    # REPORTED, never silently dropped.
    if {[catch {
        wait_on_hw_ila -timeout 300 $ila
        upload_hw_ila_data $ila
        write_hw_ila_data -csv_file $CSV -force [current_hw_ila_data]
    } emsg]} {
        set t_end [clock milliseconds]
        puts "\[repair\] arm $nn CORRUPTED/skipped: $emsg"
        flush stdout
        # flatten commas AND newlines: a multi-line Vivado error would otherwise
        # split into bogus extra CSV rows
        logrow $LOG "$nn,CORRUPTED,[expr {$t_end - $t_arm}],-1,-1,$polls,$rtt,[string map [list , {;} \n { } \r {}] $emsg]"
        catch { close_hw_target }
        catch { close_hw_manager }
        catch { open_hw_manager }
        catch { connect_hw_server -allow_non_jtag }
        if {![connect_with_retry]} {
            puts "\[repair\] board did not come back after a corrupted arm; stopping"
            catch { close_hw_manager }
            exit 1
        }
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
    puts "\[repair\] arm $nn saved -> $CSV   arm_to_full=${a2f} ms  trig_to_full=${t2f} ms  arm_to_trig=${a2t} ms"
    if {$a2t >= 0 && $a2t < 1000} {
        puts "\[repair\] WARNING arm $nn triggered ${a2t} ms after arming — this is the"
        puts "\[repair\] arm-23 signature (stray strobe at arming).  Expect inadmissible."
    }
    flush stdout
    logrow $LOG "$nn,CAPTURED,$a2f,$t2f,$a2t,$polls,$rtt,$pnote"
}

close_hw_target
close_hw_manager
puts "\[repair\] all $NRUNS arms done. VALIDATE EVERY CSV BY STROBE COUNT before use:"
puts "\[repair\]   python vlsi/sca/census_repair_runs.py"

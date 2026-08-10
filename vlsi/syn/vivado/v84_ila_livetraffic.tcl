# =====================================================================
# v84_ila_livetraffic.tcl — the STANDING GOAL: run the board against the live
# gateway on live traffic, end to end, in real time.
#
# THE PRODUCER HALF of the live loop.  The consumer half is
# models/robustness/live_traffic_run.py, which runs CONCURRENTLY in another
# process, tails the timing log this script appends to, and serves every fresh
# capture through the deployed decision path as it lands.
#
# A COPY of v84_ila_repair.tcl with a DIFFERENT OUTDIR and two added columns.
# Read this before changing anything:
#
#   v84_ila_repair.tcl writes reports/repair_runs/ and v84_ila_timed.tcl writes
#   reports/timed_runs/run<NN>.csv + timing.csv.  BOTH ARE TRACKED AND
#   COMMITTED, and vlsi/sca/validate_timed_runs.py --check recomputes
#   timed_runs_validation.json from whatever is in that directory — a committed
#   test runs it in a subprocess.  A single new file under either directory makes
#   committed evidence drift and turns the suite RED.  Hence: NEW DIRECTORY, NEW
#   EVIDENCE FILE, nothing tracked moves.  Do not "fix" this by pointing OUTDIR
#   back.  Captures here are ADDITIONAL and are never pooled with the CANONICAL
#   SIX under factor3_runs/.
#
# WHAT THIS ADDS OVER v84_ila_repair.tcl — exactly two columns, nothing else.
#   `clock milliseconds` in Tcl is ABSOLUTE Unix epoch ms, so logging t_full and
#   t_csv as epochs lets the Python consumer compute a genuine
#   capture -> verdict latency across two processes without a shared clock or an
#   invented offset.  t_full is the moment the ILA buffer went FULL, i.e. the
#   instant the last of the 2048 encryptions was captured; that is the earliest
#   defensible "the traffic existed" timestamp available without re-synthesising
#   a timestamp probe (which is forbidden).  Everything before it is arming and
#   the human press; everything after it is readback and scoring.
#
# WHAT THIS DOES NOT CHANGE.  Same v84_ila.bit, same v84_ila.ltx, same 1 MHz
# JTAG, same CORE_REFRESH_RATE_MS, same pre-press triage, same salvage ladder,
# same UNRELAXED 1024/1024 census bar.  The RTL was NOT re-synthesised.
#
# THE CEILING ON "LIVE", STATED HONESTLY AND UP FRONT.  This board cannot stream.
# v84_fpga_top's campaign FSM ends in `S_DONE: ;` (rtl/top/v84_fpga_top.sv:317) —
# a TERMINAL state with no exit.  One BTNU press therefore buys exactly 2048
# encryptions = 711.6 ms of traffic (QUEUE_VOLUME_RESULT.md §cadence: 8688
# cycles/encryption at 25 MHz), after which the design is inert until the fabric
# is reconfigured.  There is no continuous-traffic mode in this bitstream and
# re-synthesising one is out of scope.
#
# So "live" here means a repeated  arm -> human press -> campaign -> JTAG
# readback -> score  cycle, NOT a wire.  The rate limit is the operator's finger
# and the JTAG link, not the detector: inference is 1.80 ms/window against a
# multi-second cycle.  Anyone quoting a windows/s from this loop must say which
# of those it measures.
#
# THE RTL AND THE BITSTREAM ARE UNTOUCHED — same v84_ila.bit, same v84_ila.ltx,
# same 1 MHz JTAG frequency (which is what makes the readback survive the RO
# EMI), same CORE_REFRESH_RATE_MS 10 (without it STATUS.SAMPLE_COUNT is frozen
# between refreshes and the poll measures the refresh period, not the campaign).
#
# CLOSE-OUT ITEM (4c), 2026-08-07 — THE SALVAGE PATH (CAPTURE_REPAIR_PLAN.md §2.1).
# Item (4b) lost 3 of its 5 press-costing arms to Labtools 27-3176.  When that
# error fires the operator HAS ALREADY PRESSED and the ILA buffer IS ALREADY
# FULL — only the JTAG readback failed.  The old recovery path then ran
# program_hw_devices, which RECONFIGURES THE FABRIC AND DESTROYS THE VERY DATA
# IT WAS TRYING TO READ.  Every corruption therefore threw away a press that had
# already succeeded.
#
# The upload is now retried in escalating stages and the device is NEVER
# reprogrammed until all of them have failed:
#   S1  retry upload_hw_ila_data + write_hw_ila_data x3 with a back-off.  The
#       buffer is still full; the JTAG transaction is what failed.
#   S2  close_hw_target / open_hw_target — reconnect the LINK only — re-acquire
#       the hw_ila handle and retry.  STILL no program_hw_devices.  Closing a
#       JTAG target does not unconfigure the FPGA; the capture buffer is fabric
#       BRAM and survives.
#   S3  same, with PARAM.FREQUENCY_HZ dropped to 500 kHz for the retry only.
#       1 MHz is what makes the readback survive the RO EMI at all, so slower
#       should survive more of it.  This is an INSTRUMENT setting, not a design
#       change; the next arm restores 1 MHz.
#   S4  only now: log CORRUPTED, reprogram, move on.  The arm is genuinely lost.
# A salvaged capture is written to run<NN>.csv exactly like a normal one, logged
# RECOVERED with its stage, and then faces THE SAME UNRELAXED CENSUS.  A
# salvaged readback earns no leniency: if it comes back subtly truncated the
# census must catch it, which is why the bar lives in one place and not here.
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
# Run from vlsi/ (VIVADO'S OWN FLAGS MUST COME BEFORE -tclargs, see below):
#   vivado -mode batch -log x.log -journal x.jou \
#          -source syn/vivado/v84_ila_livetraffic.tcl -tclargs 20 1 1 10 20
#     tclargs: <num_arms> <start_index> <poll 0|1> [refresh_ms] [press_cap]
#
# Start the CONSUMER FIRST so no capture lands unwatched:
#   python models/robustness/live_traffic_run.py --follow
#
# THE PRESS CAP IS THE REAL BUDGET — the operator physically presses BTNU for
# every arm that gets past triage.  The script stops asking when it is reached.
# EARLY STOP IS DELIBERATELY NOT DONE HERE: whether a capture is admissible is
# decided by ONE function (census_repair_runs.py -> admissibility()), and a Tcl
# copy of the 1024/1024 bar would be a second chance to get the bar wrong.  Run
# in small batches and census between them instead.
#
# Output: reports/live_traffic_runs/run<NN>.csv  + .../timing.csv
#         reports/live_traffic_runs/fill<NN>.csv + .../recovery.csv
# =====================================================================
set BIT "syn/vivado/v84_ila.bit"
set LTX "syn/vivado/v84_ila.ltx"

# THE ONE LINE THAT MATTERS.  Not reports/timed_runs, not reports/repair_runs,
# and never reports/factor3_runs (the CANONICAL SIX).  See the header.
#
# P2, 2026-08-10: OUTDIR is now the SIXTH -tclargs parameter, defaulting to the
# value below so an invocation without it is byte-identical to every previous
# one.  P2's FP campaign writes reports/p2_fp_runs/ instead, for the reason the
# header gives: vlsi/reports/live_traffic_runs/ is TRACKED (52 files) and is
# globbed by models/robustness/margin_window_pairing.py:105 and
# dashboard_payload_probe.py:292, while tests/unit/test_live_gaps_closure.py:141
# pins n_windows == 775.  A hundred new CSVs in there leaves two pieces of
# committed evidence one re-run away from changing.  `file mkdir` therefore
# moved BELOW the argument parsing — it used to run before it.
set OUTDIR "reports/live_traffic_runs"

set NRUNS   12
set START   1
set POLL    1
set REFRESH 10
# Item (4c) budget: 20 arms AND 12 presses, whichever comes first
# (CAPTURE_REPAIR_PLAN.md §3).  ARMCAP is per invocation; the campaign total is
# tracked in the arm log, which is append-only and never rewritten.
set ARMCAP    20
set PRESSCAP  12
if {[llength $argv] >= 1} { set NRUNS    [lindex $argv 0] }
if {[llength $argv] >= 2} { set START    [lindex $argv 1] }
if {[llength $argv] >= 3} { set POLL     [lindex $argv 2] }
if {[llength $argv] >= 4} { set REFRESH  [lindex $argv 3] }
if {[llength $argv] >= 5} { set PRESSCAP [lindex $argv 4] }
if {[llength $argv] >= 6} { set OUTDIR   [lindex $argv 5] }
# P2, 2026-08-10: ARMCAP is the SEVENTH parameter, still defaulting to item
# (4c)'s 20.  P2's campaign is ~400 arms (100 captures at the measured ~4
# arms/good), so a hard 20-arm clamp would force 20 separate `vivado -mode
# batch` starts.  The cap is a budget, not a measurement bar — raising it for a
# campaign that has authorised the arms changes no number.  Default unchanged,
# so every existing invocation is byte-identical.
if {[llength $argv] >= 7} { set ARMCAP   [lindex $argv 6] }
file mkdir $OUTDIR
puts "\[block\] OUTDIR = $OUTDIR   ARMCAP = $ARMCAP"
# MEASURED THE HARD WAY 2026-08-07: `-log`/`-journal` placed AFTER `-tclargs` are
# swallowed into argv, so REFRESH silently became "-log", set_property
# CORE_REFRESH_RATE_MS failed into its catch, and the run would have proceeded
# with the FROZEN SAMPLE_COUNT this script exists to avoid. Vivado's own flags
# must come BEFORE -tclargs. Refuse the run rather than degrade it quietly.
foreach {vn vv} [list NRUNS $NRUNS START $START POLL $POLL REFRESH $REFRESH \
                      PRESSCAP $PRESSCAP ARMCAP $ARMCAP] {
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
# THE CONSUMER TAILS THIS FILE, and it is the handshake between the two
# processes: a row is appended only AFTER write_hw_ila_data has closed the CSV,
# so a row's existence proves its capture is complete on disk.  That is why the
# consumer keys on this log and not on a directory listing — a half-written CSV
# spotted by a glob is the obvious race, and this avoids it entirely.
#
# t_full_epoch_ms / t_csv_epoch_ms are ABSOLUTE Unix epoch ms (Tcl's `clock
# milliseconds`), inserted BEFORE the free-text note so the note stays the last
# field.  They are the only addition over v84_ila_repair.tcl's log.  Rows that
# never reached a readback carry -1 in both, exactly as the other timing columns
# already do.
if {![file exists $LOG]} {
    set fh [open $LOG w]
    puts $fh "run,outcome,arm_to_full_ms,trig_to_full_ms,arm_to_trig_ms,polls,poll_rtt_ms,t_full_epoch_ms,t_csv_epoch_ms,note"
    close $fh
}
proc logrow {log row} {
    set fh [open $log a]
    puts $fh $row
    close $fh
}

# ---------------------------------------------------------------------------
# G3 — DISJOINT BLOCK INDEX.  Live-traffic hazard, 2026-08-09.
#
# Blocks 1 and 2 of the standing-goal campaign BOTH started at index 1, so
# timing.csv ended up with 40 rows over run numbers 1-20 with duplicates, while
# the consumer's `seen` set is keyed on the run number and run<NN>.csv is
# written by name.  That run audited clean (25 good arms, 25 distinct numbers,
# 25 CSVs, 25 JSONL rows) — but it was LUCK: two good arms landing on the same
# number would have silently overwritten a capture and hidden a window from the
# consumer, and neither process would have said a word.
#
# So the block refuses to start on a used index and advances past the highest
# one already logged.  Auto-advance rather than abort: the operator is at the
# board with the budget already agreed, and the correct index is arithmetic.
set FIRSTFREE $START
if {[file exists $LOG]} {
    set fh [open $LOG r]
    set body [read $fh]
    close $fh
    set used {}
    foreach line [split $body "\n"] {
        set line [string trim $line]
        if {$line eq "" || [string match "run,*" $line]} { continue }
        set n [lindex [split $line ","] 0]
        # NORMALISE, and this is the whole trap: the run column is ZERO-PADDED
        # ("06"), while $idx below is a computed integer ("6").  A string
        # compare would miss every collision on runs 1-9 — which is exactly the
        # range blocks 1 and 2 collided on — and `string is integer` additionally
        # rejects "08"/"09" as bad octal, dropping them from the list outright.
        # `scan %d` takes the leading decimal digits and sidesteps both.
        if {[scan $n %d v] == 1} { lappend used $v }
    }
    if {[llength $used] > 0} {
        set maxused 0
        foreach n $used { if {$n > $maxused} { set maxused $n } }
        set clash {}
        for {set i 0} {$i < $NRUNS} {incr i} {
            set idx [expr {$START + $i}]
            if {[lsearch -exact $used $idx] >= 0} { lappend clash $idx }
        }
        if {[llength $clash] > 0} {
            set FIRSTFREE [expr {$maxused + 1}]
            puts "\[block\] START $START collides with run numbers already in\
                  timing.csv ($clash)."
            puts "\[block\] a duplicate run number silently OVERWRITES\
                  run<NN>.csv and hides the capture from the consumer's `seen`\
                  set — advancing START $START -> $FIRSTFREE"
            set START $FIRSTFREE
        }
    }
}

# Item (4c) §2.1.  EVERY recovery attempt and its outcome is logged, including
# the ones that failed — gate C2.  Separate file so the arm log keeps one row
# per arm and stays readable by the census.
set RECLOG "$OUTDIR/recovery.csv"
if {![file exists $RECLOG]} {
    set fh [open $RECLOG w]
    puts $fh "run,stage,attempt,elapsed_ms,result,detail"
    close $fh
}
proc recrow {run stage attempt ms result detail} {
    logrow $::RECLOG "$run,$stage,$attempt,$ms,$result,[string map [list , {;} \n { } \r {}] $detail]"
}

# One upload attempt.  Returns "" on success, the Vivado error otherwise.
# NOTE what is NOT here: no reset_hw_ila, no run_hw_ila, no program_hw_devices.
# All three would clear the buffer we are trying to read.
proc try_upload {ila csv} {
    if {[catch {
        upload_hw_ila_data $ila
        write_hw_ila_data -csv_file $csv -force [current_hw_ila_data]
    } e]} { return $e }
    return ""
}

# Reconnect the JTAG LINK at $freq without touching the configuration.
# close_hw_target does not unconfigure the FPGA — the bitstream stays loaded and
# the ILA capture buffer, which lives in fabric BRAM, stays full.  Returns 1 if
# the link came back.
proc relink {freq} {
    catch { close_hw_target }
    catch { set_property PARAM.FREQUENCY_HZ $freq [current_hw_target] }
    if {![catch { open_hw_target }]} { return 1 }
    # The link may be dead at the manager level.  Rebuild it — still WITHOUT
    # programming anything.
    catch { close_hw_manager }
    catch { open_hw_manager }
    catch { connect_hw_server -allow_non_jtag }
    set tgts {}
    for {set try 1} {$try <= 5} {incr try} {
        catch { set tgts [get_hw_targets] }
        if {[llength $tgts] > 0} { break }
        after 3000
    }
    if {[llength $tgts] == 0} { return 0 }
    current_hw_target [lindex $tgts 0]
    catch { set_property PARAM.FREQUENCY_HZ $freq [current_hw_target] }
    if {[catch { open_hw_target }]} { return 0 }
    return 1
}

# Re-acquire the device and hw_ila handles after a relink.  refresh_hw_device
# READS device status; program_hw_devices CONFIGURES THE FABRIC.  Only the first
# is safe here, and -update_hw_probes false keeps the probe set we already have.
proc reacquire_ila {devName} {
    upvar 1 $devName dev
    set dev [lindex [get_hw_devices xc7a*] 0]
    current_hw_device $dev
    catch { set_property PROBES.FILE      $::LTX $dev }
    catch { set_property FULL_PROBES.FILE $::LTX $dev }
    catch { refresh_hw_device -update_hw_probes false $dev }
    return [lindex [get_hw_ilas -of_objects $dev] 0]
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

# Presses spent in THIS invocation.  The operator's time is the real budget
# (CAPTURE_REPAIR_PLAN.md §3); arms that die at triage cost none.
set PRESSES 0
# Set when stage S3 has dropped the link to 500 kHz, so the next arm restores
# the documented 1 MHz before it captures anything.
set JTAGLOW 0

for {set i 0} {$i < $NRUNS} {incr i} {
    set idx [expr {$START + $i}]
    set nn  [format "%02d" $idx]
    set CSV "$OUTDIR/run$nn.csv"

    if {$PRESSES >= $PRESSCAP} {
        puts "\n\[repair\] PRESS BUDGET EXHAUSTED ($PRESSES/$PRESSCAP). Stopping"
        puts "\[repair\] rather than asking the operator for more presses."
        flush stdout
        break
    }

    if {$JTAGLOW} {
        puts "\[repair\] restoring JTAG to 1 MHz after a 500 kHz salvage"
        flush stdout
        if {![relink 1000000]} {
            puts "\[repair\] link did not come back at 1 MHz; stopping"
            exit 1
        }
        set JTAGLOW 0
        # The relink invalidated the device handle and its file properties.
        set dev [lindex [get_hw_devices xc7a*] 0]
        current_hw_device $dev
        set_property PROGRAM.FILE      $BIT $dev
        set_property PROBES.FILE       $LTX $dev
        set_property FULL_PROBES.FILE  $LTX $dev
    }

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
            logrow $LOG "$nn,WEDGED,-1,-1,-1,2,-1,-1,-1,FULL persisted after settled re-read; readback wedged; no press requested; not uploaded"
        } elseif {$sc0 > 0} {
            set skip 1
            puts "\[repair\] arm $nn PRE-TRIGGERED — count=$sc0 before any press."
            puts "\[repair\] The trigger-position null already holds a buffer slot, so"
            puts "\[repair\] this arm can only ever fill 2047 strobes (1024/1023)."
            puts "\[repair\] DO NOT PRESS.  Skipping an arm that is already inadmissible."
            flush stdout
            logrow $LOG "$nn,PRE-TRIGGERED,-1,-1,-1,2,-1,-1,-1,sample_count=$sc0 at arming; trigger-position null holds a slot so the capture can only reach 2047 strobes (1024/1023); no press requested; bar NOT relaxed"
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
    incr PRESSES
    puts ">>> ARM $nn : PRESS BTNU NOW <<<   (press $PRESSES of $PRESSCAP)"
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

    # ---------------------------------------------------------------------- #
    # READBACK, WITH THE ITEM-(4c) SALVAGE LADDER.                            #
    #                                                                         #
    # The fast 16x 3-stage rings intermittently inject EMI into the capture   #
    # clock -> corrupted JTAG readback (Labtools 27-3176, 3 of 5 press-       #
    # costing arms in item 4b).  THE PRESS HAS ALREADY HAPPENED AND THE       #
    # BUFFER IS ALREADY FULL when this fires: only the JTAG transaction       #
    # failed.  So retry, then reconnect the link, then slow the link — and    #
    # reprogram ONLY when every one of those has failed, because programming  #
    # destroys the data.  Every attempt is logged, successes and failures     #
    # alike.                                                                  #
    # ---------------------------------------------------------------------- #
    set t_sal [clock milliseconds]
    # wait_on_hw_ila is only a status wait.  If it errors that is not evidence
    # the buffer is unreadable, so it is caught SEPARATELY and the upload is
    # still attempted.
    if {[catch { wait_on_hw_ila -timeout 300 $ila } wmsg]} {
        puts "\[repair\] arm $nn wait_on_hw_ila failed (trying the upload anyway): $wmsg"
        flush stdout
        recrow $nn S0-wait 1 [expr {[clock milliseconds] - $t_sal}] FAIL $wmsg
    }

    set emsg [try_upload $ila $CSV]
    set stage "direct"
    if {$emsg ne ""} {
        puts "\[repair\] arm $nn readback failed: $emsg"
        puts "\[repair\] SALVAGING — the buffer is still full; NOT reprogramming yet."
        flush stdout
        recrow $nn S0-direct 1 [expr {[clock milliseconds] - $t_sal}] FAIL $emsg

        # S1 — retry in place.  The handle and the link are probably fine.
        foreach backoff {500 1500 3000} {
            if {$emsg eq ""} { break }
            after $backoff
            set a [expr {[lsearch {500 1500 3000} $backoff] + 1}]
            puts "\[repair\] arm $nn S1 retry $a/3 (after ${backoff} ms)"
            flush stdout
            set emsg [try_upload $ila $CSV]
            recrow $nn S1-retry $a [expr {[clock milliseconds] - $t_sal}] \
                   [expr {$emsg eq "" ? "OK" : "FAIL"}] \
                   [expr {$emsg eq "" ? "upload succeeded on retry" : $emsg}]
            if {$emsg eq ""} { set stage "S1-retry" }
        }

        # S2 — reconnect the LINK at 1 MHz.  Still no program_hw_devices.
        for {set a 1} {$a <= 2 && $emsg ne ""} {incr a} {
            puts "\[repair\] arm $nn S2 relink $a/2 at 1 MHz (no reprogram)"
            flush stdout
            if {![relink 1000000]} {
                recrow $nn S2-relink $a [expr {[clock milliseconds] - $t_sal}] \
                       FAIL "link did not come back"
                break
            }
            set ila [reacquire_ila dev]
            if {$ila eq ""} {
                recrow $nn S2-relink $a [expr {[clock milliseconds] - $t_sal}] \
                       FAIL "no hw_ila after relink"
                continue
            }
            set emsg [try_upload $ila $CSV]
            recrow $nn S2-relink $a [expr {[clock milliseconds] - $t_sal}] \
                   [expr {$emsg eq "" ? "OK" : "FAIL"}] \
                   [expr {$emsg eq "" ? "upload succeeded after relink" : $emsg}]
            if {$emsg eq ""} { set stage "S2-relink" }
        }

        # S3 — same, at 500 kHz.  INSTRUMENT setting only; restored next arm.
        for {set a 1} {$a <= 2 && $emsg ne ""} {incr a} {
            puts "\[repair\] arm $nn S3 relink $a/2 at 500 kHz (no reprogram)"
            flush stdout
            if {![relink 500000]} {
                recrow $nn S3-slowjtag $a [expr {[clock milliseconds] - $t_sal}] \
                       FAIL "link did not come back at 500 kHz"
                break
            }
            set JTAGLOW 1
            set ila [reacquire_ila dev]
            if {$ila eq ""} {
                recrow $nn S3-slowjtag $a [expr {[clock milliseconds] - $t_sal}] \
                       FAIL "no hw_ila after 500 kHz relink"
                continue
            }
            set emsg [try_upload $ila $CSV]
            recrow $nn S3-slowjtag $a [expr {[clock milliseconds] - $t_sal}] \
                   [expr {$emsg eq "" ? "OK" : "FAIL"}] \
                   [expr {$emsg eq "" ? "upload succeeded at 500 kHz" : $emsg}]
            if {$emsg eq ""} { set stage "S3-slowjtag" }
        }
    }

    # S4 — genuinely lost.  Only NOW is it safe to reprogram.
    if {$emsg ne ""} {
        set t_end [clock milliseconds]
        recrow $nn S4-giveup 1 [expr {$t_end - $t_sal}] FAIL \
               "every salvage stage failed; reprogramming and moving on"
        puts "\[repair\] arm $nn CORRUPTED — salvage exhausted: $emsg"
        flush stdout
        # flatten commas AND newlines: a multi-line Vivado error would otherwise
        # split into bogus extra CSV rows
        logrow $LOG "$nn,CORRUPTED,[expr {$t_end - $t_arm}],-1,-1,$polls,$rtt,-1,-1,[string map [list , {;} \n { } \r {}] $emsg]"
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
    if {$stage eq "direct"} {
        logrow $LOG "$nn,CAPTURED,$a2f,$t2f,$a2t,$polls,$rtt,$t_full,$t_end,$pnote"
    } else {
        # RECOVERED is a separate outcome from CAPTURED so that the census can
        # count it separately and gate C4 can compare the two populations.  It
        # is NOT a weaker kind of admissible: the capture goes through exactly
        # the same unrelaxed census as every other CSV in this directory.
        recrow $nn RESULT 1 [expr {$t_end - $t_sal}] OK "salvaged via $stage; faces the same census"
        puts "\[repair\] arm $nn RECOVERED via $stage — a press that item (4b) would have thrown away."
        flush stdout
        logrow $LOG "$nn,RECOVERED,$a2f,$t2f,$a2t,$polls,$rtt,$t_full,$t_end,salvaged via $stage; $pnote"
    }
}

close_hw_target
close_hw_manager
puts "\[live\] all $NRUNS arms done. VALIDATE EVERY CSV BY STROBE COUNT before use."
puts "\[live\] PASS --out OR YOU OVERWRITE COMMITTED EVIDENCE: census_repair_runs.py"
puts "\[live\] defaults --out to vlsi/reports/repair_runs_census.json, which is tracked."
puts "\[live\]   python vlsi/sca/census_repair_runs.py \\"
puts "\[live\]     --dir vlsi/reports/live_traffic_runs \\"
puts "\[live\]     --out vlsi/reports/live_traffic_census.json"
puts "\[live\] the consumer scores only what the census admits; it does not relax the bar."

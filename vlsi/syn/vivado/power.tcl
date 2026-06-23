# =====================================================================
# power.tcl — Phase V8.1 switching-activity power of ONE AES-256 core.
#
# Invoked once per core (out-of-context synthesis + report_power), because
# re-synthesising a second core after close_design in the same Vivado session
# trips a path-with-spaces bug ([Common 17-1257] Failed to create directory).
# Running one core per process keeps every core the always-working "first
# core".  power_merge.py then combines the two per-core JSONs into
# reports/power_compare.json.
#
#   vivado -mode batch -source syn/vivado/power.tcl -tclargs <unmasked|masked>
#
# For each core we apply the SAME AES working-register switching activity
# measured by the RT-faithful model (reports/saif/activity.json) under the V7
# operating clock, so the dynamic-power delta between cores is the masking
# logic cost, not an unfair stimulus.
#
# METHOD NOTE (honest): switching-activity-INFORMED vectorless estimate.  A SAIF
# from a gate-level xsim run is the textbook input, but this Vivado install's
# xsim simulation kernel does not build on the host (even a trivial module fails
# to compile the sim bridge), so activity comes from the model whose ciphertext
# is bit-exact with the NIST KAT the RTL passes.
#
# Produces: reports/power_<tag>.json {core, dynamic_mw, total_mw, static_mw}
#           reports/power_<tag>.rpt
# =====================================================================
if {$argc < 1} { puts "ERROR: usage: power.tcl <unmasked|masked>"; exit 1 }
set TAG [lindex $argv 0]

set PART   "xc7a100t-1csg324"
set RTL    "rtl"
set RPT    "reports"
set ACT    "$RPT/saif/activity.json"
set PERIOD 35.84    ;# V7 Fmax period (27.9 MHz); MUST set a clock or power explodes
file mkdir $RPT

if {$TAG eq "unmasked"} {
    set CORE aes256_core;   set SRC "$RTL/crypto/aes256_core.sv"
} elseif {$TAG eq "masked"} {
    set CORE aes256_masked; set SRC "$RTL/crypto/aes256_masked.sv"
} else {
    puts "ERROR: unknown core tag '$TAG'"; exit 1
}

proc jnum {txt key def} {
    if {[regexp "\"$key\"\\s*:\\s*(\[0-9.\]+)" $txt -> v]} { return $v }
    return $def
}
set tr 50.0; set sp 0.5
if {[file exists $ACT]} {
    set af [open $ACT r]; set atxt [read $af]; close $af
    set tr [jnum $atxt vivado_toggle_rate_pct 50.0]
    set sp [jnum $atxt vivado_static_probability 0.5]
}
puts "\[power.tcl\] core=$CORE  toggle_rate=${tr}%  static_probability=$sp  Tclk=${PERIOD}ns"

read_verilog -sv [list "$RTL/security_pkg.sv" "$RTL/crypto/aes_pkg.sv" $SRC]
# -flatten_hierarchy none + RuntimeOptimized keeps the masked core's huge
# table-recompute S-box cone from blowing synth runtime past the verify
# timeout.  SAME settings for both cores => the power comparison stays fair.
synth_design -top $CORE -part $PART -include_dirs $RTL \
             -flatten_hierarchy none -directive RuntimeOptimized \
             -mode out_of_context
catch {create_clock -name clk -period $PERIOD [get_ports clk]}
catch {set_switching_activity -static_probability $sp -toggle_rate $tr [all_inputs]}
catch {set_switching_activity -static_probability $sp -toggle_rate $tr [all_registers]}

report_power -file "$RPT/power_${TAG}.rpt"
set ptxt [report_power -return_string]
proc grab {pat str def} { if {[regexp $pat $str -> v]} { return $v }; return $def }
set dyn   [grab {Dynamic \(W\)\s*\|\s*([\d.]+)}            $ptxt 0]
set tot   [grab {Total On-Chip Power \(W\)\s*\|\s*([\d.]+)} $ptxt 0]
set stat  [grab {Device Static \(W\)\s*\|\s*([\d.]+)}      $ptxt 0]

set fp [open "$RPT/power_${TAG}.json" w]
puts $fp "{"
puts $fp "  \"core\": \"$CORE\","
puts $fp "  \"tag\": \"$TAG\","
puts $fp "  \"part\": \"$PART\","
puts $fp "  \"clock_ns\": $PERIOD,"
puts $fp "  \"toggle_rate_pct\": $tr,"
puts $fp "  \"static_probability\": $sp,"
puts $fp "  \"dynamic_mw\": [format %.3f [expr {$dyn * 1000.0}]],"
puts $fp "  \"total_mw\": [format %.3f [expr {$tot * 1000.0}]],"
puts $fp "  \"static_mw\": [format %.3f [expr {$stat * 1000.0}]]"
puts $fp "}"
close $fp
puts "\[power.tcl\] $CORE dynamic = [expr {$dyn*1000.0}] mW  -> $RPT/power_${TAG}.json"

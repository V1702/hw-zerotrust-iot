# =====================================================================
# v84_ila_impl.tcl — implement v84_fpga_top with an on-chip ILA so the
# per-encryption power-proxy samples can be read back over JTAG (the UART
# link is dead on the host FTDI).  Produces v84_ila.bit + v84_ila.ltx.
#
# Captured signals (clk_25m domain):
#   dbg_sample[15:0] dbg_phase dbg_group dbg_ctxor[7:0] dbg_strobe
# Storage qualification + trigger on dbg_strobe=1 -> 1 stored word per
# encryption.  Depth 2048 = exactly the 2048-encryption campaign.
#
# Run from vlsi/:  vivado -mode batch -source syn/vivado/v84_ila_impl.tcl
# =====================================================================
set TOP    "v84_fpga_top"
set INDCP  "syn/vivado/v84_post_synth.dcp"
set BIT    "syn/vivado/v84_ila.bit"
set LTX    "syn/vivado/v84_ila.ltx"
set DEPTH  2048

if {![file exists $INDCP]} {
    puts "ERROR missing $INDCP — run v84_synth.tcl first."
    exit 1
}
open_checkpoint $INDCP
opt_design

# ---- create the ILA debug core --------------------------------------
create_debug_core u_ila ila
set_property C_DATA_DEPTH        $DEPTH [get_debug_cores u_ila]
set_property C_TRIGIN_EN         false  [get_debug_cores u_ila]
set_property C_TRIGOUT_EN        false  [get_debug_cores u_ila]
set_property C_ADV_TRIGGER       false  [get_debug_cores u_ila]
set_property C_INPUT_PIPE_STAGES 0      [get_debug_cores u_ila]
set_property C_EN_STRG_QUAL      true   [get_debug_cores u_ila]
set_property ALL_PROBE_SAME_MU   true   [get_debug_cores u_ila]
set_property ALL_PROBE_SAME_MU_CNT 2    [get_debug_cores u_ila]

# clock = clk_25m (BUFG output net), robustly via the BUFG output pin
set clknet [get_nets -of_objects [get_pins u_bufg/O]]
set_property port_width 1 [get_debug_ports u_ila/clk]
connect_debug_port u_ila/clk $clknet

# probe0 : dbg_sample[15:0]  (data+trigger)
set_property port_width 16 [get_debug_ports u_ila/probe0]
set_property PROBE_TYPE DATA_AND_TRIGGER [get_debug_ports u_ila/probe0]
connect_debug_port u_ila/probe0 [get_nets [list \
    {dbg_sample[0]} {dbg_sample[1]} {dbg_sample[2]}  {dbg_sample[3]} \
    {dbg_sample[4]} {dbg_sample[5]} {dbg_sample[6]}  {dbg_sample[7]} \
    {dbg_sample[8]} {dbg_sample[9]} {dbg_sample[10]} {dbg_sample[11]} \
    {dbg_sample[12]} {dbg_sample[13]} {dbg_sample[14]} {dbg_sample[15]}]]

# probe1 : dbg_phase
create_debug_port u_ila probe
set_property port_width 1 [get_debug_ports u_ila/probe1]
set_property PROBE_TYPE DATA_AND_TRIGGER [get_debug_ports u_ila/probe1]
connect_debug_port u_ila/probe1 [get_nets [list dbg_phase]]

# probe2 : dbg_group
create_debug_port u_ila probe
set_property port_width 1 [get_debug_ports u_ila/probe2]
set_property PROBE_TYPE DATA_AND_TRIGGER [get_debug_ports u_ila/probe2]
connect_debug_port u_ila/probe2 [get_nets [list dbg_group]]

# probe3 : dbg_ctxor[7:0]
create_debug_port u_ila probe
set_property port_width 8 [get_debug_ports u_ila/probe3]
set_property PROBE_TYPE DATA_AND_TRIGGER [get_debug_ports u_ila/probe3]
connect_debug_port u_ila/probe3 [get_nets [list \
    {dbg_ctxor[0]} {dbg_ctxor[1]} {dbg_ctxor[2]} {dbg_ctxor[3]} \
    {dbg_ctxor[4]} {dbg_ctxor[5]} {dbg_ctxor[6]} {dbg_ctxor[7]}]]

# probe4 : dbg_strobe  (the storage-qualification / trigger signal)
create_debug_port u_ila probe
set_property port_width 1 [get_debug_ports u_ila/probe4]
set_property PROBE_TYPE DATA_AND_TRIGGER [get_debug_ports u_ila/probe4]
connect_debug_port u_ila/probe4 [get_nets [list dbg_strobe]]

# Tell the debug hub its real clock rate (clk_25m = 25 MHz) and disable the
# internal clock divider, so JTAG readback timing is correct.  A wrong default
# here corrupts the ILA waveform readback ("No trigger mark / data corrupted").
if {[llength [get_debug_cores -quiet dbg_hub]]} {
    set_property C_CLK_INPUT_FREQ_HZ 25000000 [get_debug_cores dbg_hub]
    set_property C_ENABLE_CLK_DIVIDER false   [get_debug_cores dbg_hub]
}

implement_debug_core

# ---- place & route ---------------------------------------------------
place_design
route_design
report_timing_summary -file "reports/v84_ila_timing.rpt" -max_paths 10
set wns [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]
puts "\[v84_ila\] WNS = $wns ns"

write_debug_probes -force $LTX
write_bitstream -force -file $BIT
source [file join [file dirname [file normalize [info script]]] ../zt_provenance.tcl]
zt_write_provenance $BIT
puts "\[v84_ila\] bitstream -> $BIT"
puts "\[v84_ila\] probes    -> $LTX"

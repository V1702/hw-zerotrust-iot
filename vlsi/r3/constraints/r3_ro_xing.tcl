# r3_ro_xing.tcl -- RO counter clocks + EVERY ring<->clk crossing (read_xdc -unmanaged: Tcl loops).
#
# Each ring's counter driver (the last ripple divider FF) gets its own clock. It is a PRIMARY clock
# (create_clock), not a generated one: the ring is a combinational loop with no master clock to
# derive from. 5.000 ns is faster than any measured counter clock (R3 ~15.5 ns; v84's collapsed
# 1-LUT ring ~5.4 ns), so the ring-domain logic (counter, request synchroniser, snapshot) is timed
# conservatively.
#
# Crossings are bounded with set_max_delay -datapath_only and, for every multi-bit bus,
# set_bus_skew. NO set_clock_groups -asynchronous and NO set_false_path on any of them: either
# would override both (build_r3.tcl reports ignored exceptions and fails the build json check).
proc r3x_cells {pattern} {
    set c [get_cells -quiet $pattern]
    if {[llength $c] == 0} { error "r3_ro_xing: no cells match $pattern" }
    return $c
}
set r3x_srd [r3x_cells {u_core/u_sens/srd_reg[*]}]
set r3x_req [r3x_cells {u_core/u_sens/snap_req_reg}]
set r3x_gate [r3x_cells {u_core/cnt_gate_reg}]
# C-08 (b): index 16 is the reference ring, alone in its own bank u_core/u_ref (g_ring[0]). It
# shares snap_req, the count gate and the srd capture with the sensing rings, so it gets exactly the
# same five crossings and bounds. Its static path (after g_s1/g_s2) also feeds the per-programming
# nonce LFSR in the clk domain: no further crossing.
for {set i 0} {$i < 17} {incr i} {
    if {$i < 16} { set r "u_core/u_ro/g_ring\[$i\]" } else { set r "u_core/u_ref/g_ring\[0\]" }
    create_clock -name ro_div$i -period 5.000 [get_pins "${r}.g_pre\[2\].ripple_reg\[2\]/Q"]
    set bin  [r3x_cells "${r}.bin_cnt_reg\[*\]"]
    set gs1  [r3x_cells "${r}.g_s1_reg\[*\]"]
    set snp  [r3x_cells "${r}.snap_r_reg\[*\]"]
    # ring -> clk: static read path. bin_cnt crosses as BINARY (the Gray encode is after the
    # crossing, in the clk domain), so this is NOT a Gray-bus bound: it is correct only because
    # the bus is read with the rings stopped and >= SETTLE clks settled (sensor_r3 PUF mode).
    # A running read of `cnt` would tear whatever this skew is. 5.000 bounds a static read
    # (2.000 failed by up to 0.388 ns in prod).
    set_max_delay -datapath_only 5.000 -from $bin -to $gs1
    set_bus_skew -from $bin -to $gs1 5.000
    # ring -> clk: snapshot bus (read >= 2 clks after the ack, so 20 ns has margin)
    set_max_delay -datapath_only 20.000 -from $snp -to $r3x_srd
    set_bus_skew -from $snp -to $r3x_srd 5.000
    # ring -> clk: ack toggle;  clk -> ring: request toggle (single bits, 2-FF synchronised)
    set_max_delay -datapath_only 5.000 -from [r3x_cells "${r}.rq_h_reg"] -to [r3x_cells "${r}.ak_reg\[0\]"]
    set_max_delay -datapath_only 5.000 -from $r3x_req -to [r3x_cells "${r}.rq_reg\[0\]"]
    # clk -> ring: the A-R3-3 count gate (single bit, 2-FF synchronised, same bound as the request)
    set_max_delay -datapath_only 5.000 -from $r3x_gate -to [r3x_cells "${r}.cq_reg\[0\]"]
}
# Anything else between the domains (async reset release into the ring domain, while the rings
# are stopped): bounded, never cut. The per-path constraints above are more specific and win.
set_max_delay -datapath_only 20.000 -from [get_clocks clk_25m] -to [get_clocks ro_div*]
set_max_delay -datapath_only 20.000 -from [get_clocks ro_div*] -to [get_clocks clk_25m]

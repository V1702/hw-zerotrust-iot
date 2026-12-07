# r3.xdc — R3 extra constraints (read AFTER vlsi/hostlink/constraints/hl_nexys_a7.xdc).
# 25 MHz core clock: div_cnt[1] through BUFG, exactly as hl_cap.xdc / nexys_a7_v84.xdc.
create_generated_clock -name clk_25m -source [get_ports clk_100m] -divide_by 4 [get_pins u_bufg/O]
set_clock_uncertainty 0.200 [get_clocks clk_25m]

# axil_cdc_r3: toggle handshakes (3-FF synchronised) and payloads frozen for >= 3 destination
# cycles before their toggle is seen, in both directions.
set_max_delay -datapath_only -from [get_clocks clk_25m]  -to [get_clocks clk_100m] 10.000
set_max_delay -datapath_only -from [get_clocks clk_100m] -to [get_clocks clk_25m]  10.000

# LD3 = ALARM / REVOKED
set_property -dict { PACKAGE_PIN N14 IOSTANDARD LVCMOS33 } [get_ports {led[3]}]
set_false_path -to [get_ports {led[3]}]

# Ring oscillators (sensor/PUF bank and the co-tenant waster): intentional combinational
# loops. Their divided counter clocks and every ring<->clk crossing are constrained in
# r3_ro_xing.tcl (sourced by build_r3.tcl: max_delay -datapath_only + bus_skew, never cut).
set_property ALLOW_COMBINATORIAL_LOOPS TRUE [get_nets -hier -filter {NAME =~ *g_ring*ring*}]
set_property ALLOW_COMBINATORIAL_LOOPS TRUE [get_nets -hier -filter {NAME =~ *g_w*r*}]

# PUF identity across bitstreams: ro_bank_r3 is synthesized as its own hierarchy, so its ring
# netlist depends only on its own (identical) parameters. Flattened, the enable gate merged with
# variant-dependent u_sens logic and the 3-stage ring collapsed to 2 LUTs in prod/enrol but kept
# a third cell in keyleak (different ring structure = different frequency, no lock can fix it).
set_property KEEP_HIERARCHY TRUE [get_cells u_core/u_ro]
# C-08 (b): the reference ring is its own one-ring bank, so u_ro (and the PUF placement locked in
# r3_ro_loc.xdc / r3_ro_loop.tcl) is unchanged. Its placement (own Pblock next to the sensing rings)
# is NOT decided here: L-06. C-08 (a): the XADC DRP runs on clk_25m (DCLK): no new crossing.
set_property KEEP_HIERARCHY TRUE [get_cells u_core/u_ref]

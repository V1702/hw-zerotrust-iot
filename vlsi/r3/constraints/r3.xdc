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
# loops; their divided clocks are asynchronous to everything and only cross as Gray code.
set_property ALLOW_COMBINATORIAL_LOOPS TRUE [get_nets -hier -filter {NAME =~ *g_ring*ring*}]
set_property ALLOW_COMBINATORIAL_LOOPS TRUE [get_nets -hier -filter {NAME =~ *g_w*r*}]

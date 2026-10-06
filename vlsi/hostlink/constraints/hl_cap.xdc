# hl_cap.xdc — extra constraints for hl_cap_top (= hl_emi.xdc + the capture crossings) (read AFTER hl_nexys_a7.xdc).
# 25 MHz aggressor clock: div_cnt[1] through BUFG, as nexys_a7_v84.xdc declares it.
create_generated_clock -name clk_25m -source [get_ports clk_100m] -divide_by 4 [get_pins u_bufg/O]
set_clock_uncertainty 0.200 [get_clocks clk_25m]

# 25 -> 100 MHz status crossing: Gray-coded counter + diagnostic word, 2-FF synchronised.
set_max_delay -datapath_only -from [get_clocks clk_25m] -to [get_clocks clk_100m] 10.000

# LD3 = AES alive (enc_count bit 20 toggles about every 1.5 s of encryptions)
set_property -dict { PACKAGE_PIN N14 IOSTANDARD LVCMOS33 } [get_ports {led[3]}]
set_false_path -to [get_ports {led[3]}]

# 100 -> 25 MHz arm toggle (3-FF synchronised) and the dual-clock capture BRAM: the host
# reads the BRAM only after `done` latched, i.e. after the last 25 MHz write.
set_max_delay -datapath_only -from [get_clocks clk_100m] -to [get_clocks clk_25m] 10.000

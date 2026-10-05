# hl_nexys_a7.xdc — host link on the Nexys A7-50T (xc7a50t-1csg324).
#
# UART pins checked 2026-10-05 against Digilent's master XDC
# (digilent-xdc/Nexys-A7-50T-Master.xdc):
#   C4 = UART_TXD_IN  (Sch=uart_txd_in)  -> FPGA INPUT,  data from the host
#   D4 = UART_RXD_OUT (Sch=uart_rxd_out) -> FPGA OUTPUT, data to the host
# The names are from the FTDI's point of view. NOTE: every older UART XDC in this repo
# (uart_loopback.xdc, uart_hb.xdc, nexys_a7_v84.xdc) has these two SWAPPED, which is a
# sufficient explanation for the "UART is dead on this host" note in ENG_NOTES.md.

set_property -dict { PACKAGE_PIN E3  IOSTANDARD LVCMOS33 } [get_ports clk_100m]
create_clock -name clk_100m -period 10.000 -waveform {0 5} [get_ports clk_100m]

set_property -dict { PACKAGE_PIN C12 IOSTANDARD LVCMOS33 } [get_ports btn_rstn]
set_false_path -from [get_ports btn_rstn]

set_property -dict { PACKAGE_PIN C4  IOSTANDARD LVCMOS33 } [get_ports uart_txd_in]
set_property -dict { PACKAGE_PIN D4  IOSTANDARD LVCMOS33 } [get_ports uart_rxd_out]
# Asynchronous serial: the RX is 2-FF synchronised and the TX is a registered output.
set_false_path -from [get_ports uart_txd_in]
set_false_path -to   [get_ports uart_rxd_out]
set_property IOB TRUE [get_ports uart_rxd_out]

set_property -dict { PACKAGE_PIN H17 IOSTANDARD LVCMOS33 } [get_ports {led[0]}]
set_property -dict { PACKAGE_PIN K15 IOSTANDARD LVCMOS33 } [get_ports {led[1]}]
set_property -dict { PACKAGE_PIN J13 IOSTANDARD LVCMOS33 } [get_ports {led[2]}]
set_false_path -to [get_ports {led[*]}]

set_property CFGBVS VCCO        [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]

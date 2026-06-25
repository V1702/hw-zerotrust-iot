# uart_loopback.xdc — pins for the transparent UART loopback test.
# Nexys A7 (xc7a50t-1csg324).

set_property PACKAGE_PIN E3       [get_ports clk_100m]
set_property IOSTANDARD  LVCMOS33 [get_ports clk_100m]
create_clock -name clk_100m -period 10.000 [get_ports clk_100m]

set_property PACKAGE_PIN C12      [get_ports btn_rstn]
set_property IOSTANDARD  LVCMOS33 [get_ports btn_rstn]
set_false_path -from [get_ports btn_rstn]

# FPGA receives host data on D4 (uart_txd_in)
set_property PACKAGE_PIN D4       [get_ports uart_from_host]
set_property IOSTANDARD  LVCMOS33 [get_ports uart_from_host]
set_false_path -from [get_ports uart_from_host]

# FPGA transmits to host on C4 (uart_rxd_out)
set_property PACKAGE_PIN C4       [get_ports uart_to_host]
set_property IOSTANDARD  LVCMOS33 [get_ports uart_to_host]
set_false_path -to [get_ports uart_to_host]

set_property PACKAGE_PIN H17      [get_ports led0]
set_property IOSTANDARD  LVCMOS33 [get_ports led0]
set_property PACKAGE_PIN K15      [get_ports led1]
set_property IOSTANDARD  LVCMOS33 [get_ports led1]
set_false_path -to [get_ports {led0 led1}]

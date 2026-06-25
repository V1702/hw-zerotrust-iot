# uart_hb.xdc — pins for the free-running UART heartbeat diagnostic.
# Nexys A7 (xc7a50t-1csg324).

set_property PACKAGE_PIN E3       [get_ports clk_100m]
set_property IOSTANDARD  LVCMOS33 [get_ports clk_100m]
create_clock -name clk_100m -period 10.000 [get_ports clk_100m]

create_generated_clock -name clk_25m -source [get_ports clk_100m] \
    -divide_by 4 [get_pins u_bufg/O]

set_property PACKAGE_PIN C12      [get_ports btn_rstn]
set_property IOSTANDARD  LVCMOS33 [get_ports btn_rstn]
set_false_path -from [get_ports btn_rstn]

# FPGA->PC transmit line = uart_rxd_out = C4
set_property PACKAGE_PIN C4       [get_ports uart_txd]
set_property IOSTANDARD  LVCMOS33 [get_ports uart_txd]
set_false_path -to [get_ports uart_txd]

set_property PACKAGE_PIN H17      [get_ports led0]
set_property IOSTANDARD  LVCMOS33 [get_ports led0]
set_false_path -to [get_ports led0]

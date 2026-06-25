# =====================================================================
# nexys_a7_v84.xdc — Pin constraints for v84_fpga_top on Nexys A7
# Part: xc7a50t-1csg324  (physical board confirmed via JTAG IDCODE)
#
# Pin LOCs (clk E3, rst C12, BTNU M18, UART-TX D4, LEDs) are identical for
# the Nexys A7-50T and A7-100T — both use the csg324 package with the same
# Digilent board layout.
#
# V8.4 real-FPGA SCA capture board-level wrapper.
# =====================================================================

# ── Primary 100 MHz clock ─────────────────────────────────────────────
set_property PACKAGE_PIN E3      [get_ports clk_100m]
set_property IOSTANDARD  LVCMOS33 [get_ports clk_100m]
create_clock -name clk_100m -period 10.000 [get_ports clk_100m]

# ── 25 MHz derived clock (div_cnt[1] through BUFG u_bufg) ────────────
# Vivado sees the BUFG output; declare the relationship so timing is
# correctly analysed in the 25 MHz domain.
create_generated_clock -name clk_25m \
    -source [get_ports clk_100m] \
    -divide_by 4 \
    [get_pins u_bufg/O]

# ── Reset (CPU_RESETN, active-low) ────────────────────────────────────
set_property PACKAGE_PIN C12     [get_ports btn_rstn]
set_property IOSTANDARD  LVCMOS33 [get_ports btn_rstn]
set_false_path -from [get_ports btn_rstn]

# ── Start button (BTNU) ───────────────────────────────────────────────
set_property PACKAGE_PIN M18     [get_ports btn_start]
set_property IOSTANDARD  LVCMOS33 [get_ports btn_start]
set_false_path -from [get_ports btn_start]

# ── UART TX (FPGA → PC) ──────────────────────────────────────────────
# On the Nexys A7, the FPGA's transmit line to the host is the schematic net
# "uart_rxd_out" = pin C4 (the FTDI's RX).  D4 is "uart_txd_in" — the FPGA's
# RECEIVE line from the host — so transmitting on D4 sends nothing to the PC.
set_property PACKAGE_PIN C4      [get_ports uart_txd]
set_property IOSTANDARD  LVCMOS33 [get_ports uart_txd]
set_false_path -to [get_ports uart_txd]

# ── LEDs ──────────────────────────────────────────────────────────────
set_property PACKAGE_PIN H17     [get_ports {led[0]}]
set_property PACKAGE_PIN K15     [get_ports {led[1]}]
set_property PACKAGE_PIN J13     [get_ports {led[2]}]
set_property PACKAGE_PIN N14     [get_ports {led[3]}]
set_property IOSTANDARD  LVCMOS33 [get_ports {led[*]}]
set_false_path -to [get_ports {led[*]}]

# ── Clock uncertainty for 25 MHz domain ──────────────────────────────
set_clock_uncertainty 0.200 [get_clocks clk_25m]

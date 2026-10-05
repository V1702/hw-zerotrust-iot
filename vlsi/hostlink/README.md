# hostlink — fast UART → AXI4-Lite host link (Nexys A7-50T)

Replaces the ~20 s/access JTAG path. Self-contained, so a consumer project (e.g. the
SmartNIC) copies `rtl/hl_uart.sv` + `rtl/hl_bridge.sv` + `host/` and hangs its own
AXI4-Lite slaves on `hl_bridge`.

| file | what |
|---|---|
| `rtl/hl_uart.sv` | 8N1 TX/RX, fractional baud accumulator (100 MHz / 12 Mbaud = 8.33 clk/bit, exact on average) |
| `rtl/hl_bridge.sv` | deframer + CRC-8 + 16-deep command FIFO + AXI4-Lite master + response framer. **Wire format is in its header.** |
| `rtl/hl_axil_regbank.sv` | test slave: 16 KB RAM, ID/CLK/BAUD/cycle counter/link counters/scratch |
| `rtl/hl_top.sv`, `constraints/hl_nexys_a7.xdc` | board top; **C4 = host→FPGA, D4 = FPGA→host** |
| `host/hl_driver.py` | `HostLink`: `read_reg`, `write_reg`, `read_block`, `stream_in`, `transact_many` |
| `host/hl_selftest.py` | 100k random write/read pairs + latency + block throughput (`--fake` = no board) |
| `tb/` | cocotb (iverilog) — run in `ztiot-vlsi:v9` |
| `syn/build_hl.tcl`, `syn/program_hl.tcl` | Vivado non-project build / JTAG program |

## Run
```
python verify_hl.py            # from the repo root: sim + build check + driver; HW = NOT-DONE w/o board
python verify_hl.py --hw       # board attached: programs it, runs 100k round trips on the COM port
cd vlsi/hostlink && F:\2026.1\Vivado\bin\vivado.bat -mode batch -source syn/build_hl.tcl [-tclargs BAUD]
```

## Before the first hardware run
1. **FTDI latency timer → 1 ms** (Device Manager → the channel-B COM port → Port Settings →
   Advanced). At the 16 ms default every single access waits ~16 ms and the < 5 ms target
   cannot be met. `hl_selftest.py` reads the value and warns.
2. Dead link: check the bitstream is `hl_top.bit` and the pins are C4/D4 as above (every
   older XDC in this repo has them swapped). Then lower the baud
   (`-tclargs 3000000` + `--baud 3000000`).
3. CRC errors: `REG_CRC_ERR`/`REG_FRAME_ERR`/`REG_FIFO_OVF` (0x0001_0010..18) say which
   direction is failing; LD2 lights on any of them.

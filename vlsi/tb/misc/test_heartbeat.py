"""
test_heartbeat.py — cocotb smoke test for the heartbeat block.

Validates the Verilator + cocotb + Makefile flow end-to-end:
  1. reset the DUT (active-low)
  2. run 150 clocks (> TARGET=100 so the saturating counter settles at 100)
  3. AXI4-Lite read COUNT  -> must equal 100
  4. AXI4-Lite read ID     -> must equal HEARTBEAT_MAGIC (sanity of read path)
  5. write CTRL.run=0, confirm counter still reads 100 (frozen/saturated)
"""
import cocotb
from cocotb.triggers import ClockCycles

from tb_utils import clock_gen, reset_dut, axi_read, axi_write, assert_eq

# Register offsets (mirror security_pkg.sv REG_HEARTBEAT_*)
REG_COUNT = 0x00
REG_CTRL = 0x04
REG_ID = 0x08
HEARTBEAT_MAGIC = 0x1B10_0000
TARGET = 100


@cocotb.test()
async def test_heartbeat_counts_to_target(dut):
    """Counter saturates at TARGET and is observable over AXI4-Lite."""
    cocotb.start_soon(clock_gen(dut.clk))
    await reset_dut(dut)

    # Let the saturating counter run well past TARGET.
    await ClockCycles(dut.clk, 150)

    count = await axi_read(dut, REG_COUNT)
    assert_eq(count, TARGET, "heartbeat COUNT")

    magic = await axi_read(dut, REG_ID)
    assert_eq(magic, HEARTBEAT_MAGIC, "heartbeat ID magic")

    # Freeze and confirm the value holds (write path + saturation).
    await axi_write(dut, REG_CTRL, 0x0)  # run = 0
    await ClockCycles(dut.clk, 20)
    count2 = await axi_read(dut, REG_COUNT)
    assert_eq(count2, TARGET, "heartbeat COUNT after freeze")

    dut._log.info("heartbeat smoke test PASSED — flow validated")

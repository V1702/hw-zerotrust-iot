"""
tb_utils.py — shared cocotb helpers for the Hardware Zero-Trust IoT
Security SoC testbenches.

Provides:
  clock_gen(clk, period_ns=10)  -> 100 MHz clock starter
  reset_dut(dut, cycles=5)      -> active-low reset, parks AXI master idle
  axi_write(dut, addr, data)    -> AXI4-Lite write transaction
  axi_read(dut, addr)           -> AXI4-Lite read transaction (returns data)
  assert_eq(actual, expected, name) -> logs PASS/FAIL and asserts

All AXI helpers target the conventional `s_axi_*` slave port names.
"""
import logging

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, FallingEdge, ClockCycles

log = logging.getLogger("tb_utils")
log.setLevel(logging.INFO)

CLK_PERIOD_NS = 10          # 10 ns => 100 MHz
AXI_RESP_OKAY = 0


def clock_gen(clk, period_ns: int = CLK_PERIOD_NS):
    """Return a 100 MHz clock coroutine to launch with cocotb.start_soon().

    Usage:  cocotb.start_soon(clock_gen(dut.clk))
    """
    return Clock(clk, period_ns, units="ns").start()


def _drive_idle(dut):
    """Park any present AXI master-driven inputs in their idle state."""
    idle = {
        "s_axi_awvalid": 0, "s_axi_wvalid": 0, "s_axi_bready": 0,
        "s_axi_arvalid": 0, "s_axi_rready": 0,
        "s_axi_awaddr": 0, "s_axi_wdata": 0, "s_axi_wstrb": 0,
        "s_axi_araddr": 0,
    }
    for sig, val in idle.items():
        if hasattr(dut, sig):
            getattr(dut, sig).value = val


async def reset_dut(dut, cycles: int = 5):
    """Assert active-low reset for `cycles`, then release on a clean edge."""
    dut.rst_n.value = 0
    _drive_idle(dut)
    await ClockCycles(dut.clk, cycles)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    log.info("reset_dut: released rst_n after %d cycles", cycles)


async def axi_write(dut, addr: int, data: int, strb: int = 0xF) -> int:
    """Perform an AXI4-Lite write. Returns BRESP. Handles separate AW/W ready."""
    await RisingEdge(dut.clk)
    dut.s_axi_awaddr.value = addr
    dut.s_axi_awvalid.value = 1
    dut.s_axi_wdata.value = data
    dut.s_axi_wstrb.value = strb
    dut.s_axi_wvalid.value = 1
    dut.s_axi_bready.value = 1

    aw_done = False
    w_done = False
    while not (aw_done and w_done):
        await RisingEdge(dut.clk)
        if not aw_done and int(dut.s_axi_awready.value) == 1:
            dut.s_axi_awvalid.value = 0
            aw_done = True
        if not w_done and int(dut.s_axi_wready.value) == 1:
            dut.s_axi_wvalid.value = 0
            w_done = True

    # wait for write response
    while int(dut.s_axi_bvalid.value) == 0:
        await RisingEdge(dut.clk)
    resp = int(dut.s_axi_bresp.value)
    dut.s_axi_bready.value = 0
    log.info("axi_write  addr=0x%02x data=0x%08x resp=%0d", addr, data, resp)
    return resp


async def axi_read(dut, addr: int) -> int:
    """Perform an AXI4-Lite read. Returns the 32-bit RDATA."""
    await RisingEdge(dut.clk)
    dut.s_axi_araddr.value = addr
    dut.s_axi_arvalid.value = 1
    dut.s_axi_rready.value = 1

    # wait for address accept
    while int(dut.s_axi_arready.value) == 0:
        await RisingEdge(dut.clk)
    dut.s_axi_arvalid.value = 0

    # wait for read data
    while int(dut.s_axi_rvalid.value) == 0:
        await RisingEdge(dut.clk)
    data = int(dut.s_axi_rdata.value)
    dut.s_axi_rready.value = 0
    log.info("axi_read   addr=0x%02x data=0x%08x", addr, data)
    return data


def assert_eq(actual, expected, name: str = "value"):
    """Log PASS/FAIL and assert equality (used by every block test)."""
    if int(actual) == int(expected):
        log.info("PASS: %s = 0x%x (== expected)", name, int(actual))
    else:
        log.error("FAIL: %s = 0x%x, expected 0x%x", name, int(actual), int(expected))
    assert int(actual) == int(expected), \
        f"{name}: got 0x{int(actual):x}, expected 0x{int(expected):x}"

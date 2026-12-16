"""C-42: the real DRP reader of xadc_r3 (no R3_SIM) against xadc_model.sv. Gates: docs/prereg_r3_c42_xadc_drp.md."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge

TIMEOUT = 1 << 16


async def reset(dut, drop=0):
    cocotb.start_soon(Clock(dut.clk, 40, units="ns").start())
    m = dut.u_xadc
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    m.drop.value, m.lat.value, m.code.value = drop, 4, 0x9C4
    m.dens.value, m.overlaps.value = 0, 0
    await ClockCycles(dut.clk, 2)
    dut.rst_n.value = 1
    return m


async def reads_within(dut, clks):
    """The next completed read, within `clks`."""
    start = int(dut.t_cnt.value)
    for _ in range(clks):
        await RisingEdge(dut.clk)
        if int(dut.t_cnt.value) != start:
            return
    raise AssertionError(f"reader stalled: no completed DRP read in {clks} clocks "
                         f"(t_cnt {start}, temp {int(dut.temp.value):#05x})")


@cocotb.test()
async def reads_and_advances(dut):
    m = await reset(dut)
    assert int(dut.t_cnt.value) == 0 and int(dut.temp.value) == 0
    for code in (0x9C4, 0x9EA, 0x9DC):
        m.code.value = code
        await reads_within(dut, 500)
        await reads_within(dut, 500)
        assert int(dut.temp.value) == code
    assert int(m.overlaps.value) == 0


@cocotb.test()
async def first_drdy_lost(dut):
    m = await reset(dut, drop=1)
    await reads_within(dut, TIMEOUT + 2000)
    assert int(m.drop.value) == 0 and int(dut.temp.value) == 0x9C4
    await reads_within(dut, 500)
    assert int(m.overlaps.value) == 0


@cocotb.test()
async def drdy_lost_midstream(dut):
    m = await reset(dut)
    for _ in range(5):
        await reads_within(dut, 500)
    m.drop.value = 1
    await ClockCycles(dut.clk, 300)
    assert int(m.drop.value) == 0, "the drop was never exercised"
    await reads_within(dut, TIMEOUT + 2000)
    await reads_within(dut, 500)


@cocotb.test()
async def several_drdys_lost_in_a_row(dut):
    m = await reset(dut, drop=3)
    await reads_within(dut, 3 * TIMEOUT + 2000)
    assert int(m.drop.value) == 0


@cocotb.test()
async def slow_drdy_is_not_reissued(dut):
    m = await reset(dut)
    m.lat.value = TIMEOUT - 2000
    await reads_within(dut, TIMEOUT + 2000)
    assert int(m.dens.value) == 1 and int(m.overlaps.value) == 0, "a pending read was re-issued before its DRDY"

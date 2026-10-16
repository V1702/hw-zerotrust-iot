"""sha256_r3 against host-made compression vectors ("abc" + 32 random iv/block). RTL-SIM."""
import json
import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

VEC = json.load(open(os.environ["R3_VECTORS"]))["sha"]


@cocotb.test()
async def compression_vectors_and_clear(dut):
    cocotb.start_soon(Clock(dut.clk, 40, units="ns").start())
    dut.start.value = 0
    dut.clear.value = 0
    dut.block.value = 0
    dut.iv.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    bad = 0
    for v in VEC:
        await FallingEdge(dut.clk)
        dut.iv.value = int(v["iv"], 16)
        dut.block.value = int(v["block"], 16)
        dut.start.value = 1
        await FallingEdge(dut.clk)
        dut.start.value = 0
        for n in range(80):
            await FallingEdge(dut.clk)
            if int(dut.done.value):
                break
        assert n < 79, "no done"
        bad += int(dut.hash.value) != int(v["hash"], 16)
    dut.clear.value = 1
    await FallingEdge(dut.clk)
    dut.clear.value = 0
    assert int(dut.hash.value) == 0
    json.dump({"sha_n": len(VEC), "sha_mismatches": bad, "clear": "pass"},
              open(os.environ["R3_TB_RESULT"], "w"), indent=1)
    assert bad == 0

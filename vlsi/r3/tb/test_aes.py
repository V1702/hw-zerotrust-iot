"""aes256_r3 against host-made AES-256 vectors (FIPS-197 C.3 + 64 random). RTL-SIM."""
import json
import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

HOLD = 8
VEC = json.load(open(os.environ["R3_VECTORS"]))["aes"]
RESULT = {}


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, 40, units="ns").start())
    for s in ("start", "cm_mode", "zeroize"):
        getattr(dut, s).value = 0
    dut.key.value = 0
    dut.pt.value = 0
    dut.lfsr_seed.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)


async def encrypt(dut, key, pt, cm=0, seed=0):
    await FallingEdge(dut.clk)
    dut.key.value = int(key, 16)
    dut.pt.value = int(pt, 16)
    dut.cm_mode.value = cm
    dut.lfsr_seed.value = seed
    dut.start.value = 1
    await FallingEdge(dut.clk)
    dut.start.value = 0
    ticks, rounds, cycles = 0, [], 0
    while True:
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
        cycles += 1
        if int(dut.round_tick.value):
            ticks += 1
            rounds.append(int(dut.round_idx.value))
        if int(dut.done.value):
            return int(dut.ct.value), ticks, rounds, cycles, int(dut.dummies.value)
        assert cycles < 14 * HOLD * 5, "no done"


@cocotb.test()
async def vectors_plain_and_cm(dut):
    await reset(dut)
    bad = 0
    for i, v in enumerate(VEC):
        ct, ticks, rounds, cyc, d = await encrypt(dut, v["key"], v["pt"])
        bad += ct != int(v["ct"], 16)
        assert ticks == 14 and rounds == list(range(1, 15)) and d == 0
        assert cyc == 14 * HOLD + 1, cyc
        assert int(dut.rk_loaded.value) == 0            # round key cleared after the op
    RESULT["plain_mismatches"] = bad
    RESULT["plain_n"] = len(VEC)
    # CM datapath: identical ciphertext, more cycles, dummy rounds counted
    dsum, bad_cm = 0, 0
    for i, v in enumerate(VEC):
        seed = (0x1234_5678_9abc_def0_0fed_cba9_8765_4321 * (i + 3)) & ((1 << 128) - 1)
        ct, ticks, rounds, cyc, d = await encrypt(dut, v["key"], v["pt"], cm=1, seed=seed)
        bad_cm += ct != int(v["ct"], 16)
        assert ticks == 14 and cyc == (14 + d) * HOLD + 1
        dsum += d
    RESULT["cm_mismatches"] = bad_cm
    RESULT["cm_mean_dummy_rounds"] = dsum / len(VEC)
    assert bad == 0 and bad_cm == 0 and dsum > 0


@cocotb.test()
async def zeroize_mid_op(dut):
    await reset(dut)
    v = VEC[0]
    await FallingEdge(dut.clk)
    dut.key.value = int(v["key"], 16)
    dut.pt.value = int(v["pt"], 16)
    dut.start.value = 1
    await FallingEdge(dut.clk)
    dut.start.value = 0
    await ClockCycles(dut.clk, 5 * HOLD)
    assert int(dut.rk_loaded.value) == 1                 # a round key is in use
    await FallingEdge(dut.clk)
    dut.zeroize.value = 1
    await FallingEdge(dut.clk)
    assert int(dut.rk_loaded.value) == 0 and int(dut.busy.value) == 0
    # held zeroize: start is ignored, nothing comes out
    dut.start.value = 1
    seen_done = False
    for _ in range(14 * HOLD + 5):
        await FallingEdge(dut.clk)
        seen_done |= bool(int(dut.done.value))
    dut.start.value = 0
    dut.zeroize.value = 0
    assert not seen_done and int(dut.ct.value) == 0
    RESULT["zeroize"] = "pass"
    # and the core still works afterwards
    ct, *_ = await encrypt(dut, v["key"], v["pt"])
    assert ct == int(v["ct"], 16)
    json.dump(RESULT, open(os.environ["R3_TB_RESULT"], "w"), indent=1)

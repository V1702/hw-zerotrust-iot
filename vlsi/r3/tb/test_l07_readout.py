"""RTL-SIM: can the host read the detector's input (b0_diff) in the CONTINUOUS regime? (C-40, L-07)

The freeze ring holds raw B0 and the deviation |b0_diff - median|. With a READOUT calibration (median 0, thr above the
whole b0_diff range, no c_on) the deviation word IS b0_diff. Checked per ring record against the reference-ring count R0
(constant per phase in the model), CM off and CM on, at blk_sel 0 and 3, with no ALARM, margin_q or ring freeze.

    make TB=core MODULE=test_l07_readout
"""
import json
import os

import cocotb
from cocotb.triggers import ClockCycles

import test_core as tc
from vlsi.r3.host import r3_ref, sim_profile

OUT = {}


async def ring(bus):
    """Workload off, then the ring's records (oldest first) and the status word."""
    await bus.wr(0x0030, 0)
    await ClockCycles(bus.d.clk, 3000)
    fst, cnt = await bus.rd(0x0098), await bus.rd(0x009C)
    n = min(cnt, 64)
    return fst, [r3_ref.freeze_record(await bus.rd_bytes(0x1000 + 64 * ((fst - n + i) & 63), 64)) for i in range(n)]


async def check_phase(dut, bus, name, ref):
    """Run at one reference rate; every record written in this phase must carry dev == b0_diff."""
    tc.set_rates(dut, tc.RATES, ref)
    await ClockCycles(dut.clk, 500)
    await bus.wr(0x0030, 1)
    await ClockCycles(dut.clk, 12000)
    fst, recs = await ring(bus)
    r0 = await bus.rd(0x0354)
    recs = recs[-8:]                                    # written well after the rate change
    bad = [e for e in recs if e["dev"] != r3_ref.b0_diff(e["b0"], r0)]
    OUT[name] = {"r0": r0, "records": len(recs), "bad": len(bad), "sample": recs[-1]}
    assert len(recs) == 8 and not fst >> 31, f"{name}: ring short or frozen {fst:08x}"
    assert not bad, f"{name}: dev != b0_diff {bad[0]} r0 {r0}"
    return r0


async def readout(dut, blk_sel):
    bus, keys = await tc.boot_to_uncal(dut, ref_jitter=True)
    ctl = tc.Ctl(bus, keys["r3_ctl"])
    assert (await ctl.send(r3_ref.CTL_DIAG, b"\x01"))["status"] == r3_ref.ACK_EXECUTED
    await bus.wr(0x00C4, blk_sel)
    pnonce = await bus.rd(0x00C8) << 32 | await bus.rd(0x00CC)
    probe = r3_ref.Calib(median=0, mad=1 << 23, k1=255, w=16, n=4, q=3, se2_q=256, sr2_q=256,
                         pnonce=pnonce, blk_sel=blk_sel)
    assert (await ctl.send(r3_ref.CTL_CALIB, probe.arg()))["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_bit(29)
    assert (await ctl.send(r3_ref.CTL_VERDICT, bytes([r3_ref.V_TRUSTED])))["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_state(tc.S["TRUSTED"])
    a = await check_phase(dut, bus, f"off_{blk_sel}_a", tc.REF_RATE)
    b = await check_phase(dut, bus, f"off_{blk_sel}_b", tc.REF_RATE - 3)
    assert a != b, "R0 did not move: the check would pass with a readout that ignores the reference ring"
    assert (await ctl.send(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED])))["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_state(tc.S["DEGRADED"])
    rel0 = await bus.rd(0x0028)
    await check_phase(dut, bus, f"on_{blk_sel}_a", tc.REF_RATE)
    await check_phase(dut, bus, f"on_{blk_sel}_b", tc.REF_RATE - 3)
    st = await bus.status()
    assert st >> 31 & 1 and not st >> 30 & 1 and await bus.rd(0x0028) == rel0, "CM-on readout released data"
    assert (st & 0xF) == tc.S["DEGRADED"] and await bus.rd(0x00E0) == 0 and await bus.rd(0x00E4) == 0, "ALARM or margin_q"
    path = os.environ["R3_TB_RESULT"]
    out = json.load(open(path)) if os.path.exists(path) else {}
    out |= OUT
    json.dump(out, open(path, "w"), indent=1)


@cocotb.test()
async def readout_blk0(dut):
    await readout(dut, 0)


@cocotb.test()
async def readout_blk3(dut):
    await readout(dut, 3)

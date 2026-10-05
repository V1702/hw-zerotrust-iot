"""cocotb tests for hl_core (hl_bridge + hl_axil_regbank), driven bit-by-bit on the
UART pins at 12 Mbaud against the real 100 MHz fractional baud generator.

Results are written to $HL_RESULT (JSON) so verify_hl.py can gate on them.
"""
from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.queue import Queue
from cocotb.triggers import Event, FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "host"))
from hl_proto import (CSR, ID_VALUE, OP_BURST, OP_BURST_FIXED, OP_READ, OP_WRITE,  # noqa: E402
                      REG_CYCLES, REG_ID, REG_SCRATCH, ST_BADOP, ST_CRC, ST_DECERR,
                      ST_FRAME, ST_SLVERR, Deframer, FrameError, pack)

BAUD = 12_000_000
BIT_PS = round(1e12 / BAUD)          # 83333 ps
RAM_WORDS = 4096
RESULT = Path(os.environ.get("HL_RESULT", "hl_cocotb_result.json"))


def _record(name: str, payload: dict) -> None:
    data = json.loads(RESULT.read_text()) if RESULT.exists() else {}
    data[name] = payload
    RESULT.write_text(json.dumps(data, indent=2))


class Uart:
    def __init__(self, dut, bit_ps: int = BIT_PS):
        self.dut = dut
        self.bit_ps = bit_ps
        self.frames: Queue = Queue()
        self.deframer = Deframer()
        self.bad_frames = 0
        self.stop_errors = 0
        dut.rxd.value = 1

    async def send(self, data: bytes, gap_bits: int = 0) -> None:
        for b in data:
            for bit in [0] + [(b >> i) & 1 for i in range(8)] + [1]:
                self.dut.rxd.value = bit
                await Timer(self.bit_ps, "ps")
            if gap_bits:
                await Timer(gap_bits * self.bit_ps, "ps")

    async def monitor(self) -> None:
        bit = BIT_PS               # the DUT transmits at its own (nominal) rate
        while True:
            await FallingEdge(self.dut.txd)
            await Timer(bit + bit // 2, "ps")
            v = 0
            for i in range(8):
                v |= int(self.dut.txd.value) << i
                await Timer(bit, "ps")
            if int(self.dut.txd.value) != 1:
                self.stop_errors += 1
            for f in self.deframer.feed(bytes([v])):
                if isinstance(f, FrameError):
                    self.bad_frames += 1
                else:
                    self.frames.put_nowait(f)


async def setup(dut, bit_ps: int = BIT_PS) -> Uart:
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())
    u = Uart(dut, bit_ps)
    dut.rst.value = 1
    for _ in range(10):
        await RisingEdge(dut.clk)
    dut.rst.value = 0
    for _ in range(10):
        await RisingEdge(dut.clk)
    cocotb.start_soon(u.monitor())
    return u


async def xact(u: Uart, op: int, addr: int, data: int = 0, n_resp: int = 1):
    await u.send(pack(op, addr, data))
    return [await u.frames.get() for _ in range(n_resp)]


def stat(dut, name: str) -> int:
    return int(getattr(dut.u_bridge, name).value)


# --------------------------------------------------------------------------------------
@cocotb.test()
async def test_random_1000(dut):
    """1000 random pipelined transactions (window 16): 0 CRC errors, 0 mismatches."""
    rng = random.Random(int(os.environ.get("HL_SEED", "20261005")))
    u = await setup(dut)
    ram = [0] * RAM_WORDS            # BRAM initialises to 0
    scratch = 0
    txns = []
    for _ in range(1000):
        r = rng.random()
        if r < 0.45:
            txns.append((OP_WRITE, 4 * rng.randrange(RAM_WORDS), rng.getrandbits(32)))
        elif r < 0.90:
            txns.append((OP_READ, 4 * rng.randrange(RAM_WORDS), rng.getrandbits(32)))
        elif r < 0.95:
            txns.append((OP_WRITE, REG_SCRATCH, rng.getrandbits(32)))
        else:
            txns.append((OP_READ, rng.choice([REG_ID, REG_SCRATCH]), 0))

    window = Event()
    outstanding = 0

    async def sender():
        nonlocal outstanding
        for t in txns:
            while outstanding >= 16:
                window.clear()
                await window.wait()
            outstanding += 1
            await u.send(pack(*t), gap_bits=rng.choice([0, 0, 0, 1, 3]))

    cocotb.start_soon(sender())
    mismatches, unchecked, status_err = 0, 0, 0
    first = []
    for op, a, d in txns:
        f = await u.frames.get()
        outstanding -= 1
        window.set()
        if f.status != (op | 0x80) or f.addr != a:
            status_err += 1
            continue
        if op == OP_WRITE:
            if a == REG_SCRATCH:
                scratch = d
            else:
                ram[a >> 2] = d
            want = d                                  # a write echoes its data
        elif a == REG_ID:
            want = ID_VALUE
        elif a == REG_SCRATCH:
            want = scratch
        else:
            want = ram[a >> 2]
        if want is None:
            unchecked += 1                            # read of never-written RAM
        elif f.data != want:
            mismatches += 1
            if len(first) < 5:
                first.append((hex(a), hex(want), hex(f.data)))

    res = {"transactions": len(txns),
           "response_crc_errors": u.bad_frames,
           "stop_bit_errors": u.stop_errors,
           "bridge_crc_err": stat(dut, "st_crc_err"),
           "bridge_frame_err": stat(dut, "st_frame_err"),
           "bridge_fifo_ovf": stat(dut, "st_fifo_ovf"),
           "bridge_cmd_ok": stat(dut, "st_cmd_ok"),
           "status_errors": status_err, "data_mismatches": mismatches,
           "reads_of_unwritten_ram": unchecked, "first_mismatches": first,
           "sim_time_ms": get_sim_time("ms")}
    dut._log.info(res)
    _record("random_1000", res)
    assert res["response_crc_errors"] == 0 and res["bridge_crc_err"] == 0
    assert res["status_errors"] == 0 and res["data_mismatches"] == 0
    assert res["bridge_cmd_ok"] == 1000 and res["bridge_fifo_ovf"] == 0


@cocotb.test()
async def test_error_paths(dut):
    """Every error status is produced, and the link recovers after each."""
    u = await setup(dut)
    seen = {}

    bad = bytearray(pack(OP_WRITE, 0x40, 0x1234)); bad[10] ^= 0x01
    await u.send(bytes(bad)); seen["bad_crc"] = (await u.frames.get()).status == ST_CRC

    bad = bytearray(pack(OP_WRITE, 0x40, 0x1234)); bad[11] = 0x00
    await u.send(bytes(bad)); seen["bad_eof"] = (await u.frames.get()).status == ST_FRAME

    seen["bad_op"] = (await xact(u, 0x7F, 0x40))[0].status == ST_BADOP
    seen["burst_zero"] = (await xact(u, OP_BURST, 0x40, 0))[0].status == ST_BADOP
    seen["ro_write"] = (await xact(u, OP_WRITE, REG_ID, 1))[0].status == ST_SLVERR
    seen["unmapped"] = (await xact(u, OP_READ, 0x8000_0000))[0].status == ST_DECERR

    # a frame that loses a byte mid-way: the idle timeout must resync the parser
    trunc = pack(OP_WRITE, 0x44, 0xAAAA)[:7]
    await u.send(trunc)
    await Timer(200 * BIT_PS, "ps")
    seen["no_resp_to_truncated"] = u.frames.empty()

    # the BAD write must not have landed; a good one must
    r = await xact(u, OP_READ, 0x40)
    seen["corrupt_write_not_applied"] = r[0].data != 0x1234
    await xact(u, OP_WRITE, 0x40, 0xC0FFEE)
    seen["recovers"] = (await xact(u, OP_READ, 0x40))[0].data == 0xC0FFEE
    seen["crc_err_counted"] = stat(dut, "st_crc_err") == 1
    _record("error_paths", seen)
    assert all(seen.values()), seen


@cocotb.test()
async def test_burst_and_fifo(dut):
    """BURST/BURST_FIXED, and the 16-deep command FIFO holds a full pipeline."""
    u = await setup(dut)
    res = {}
    for i in range(32):
        await xact(u, OP_WRITE, 0x100 + 4 * i, 0xB000_0000 + i)
    fr = await xact(u, OP_BURST, 0x100, 32, n_resp=32)
    res["burst_inc"] = [f.data for f in fr] == [0xB000_0000 + i for i in range(32)] and \
        [f.addr for f in fr] == [0x100 + 4 * i for i in range(32)]
    fr = await xact(u, OP_BURST_FIXED, REG_CYCLES, 16, n_resp=16)
    cyc = [f.data for f in fr]
    res["burst_fixed_monotonic"] = all(b > a for a, b in zip(cyc, cyc[1:]))

    # long burst keeps the executor busy; 16 queued frames must all survive
    await u.send(pack(OP_BURST, 0x100, 32))
    await u.send(b"".join(pack(OP_READ, 0x100 + 4 * i) for i in range(16)))
    fr = [await u.frames.get() for _ in range(48)]
    res["fifo16_no_overflow"] = stat(dut, "st_fifo_ovf") == 0 and \
        [f.data for f in fr[32:]] == [0xB000_0000 + i for i in range(16)]

    # a 17th queued frame while the executor is busy is the documented overflow
    await u.send(pack(OP_BURST, 0x100, 32))
    await u.send(b"".join(pack(OP_READ, 0x100) for _ in range(17)))
    await Timer((32 + 17 + 4) * 12 * 10 * BIT_PS, "ps")
    res["fifo17_overflows_once"] = stat(dut, "st_fifo_ovf") == 1
    while not u.frames.empty():
        u.frames.get_nowait()
    _record("burst_fifo", res)
    assert all(res.values()), res


@cocotb.test()
async def test_baud_tolerance(dut):
    """Host clock off by +/-2.5 %: 64 write/read pairs each way still clean."""
    res = {}
    u = await setup(dut)
    for ppm, tag in ((25_000, "fast"), (-25_000, "slow")):
        u.bit_ps = round(BIT_PS * (1 - ppm / 1e6))
        bad = 0
        for i in range(64):
            await xact(u, OP_WRITE, 0x200 + 4 * i, i * 0x01010101)
            bad += (await xact(u, OP_READ, 0x200 + 4 * i))[0].data != i * 0x01010101
        res[tag] = {"pairs": 64, "errors": bad, "bridge_crc_err": stat(dut, "st_crc_err"),
                    "bridge_frame_err": stat(dut, "st_frame_err")}
    _record("baud_tolerance", res)
    assert all(v["errors"] == 0 and v["bridge_crc_err"] == 0 for v in res.values()), res

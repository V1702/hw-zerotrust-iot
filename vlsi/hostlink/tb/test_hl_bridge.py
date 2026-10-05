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
from hl_proto import (FRAME_LEN, ID_VALUE, OP_BURST, OP_BURST_FIXED, OP_READ,  # noqa: E402
                      OP_RESEND, OP_SYNC, ST_GONE, OP_WRITE, REG_CYCLES, REG_DOORBELL, REG_DUP_HITS, REG_ID,
                      REG_SCRATCH, ST_BADOP, ST_CRC, ST_DECERR, ST_DUP, ST_FRAME, ST_OVF,
                      ST_SEQ, ST_SLVERR, Deframer, FrameError, pack)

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
        self.seq = 0                 # next SEQ the bridge expects (after reset: any)
        dut.rxd.value = 1

    def next_seq(self) -> int:
        s = self.seq
        self.seq = (self.seq + 1) & 0xFF
        return s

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
    dut.ext0.value = 0
    dut.ext1.value = 0
    u = Uart(dut, bit_ps)
    dut.rst.value = 1
    for _ in range(10):
        await RisingEdge(dut.clk)
    dut.rst.value = 0
    for _ in range(10):
        await RisingEdge(dut.clk)
    cocotb.start_soon(u.monitor())
    return u


async def xact(u: Uart, op: int, addr: int, data: int = 0, n_resp: int = 1, seq: int | None = None):
    """Send one request with the next SEQ (or an explicit one) and wait for n responses."""
    await u.send(pack(u.next_seq() if seq is None else seq, op, addr, data))
    return [await u.frames.get() for _ in range(n_resp)]


def stat(dut, name: str) -> int:
    return int(getattr(dut.u_bridge, name).value)


async def drain(u: Uart, bits: int = 400) -> list:
    await Timer(bits * BIT_PS, "ps")
    out = []
    while not u.frames.empty():
        out.append(u.frames.get_nowait())
    return out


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
    seqs = [u.next_seq() for _ in txns]

    window = Event()
    outstanding = 0

    async def sender():
        nonlocal outstanding
        for s, t in zip(seqs, txns):
            while outstanding >= 16:
                window.clear()
                await window.wait()
            outstanding += 1
            await u.send(pack(s, *t), gap_bits=rng.choice([0, 0, 0, 1, 3]))

    cocotb.start_soon(sender())
    mismatches, status_err, seq_err = 0, 0, 0
    first = []
    for s, (op, a, d) in zip(seqs, txns):
        f = await u.frames.get()
        outstanding -= 1
        window.set()
        seq_err += f.seq != s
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
        if f.data != want:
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
           "bridge_dup_hits": stat(dut, "st_dup_hits"),
           "seq_echo_errors": seq_err,
           "status_errors": status_err, "data_mismatches": mismatches,
           "first_mismatches": first, "sim_time_ms": get_sim_time("ms")}
    dut._log.info(res)
    _record("random_1000", res)
    assert res["response_crc_errors"] == 0 and res["bridge_crc_err"] == 0
    assert res["status_errors"] == 0 and res["data_mismatches"] == 0 and seq_err == 0
    assert res["bridge_cmd_ok"] == 1000 and res["bridge_fifo_ovf"] == 0
    assert res["bridge_dup_hits"] == 0


@cocotb.test()
async def test_error_paths(dut):
    """Every error status is produced, the SEQ is echoed, and the link recovers."""
    u = await setup(dut)
    seen = {}

    s = u.next_seq()                                  # corrupted frames do not execute,
    bad = bytearray(pack(s, OP_WRITE, 0x40, 0x1234)); bad[11] ^= 0x01   # so s is reused
    await u.send(bytes(bad)); f = await u.frames.get()
    seen["bad_crc"] = f.status == ST_CRC and f.seq == s

    bad = bytearray(pack(s, OP_WRITE, 0x40, 0x1234)); bad[12] = 0x00
    await u.send(bytes(bad)); f = await u.frames.get()
    seen["bad_eof"] = f.status == ST_FRAME and f.seq == s
    u.seq = s

    seen["bad_op"] = (await xact(u, 0x7F, 0x40))[0].status == ST_BADOP
    seen["burst_zero"] = (await xact(u, OP_BURST, 0x40, 0))[0].status == ST_BADOP
    seen["ro_write"] = (await xact(u, OP_WRITE, REG_ID, 1))[0].status == ST_SLVERR
    seen["unmapped"] = (await xact(u, OP_READ, 0x8000_0000))[0].status == ST_DECERR

    # a frame that loses a byte mid-way: the idle timeout must resync the parser
    s = u.next_seq()
    await u.send(pack(s, OP_WRITE, 0x44, 0xAAAA)[:7])
    await Timer(200 * BIT_PS, "ps")
    seen["no_resp_to_truncated"] = u.frames.empty()
    u.seq = s                                         # it never executed: reuse its SEQ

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
    """BURST/BURST_FIXED; the 16-deep FIFO holds a full pipeline; a 17th queued frame is
    answered with the overflow status (0xE6) carrying its SEQ, and is NOT executed."""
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
    await u.send(pack(u.next_seq(), OP_BURST, 0x100, 32))
    await u.send(b"".join(pack(u.next_seq(), OP_READ, 0x100 + 4 * i) for i in range(16)))
    fr = [await u.frames.get() for _ in range(48)]
    res["fifo16_no_overflow"] = stat(dut, "st_fifo_ovf") == 0 and \
        [f.data for f in fr[32:]] == [0xB000_0000 + i for i in range(16)]

    # a 17th queued frame while the executor is busy: the documented overflow. It is a
    # WRITE to SCRATCH, so "not executed" is observable.
    await xact(u, OP_WRITE, REG_SCRATCH, 0x1111_1111)
    await u.send(pack(u.next_seq(), OP_BURST, 0x100, 32))
    await u.send(b"".join(pack(u.next_seq(), OP_READ, 0x100) for _ in range(16)))
    s17 = u.next_seq()
    await u.send(pack(s17, OP_WRITE, REG_SCRATCH, 0x2222_2222))
    got = await drain(u, (32 + 17 + 4) * FRAME_LEN * 10)
    ovf = [f for f in got if f.status == ST_OVF]
    res["fifo17_overflow_counted_once"] = stat(dut, "st_fifo_ovf") == 1
    res["fifo17_host_sees_overflow_status"] = len(ovf) == 1 and ovf[0].seq == s17 \
        and ovf[0].addr == REG_SCRATCH
    res["fifo17_others_answered"] = sum(f.status == (OP_READ | 0x80) for f in got) == 16
    u.seq = s17                                       # not executed: resend the same SEQ
    res["fifo17_overflowed_write_not_applied"] = \
        (await xact(u, OP_READ, REG_SCRATCH, seq=(s17 + 1) & 0xFF))[0].status == ST_SEQ
    u.seq = s17
    res["fifo17_resend_executes"] = (await xact(u, OP_WRITE, REG_SCRATCH, 0x2222_2222))[0].ok \
        and (await xact(u, OP_READ, REG_SCRATCH))[0].data == 0x2222_2222
    _record("burst_fifo", res)
    assert all(res.values()), res


@cocotb.test()
async def test_exactly_once(dut):
    """A lost acknowledgement + host retry with the same SEQ fires DOORBELL exactly once;
    a pipeline with a corrupted WRITE cannot let the READ behind it return stale data."""
    u = await setup(dut)
    res = {}
    rd = lambda a: xact(u, OP_READ, a)               # noqa: E731

    # 1. single write: send, DROP the ack, resend the same SEQ
    s = u.next_seq()
    await u.send(pack(s, OP_WRITE, REG_DOORBELL, 1))
    dropped = await u.frames.get()                    # the host "never saw" this
    await u.send(pack(s, OP_WRITE, REG_DOORBELL, 1))
    replay = await u.frames.get()
    res["replay_same_seq_and_status"] = replay.seq == s and replay.status == dropped.status \
        == (OP_WRITE | 0x80)
    res["doorbell_once_single"] = (await rd(REG_DOORBELL))[0].data == 1
    res["dup_hits_1"] = (await rd(REG_DUP_HITS))[0].data == 1

    # 2. a pipelined group of 8 doorbell writes, all acks dropped, whole group resent
    seqs = [u.next_seq() for _ in range(8)]
    await u.send(b"".join(pack(q, OP_WRITE, REG_DOORBELL, 1) for q in seqs))
    for _ in seqs:
        await u.frames.get()
    await u.send(b"".join(pack(q, OP_WRITE, REG_DOORBELL, 1) for q in seqs))
    again = [await u.frames.get() for _ in seqs]
    res["group_replayed_in_order"] = [f.seq for f in again] == seqs and all(f.ok for f in again)
    res["doorbell_once_group"] = (await rd(REG_DOORBELL))[0].data == 9
    res["dup_hits_9"] = stat(dut, "st_dup_hits") == 9

    # 3. a replayed READ returns the value from its first execution, not a re-read
    s = u.next_seq()
    await u.send(pack(s, OP_READ, REG_CYCLES))
    first = await u.frames.get()
    await Timer(50 * BIT_PS, "ps")
    await u.send(pack(s, OP_READ, REG_CYCLES))
    res["read_replay_is_cached"] = (await u.frames.get()).data == first.data

    # 4. in-order: WRITE frame corrupted, READ of the same address right behind it
    await xact(u, OP_WRITE, 0x80, 0x1111_1111)
    sw, sr = u.next_seq(), u.next_seq()
    bad = bytearray(pack(sw, OP_WRITE, 0x80, 0x2222_2222)); bad[11] ^= 0x40
    await u.send(bytes(bad) + pack(sr, OP_READ, 0x80))
    a, b = await u.frames.get(), await u.frames.get()
    res["corrupt_write_answered_E1"] = a.seq == sw and a.status == ST_CRC
    res["read_behind_it_refused_E8"] = b.seq == sr and b.status == ST_SEQ
    await u.send(pack(sw, OP_WRITE, 0x80, 0x2222_2222) + pack(sr, OP_READ, 0x80))  # go-back-N
    a, b = await u.frames.get(), await u.frames.get()
    res["go_back_n_read_sees_new_data"] = a.ok and b.ok and b.data == 0x2222_2222

    # 5. a duplicate burst is answered E7, not re-executed
    s = u.next_seq()
    await u.send(pack(s, OP_BURST, 0x100, 4))
    for _ in range(4):
        await u.frames.get()
    await u.send(pack(s, OP_BURST, 0x100, 4))
    got = await drain(u)
    res["dup_burst_single_E7"] = len(got) == 1 and got[0].status == ST_DUP and got[0].seq == s

    # 6. SYNC: resets the SEQ space and the cache
    await u.send(pack(200, OP_SYNC, 0, 0))
    res["sync_ok"] = (await u.frames.get()).status == (OP_SYNC | 0x80)
    u.seq = 201
    res["after_sync_next_seq_runs"] = (await rd(REG_ID))[0].data == ID_VALUE
    res["after_sync_old_seq_refused"] = (await xact(u, OP_READ, REG_ID, seq=5))[0].status == ST_SEQ
    _record("exactly_once", res)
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


@cocotb.test()
async def test_resync_sof_in_payload(dut):
    """The RTL parser itself (not the fake board) resynchronises after a corrupted partial
    frame whose SEQ / payload bytes equal SOF (0xA5), and every valid frame that follows
    executes exactly once, both after an idle gap and when the valid frames follow the
    partial back-to-back (the host then resends from the first unanswered SEQ)."""
    u = await setup(dut)
    res = {"cases": []}
    doorbell = 0

    async def rd(a):
        return (await xact(u, OP_READ, a))[0].data

    for gap in (True, False):
        for cut in range(1, FRAME_LEN):          # every partial length 1..12
            await u.send(pack(0xA3, OP_SYNC, 0, 0))             # next expected SEQ = 0xA4
            assert (await u.frames.get()).status == (OP_SYNC | 0x80)
            u.seq = 0xA4
            db0 = await rd(REG_DOORBELL)                        # SEQ 0xA4
            # valid frames: SEQ 0xA5 onward, payloads full of 0xA5
            reqs = [(OP_WRITE, REG_DOORBELL, 0xA5A5A5A5),
                    (OP_WRITE, 0x3A4, 0xA5A5_0000 + cut),
                    (OP_WRITE, REG_DOORBELL, 0x5AA5_A55A),
                    (OP_WRITE, 0x3A8, 0x00A5_5A00 | cut << 24),
                    (OP_WRITE, REG_DOORBELL, 0xA5)]
            seqs = [u.next_seq() for _ in reqs]
            assert seqs[0] == 0xA5
            junk = bytearray(pack(0xA5, OP_WRITE, 0xA5A5_A5A5, 0xA5A5_A5A5))[:cut]
            if cut > 3:
                junk[3] ^= 0x10                                 # corrupted, too
            stream = b"".join(pack(q, *r) for q, r in zip(seqs, reqs))
            await u.send(bytes(junk))
            if gap:
                await Timer(100 * BIT_PS, "ps")                 # > the 64-bit-time idle timeout
            await u.send(stream)
            ok, rounds, junk_answers = {}, 1, 0
            while True:
                for f in await drain(u, 40 * FRAME_LEN * 10):
                    if f.seq in seqs and f.ok and f.status == (reqs[seqs.index(f.seq)][0] | 0x80)                             and f.addr == reqs[seqs.index(f.seq)][1]:
                        ok[f.seq] = ok.get(f.seq, 0) + 1
                    elif not f.ok:
                        junk_answers += 1
                if len(ok) == len(seqs) or rounds >= 6:
                    break
                first = next(i for i, q in enumerate(seqs) if q not in ok)   # go-back-N
                rounds += 1
                await u.send(b"".join(pack(q, *r) for q, r in list(zip(seqs, reqs))[first:]))
            u.seq = (seqs[-1] + 1) & 0xFF
            db = (await rd(REG_DOORBELL) - db0) & 0xFFFF_FFFF
            ram_ok = (await rd(0x3A4)) == 0xA5A5_0000 + cut and                 (await rd(0x3A8)) == (0x00A5_5A00 | cut << 24)
            case = {"gap": gap, "cut": cut, "all_answered_ok": len(ok) == len(seqs),
                    "doorbell_delta": db, "ram_ok": ram_ok, "send_rounds": rounds,
                    "error_answers": junk_answers}
            case["pass"] = case["all_answered_ok"] and db == 3 and ram_ok                 and (not gap or rounds == 1)
            res["cases"].append(case)
            doorbell += db
    res["cases_total"] = len(res["cases"])
    res["cases_pass"] = sum(c["pass"] for c in res["cases"])
    res["gap_cases_first_send_clean"] = all(c["send_rounds"] == 1 for c in res["cases"] if c["gap"])
    res["back_to_back_max_rounds"] = max(c["send_rounds"] for c in res["cases"] if not c["gap"])
    res["exactly_once_every_case"] = all(c["doorbell_delta"] == 3 for c in res["cases"])
    dut._log.info({k: v for k, v in res.items() if k != "cases"})
    _record("resync_sof", res)
    assert res["cases_pass"] == res["cases_total"], [c for c in res["cases"] if not c["pass"]]


@cocotb.test()
async def test_stream_replay(dut):
    """BURST_FIXED responses carry the word index; RESEND re-delivers words from the
    stream buffer WITHOUT popping the source again (CYCLES is not re-read)."""
    u = await setup(dut)
    res = {}
    s = u.next_seq()
    fr = await xact(u, OP_BURST_FIXED, REG_CYCLES, 64, n_resp=64, seq=s)
    res["indexed"] = [f.addr for f in fr] == list(range(64))
    orig = [f.data for f in fr]
    res["source_popped_once"] = all(b > a for a, b in zip(orig, orig[1:]))
    await Timer(500 * BIT_PS, "ps")
    rs = await xact(u, OP_RESEND, (s << 24) | 10, 20, n_resp=20)
    res["resend_same_words"] = [f.data for f in rs] == orig[10:30] and         [f.addr for f in rs] == list(range(10, 30)) and all(f.status == (OP_RESEND | 0x80) for f in rs)
    res["resend_out_of_range_E9"] = (await xact(u, OP_RESEND, (s << 24) | 60, 5))[0].status == ST_GONE
    res["resend_wrong_burst_E9"] = (await xact(u, OP_RESEND, ((s + 1) & 0xFF) << 24, 1))[0].status         == ST_GONE
    res["burstf_over_buffer_BADOP"] = (await xact(u, OP_BURST_FIXED, REG_CYCLES, 257))[0].status         == ST_BADOP
    s2 = u.next_seq()
    await xact(u, OP_BURST_FIXED, REG_CYCLES, 8, n_resp=8, seq=s2)
    res["old_burst_gone_after_new"] = (await xact(u, OP_RESEND, s << 24, 1))[0].status == ST_GONE
    _record("stream_replay", res)
    assert all(res.values()), res

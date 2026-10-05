"""Wire format of the host link (shared by the driver, the fake board and the cocotb TB).

v3: 13-byte frame both directions, multi-byte fields big-endian:
    [0] SOF 0xA5 | [1] SEQ | [2] OP/STATUS | [3:7] ADDR | [7:11] DATA | [11] CRC-8 | [12] EOF 0x5A
CRC-8 = poly 0x07, init 0x00, unreflected, over bytes [1:11]. Mirrors rtl/hl_bridge.sv.
A response echoes its request's SEQ; the bridge replays (does not re-execute) a SEQ it has
already answered, so a retry after a lost acknowledgement is exactly-once, and it executes
a new SEQ only if it is the next one (else 0xE8), so a pipeline retried from its first gap
also stays in order. OP_SYNC resets the bridge's SEQ space.
v3 adds stream replay: a BURST_FIXED response carries the WORD INDEX (0..n-1) in ADDR, and
the bridge keeps the words of the most recent BURST_FIXED (n <= STREAM_BUF) in a buffer;
OP_RESEND (ADDR = {burst SEQ, 8'h00, first index}, DATA = count) re-sends words from it
without popping the source again. 0xE9 = that buffer no longer holds the requested burst.
"""
from __future__ import annotations

import math
import struct
from typing import NamedTuple

SOF, EOF = 0xA5, 0x5A
FRAME_LEN = 13
REPLAY_DEPTH = 16             # bridge replay cache, indexed by SEQ & 0xF

OP_READ, OP_WRITE, OP_BURST, OP_BURST_FIXED, OP_SYNC = 0x01, 0x02, 0x03, 0x04, 0x05
OP_RESEND = 0x06
STREAM_BUF = 256             # words of the last BURST_FIXED kept for OP_RESEND
ST_CRC, ST_FRAME, ST_BADOP, ST_SLVERR, ST_DECERR = 0xE1, 0xE2, 0xE3, 0xE4, 0xE5
ST_OVF, ST_DUP, ST_SEQ, ST_GONE = 0xE6, 0xE7, 0xE8, 0xE9
STATUS_NAMES = {ST_CRC: "CRC", ST_FRAME: "FRAME", ST_BADOP: "BADOP", ST_SLVERR: "SLVERR",
                ST_DECERR: "DECERR", ST_OVF: "FIFO_OVERFLOW", ST_DUP: "DUP_BURST",
                ST_SEQ: "OUT_OF_ORDER", ST_GONE: "STREAM_BUF_GONE"}
LINK_FAULTS = (ST_CRC, ST_FRAME, ST_OVF, ST_SEQ)   # the request did not execute: resend it

MAX_BURST = 0xFFFF

# register map of hl_axil_regbank
RAM_BASE = 0x0000_0000
CSR = 0x0001_0000
REG_ID, REG_CLK_HZ, REG_BAUD, REG_CYCLES = CSR + 0x00, CSR + 0x04, CSR + 0x08, CSR + 0x0C
REG_CRC_ERR, REG_FRAME_ERR, REG_FIFO_OVF, REG_CMD_OK = CSR + 0x10, CSR + 0x14, CSR + 0x18, CSR + 0x1C
REG_SCRATCH, REG_DOORBELL, REG_DUP_HITS, REG_BUILD = CSR + 0x20, CSR + 0x24, CSR + 0x28, CSR + 0x2C
REG_EXT0, REG_EXT1 = CSR + 0x30, CSR + 0x34
ID_VALUE = 0x484C_0300
BUILD_NAMES = {0: "quiet", 1: "emi"}


def _table() -> list[int]:
    t = []
    for b in range(256):
        x = b
        for _ in range(8):
            x = ((x << 1) ^ 0x07) & 0xFF if x & 0x80 else (x << 1) & 0xFF
        t.append(x)
    return t


_CRC_T = _table()


def crc8(data: bytes) -> int:
    c = 0
    for b in data:
        c = _CRC_T[c ^ b]
    return c


def pack(seq: int, op: int, addr: int, data: int = 0) -> bytes:
    body = struct.pack(">BBII", seq & 0xFF, op & 0xFF, addr & 0xFFFF_FFFF, data & 0xFFFF_FFFF)
    return bytes([SOF]) + body + bytes([crc8(body), EOF])


class Frame(NamedTuple):
    seq: int
    status: int
    addr: int
    data: int

    @property
    def ok(self) -> bool:
        return self.status & 0xF0 == 0x80


class FrameError(Exception):
    pass


def unpack(raw: bytes) -> Frame:
    if len(raw) != FRAME_LEN:
        raise FrameError(f"short frame ({len(raw)} bytes)")
    if raw[0] != SOF or raw[12] != EOF:
        raise FrameError(f"bad delimiters {raw[0]:02x}/{raw[12]:02x}")
    if crc8(raw[1:11]) != raw[11]:
        raise FrameError("response CRC mismatch")
    return Frame(*struct.unpack(">BBII", raw[1:11]))


class Deframer:
    """Incremental byte -> Frame parser that resynchronises on SOF after garbage.

    `bad_frames` counts corruption EVENTS (one per run of rejected bytes), not every
    byte slid past while re-hunting, so it is a frame-level error count."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.dropped = 0          # bytes discarded while hunting / bad frames
        self.bad_frames = 0
        self._hunting = False

    def feed(self, data: bytes) -> list[Frame | FrameError]:
        self.buf += data
        out: list[Frame | FrameError] = []
        while True:
            i = self.buf.find(SOF)
            if i < 0:
                self.dropped += len(self.buf)
                self.buf.clear()
                return out
            if i:
                self.dropped += i
                del self.buf[:i]
            if len(self.buf) < FRAME_LEN:
                return out
            raw = bytes(self.buf[:FRAME_LEN])
            try:
                out.append(unpack(raw))
                del self.buf[:FRAME_LEN]
                self._hunting = False
            except FrameError as e:
                out.append(e)
                if not self._hunting:
                    self.bad_frames += 1
                    self._hunting = True
                self.dropped += 1
                del self.buf[:1]          # slide one byte and re-hunt


def binom_upper95(k: int, n: int) -> float | None:
    """One-sided 95 % Clopper-Pearson upper bound on a rate after k events in n trials.
    k = 0 gives 1 - 0.05**(1/n) (~3.0/n, the 'rule of three')."""
    if n <= 0:
        return None
    if k >= n:
        return 1.0
    if k == 0:
        return 1.0 - 0.05 ** (1.0 / n)

    def cdf(p: float) -> float:            # P[X <= k | n, p]
        lp, lq = math.log(p), math.log1p(-p)
        s, lc = 0.0, 0.0
        for i in range(k + 1):
            if i:
                lc += math.log(n - i + 1) - math.log(i)
            s += math.exp(lc + i * lp + (n - i) * lq)
        return s

    lo, hi = k / n, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if cdf(mid) > 0.05:
            lo = mid
        else:
            hi = mid
    return hi

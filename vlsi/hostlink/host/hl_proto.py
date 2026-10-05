"""Wire format of the host link (shared by the driver and the cocotb testbench).

12-byte frame both directions, multi-byte fields big-endian:
    [0] SOF 0xA5 | [1] OP/STATUS | [2:6] ADDR | [6:10] DATA | [10] CRC-8 | [11] EOF 0x5A
CRC-8 = poly 0x07, init 0x00, unreflected, over bytes [1:10]. Mirrors rtl/hl_bridge.sv.
"""
from __future__ import annotations

import struct
from typing import NamedTuple

SOF, EOF = 0xA5, 0x5A
FRAME_LEN = 12

OP_READ, OP_WRITE, OP_BURST, OP_BURST_FIXED = 0x01, 0x02, 0x03, 0x04
ST_CRC, ST_FRAME, ST_BADOP, ST_SLVERR, ST_DECERR = 0xE1, 0xE2, 0xE3, 0xE4, 0xE5
STATUS_NAMES = {ST_CRC: "CRC", ST_FRAME: "FRAME", ST_BADOP: "BADOP",
                ST_SLVERR: "SLVERR", ST_DECERR: "DECERR"}

MAX_BURST = 0xFFFF

# register map of hl_axil_regbank
RAM_BASE = 0x0000_0000
CSR = 0x0001_0000
REG_ID, REG_CLK_HZ, REG_BAUD, REG_CYCLES = CSR + 0x00, CSR + 0x04, CSR + 0x08, CSR + 0x0C
REG_CRC_ERR, REG_FRAME_ERR, REG_FIFO_OVF, REG_CMD_OK = CSR + 0x10, CSR + 0x14, CSR + 0x18, CSR + 0x1C
REG_SCRATCH = CSR + 0x20
ID_VALUE = 0x484C_0100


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


def pack(op: int, addr: int, data: int = 0) -> bytes:
    body = struct.pack(">BII", op & 0xFF, addr & 0xFFFF_FFFF, data & 0xFFFF_FFFF)
    return bytes([SOF]) + body + bytes([crc8(body), EOF])


class Frame(NamedTuple):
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
    if raw[0] != SOF or raw[11] != EOF:
        raise FrameError(f"bad delimiters {raw[0]:02x}/{raw[11]:02x}")
    if crc8(raw[1:10]) != raw[10]:
        raise FrameError("response CRC mismatch")
    st, a, d = struct.unpack(">BII", raw[1:10])
    return Frame(st, a, d)


class Deframer:
    """Incremental byte -> Frame parser that resynchronises on SOF after garbage."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.dropped = 0          # bytes discarded while hunting / bad frames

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
            except FrameError as e:
                out.append(e)
                self.dropped += 1
                del self.buf[:1]          # slide one byte and re-hunt

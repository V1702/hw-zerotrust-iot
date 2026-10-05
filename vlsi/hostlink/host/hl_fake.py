"""A behavioural stand-in for the board, at the serial-port API the driver uses.

Executes frames exactly as rtl/hl_bridge.sv + hl_axil_regbank.sv do, and can corrupt
bytes in either direction with probability `p_flip`, so the driver's retry path is
exercised without hardware. Results obtained with it are labelled SIM-HOST, never HW.
"""
from __future__ import annotations

import random

from hl_proto import (CSR, EOF, FRAME_LEN, ID_VALUE, OP_BURST, OP_BURST_FIXED, OP_READ,
                      OP_WRITE, REG_SCRATCH, SOF, ST_BADOP, ST_CRC, ST_DECERR, ST_FRAME,
                      ST_SLVERR, crc8, pack)


class FakeBridge:
    def __init__(self, ram_words: int = 4096, p_flip: float = 0.0, seed: int = 1):
        self.ram = [0] * ram_words
        self.scratch = 0
        self.cycles = 0
        self.p_flip = p_flip
        self.rng = random.Random(seed)
        self.rx = bytearray()     # host -> board, not yet parsed
        self.tx = bytearray()     # board -> host
        self.flips = 0

    # -- serial.Serial surface ------------------------------------------------
    timeout = 0.0
    is_open = True

    @property
    def in_waiting(self) -> int:
        return len(self.tx)

    def write(self, b: bytes) -> int:
        self.rx += self._noise(b)
        self._parse()
        return len(b)

    def read(self, n: int = 1) -> bytes:
        out = bytes(self.tx[:n])
        del self.tx[:n]
        return out

    def reset_input_buffer(self) -> None:
        self.tx.clear()

    def close(self) -> None:
        pass

    # -- model ----------------------------------------------------------------
    def _noise(self, b: bytes) -> bytes:
        if not self.p_flip:
            return b
        out = bytearray(b)
        for i in range(len(out)):
            if self.rng.random() < self.p_flip:
                out[i] ^= 1 << self.rng.randrange(8)
                self.flips += 1
        return bytes(out)

    def _parse(self) -> None:
        while True:
            i = self.rx.find(SOF)
            if i < 0:
                self.rx.clear()
                return
            del self.rx[:i]
            if len(self.rx) < FRAME_LEN:
                return
            f = bytes(self.rx[:FRAME_LEN])
            del self.rx[:FRAME_LEN]
            op, a, d = f[1], int.from_bytes(f[2:6], "big"), int.from_bytes(f[6:10], "big")
            if f[11] != EOF:
                self._resp(ST_FRAME, a, d)
            elif crc8(f[1:10]) != f[10]:
                self._resp(ST_CRC, a, d)
            else:
                self._exec(op, a, d)

    def _resp(self, st: int, a: int, d: int) -> None:
        self.tx += self._noise(pack(st, a, d))

    def _rd(self, a: int) -> tuple[int, int]:
        self.cycles += 37
        if a < len(self.ram) * 4:
            return 0, self.ram[a >> 2]
        regs = {CSR: ID_VALUE, CSR + 4: 100_000_000, CSR + 8: 12_000_000, CSR + 0xC: self.cycles,
                CSR + 0x10: 0, CSR + 0x14: 0, CSR + 0x18: 0, CSR + 0x1C: 0, REG_SCRATCH: self.scratch}
        return (0, regs[a]) if a in regs else (3, 0xDEADBEEF)

    def _exec(self, op: int, a: int, d: int) -> None:
        if op == OP_WRITE:
            if a < len(self.ram) * 4:
                self.ram[a >> 2] = d; r = 0
            elif a == REG_SCRATCH:
                self.scratch = d; r = 0
            else:
                r = 2 if CSR <= a < REG_SCRATCH else 3
            self._resp(self._st(op, r), a, d)
        elif op == OP_READ:
            r, v = self._rd(a)
            self._resp(self._st(op, r), a, v)
        elif op in (OP_BURST, OP_BURST_FIXED) and d & 0xFFFF:
            for _ in range(d & 0xFFFF):
                r, v = self._rd(a)
                self._resp(self._st(op, r), a, v)
                if op == OP_BURST:
                    a += 4
        else:
            self._resp(ST_BADOP, a, d)

    @staticmethod
    def _st(op: int, resp: int) -> int:
        return op | 0x80 if resp < 2 else (ST_SLVERR if resp == 2 else ST_DECERR)

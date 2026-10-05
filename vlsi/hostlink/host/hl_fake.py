"""A behavioural stand-in for the board, at the serial-port API the driver uses.

Executes frames exactly as rtl/hl_bridge.sv + hl_axil_regbank.sv do (wire format v3,
SEQ replay cache, stream replay buffer, DOORBELL side-effect register), and can corrupt bytes in either
direction with probability `p_flip` and drop whole responses with probability `p_drop`,
so the driver's retry and exactly-once paths are exercised without hardware. Results
obtained with it are labelled SIM-HOST, never HW.
"""
from __future__ import annotations

import random

from hl_proto import (CSR, EOF, FRAME_LEN, ID_VALUE, OP_BURST, OP_BURST_FIXED, OP_READ,
                      OP_RESEND, OP_SYNC, OP_WRITE, STREAM_BUF, ST_GONE, REG_DOORBELL, REG_SCRATCH, REPLAY_DEPTH, SOF,
                      ST_BADOP, ST_CRC, ST_DECERR, ST_DUP, ST_FRAME, ST_SEQ, ST_SLVERR,
                      crc8, pack)


class FakeBridge:
    def __init__(self, ram_words: int = 4096, p_flip: float = 0.0, p_drop: float = 0.0,
                 seed: int = 1, build_id: int = 0):
        self.ram = [0] * ram_words
        self.scratch = 0
        self.doorbell = 0
        self.dup_hits = 0
        self.crc_err = 0
        self.frame_err = 0
        self.cycles = 0
        self.build_id = build_id
        self.p_flip = p_flip
        self.p_drop = p_drop
        self.rng = random.Random(seed)
        self.rx = bytearray()     # host -> board, not yet parsed
        self.tx = bytearray()     # board -> host
        self.cache: dict[int, tuple[int, int, int, int]] = {}   # slot -> (seq, st, addr, data)
        self.exp_seq: int | None = None                           # None after reset: any
        self.sb: list[int] = []                                    # stream replay buffer
        self.sb_seq = -1
        self.flips = 0
        self.drops = 0

    # -- serial.Serial surface ------------------------------------------------
    timeout = 0.0
    is_open = True

    @property
    def in_waiting(self) -> int:
        return len(self.tx)

    def write(self, b: bytes) -> int:
        # Separate host writes are >> 64 bit-times apart (USB turnaround), so the RTL's
        # mid-frame idle timeout (hl_bridge IDLE_TO) has already dropped any partial frame.
        # Without this, a misaligned parse can lock onto a SEQ byte of 0xA5 (= SOF) forever.
        self.rx.clear()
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
            seq, op = f[1], f[2]
            a, d = int.from_bytes(f[3:7], "big"), int.from_bytes(f[7:11], "big")
            if f[12] != EOF:
                self.frame_err += 1
                self._resp(seq, ST_FRAME, a, d)
            elif crc8(f[1:11]) != f[11]:
                self.crc_err += 1
                self._resp(seq, ST_CRC, a, d)
            elif op == OP_SYNC:
                self.cache.clear()
                self.exp_seq = (seq + 1) & 0xFF
                self._resp(seq, OP_SYNC | 0x80, a, d)
            else:
                hit = self.cache.get(seq % REPLAY_DEPTH)
                if hit and hit[0] == seq:
                    self.dup_hits += 1
                    self._resp(*hit)
                elif self.exp_seq is not None and seq != self.exp_seq:
                    self._resp(seq, ST_SEQ, a, d)
                else:
                    self.exp_seq = (seq + 1) & 0xFF
                    self._exec(seq, op, a, d)

    def _resp(self, seq: int, st: int, a: int, d: int) -> None:
        if self.p_drop and self.rng.random() < self.p_drop:
            self.drops += 1
            return
        self.tx += self._noise(pack(seq, st, a, d))

    def _cache(self, seq: int, st: int, a: int, d: int) -> None:
        self.cache[seq % REPLAY_DEPTH] = (seq, st, a, d)

    def _rd(self, a: int) -> tuple[int, int]:
        self.cycles += 37
        if a < len(self.ram) * 4:
            return 0, self.ram[a >> 2]
        regs = {CSR: ID_VALUE, CSR + 4: 100_000_000, CSR + 8: 12_000_000, CSR + 0xC: self.cycles,
                CSR + 0x10: self.crc_err, CSR + 0x14: self.frame_err, CSR + 0x18: 0,
                CSR + 0x1C: 0, REG_SCRATCH: self.scratch, REG_DOORBELL: self.doorbell,
                CSR + 0x28: self.dup_hits, CSR + 0x2C: self.build_id,
                CSR + 0x30: self.cycles // 50 if self.build_id else 0, CSR + 0x34: 0}
        return (0, regs[a]) if a in regs else (3, 0xDEADBEEF)

    def _exec(self, seq: int, op: int, a: int, d: int) -> None:
        if op == OP_WRITE:
            if a < len(self.ram) * 4:
                self.ram[a >> 2] = d; r = 0
            elif a == REG_SCRATCH:
                self.scratch = d; r = 0
            elif a == REG_DOORBELL:
                self.doorbell += 1; r = 0
            else:
                r = 2 if CSR <= a < CSR + 0x38 else 3
            self._cache(seq, self._st(op, r), a, d)
            self._resp(seq, self._st(op, r), a, d)
        elif op == OP_READ:
            r, v = self._rd(a)
            self._cache(seq, self._st(op, r), a, v)
            self._resp(seq, self._st(op, r), a, v)
        elif op == OP_BURST and d & 0xFFFF:
            self._cache(seq, ST_DUP, a, d)
            for _ in range(d & 0xFFFF):
                r, v = self._rd(a)
                self._resp(seq, self._st(op, r), a, v)
                a += 4
        elif op == OP_BURST_FIXED and 0 < d & 0xFFFF <= STREAM_BUF:
            self._cache(seq, ST_DUP, a, d)
            self.sb, self.sb_seq = [], seq
            for i in range(d & 0xFFFF):
                r, v = self._rd(a)
                self.sb.append(v)
                self._resp(seq, self._st(op, r), i, v)
        elif op == OP_RESEND:
            i, n = a & 0xFFFF, d & 0xFFFF
            if self.sb and a >> 24 == self.sb_seq and (a >> 16) & 0xFF == 0 and n                     and i + n <= len(self.sb):
                self._cache(seq, ST_DUP, a, d)
                for j in range(i, i + n):
                    self._resp(seq, OP_RESEND | 0x80, j, self.sb[j])
            else:
                self._cache(seq, ST_GONE, a, d)
                self._resp(seq, ST_GONE, a, d)
        else:
            self._cache(seq, ST_BADOP, a, d)
            self._resp(seq, ST_BADOP, a, d)

    @staticmethod
    def _st(op: int, resp: int) -> int:
        return op | 0x80 if resp < 2 else (ST_SLVERR if resp == 2 else ST_DECERR)

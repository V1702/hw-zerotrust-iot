"""A live-register stand-in for the R3 board behind the HostLink interface, on a virtual clock (C-36 test plan §2).

It models what r3_core.sv's read decode gives the session: cyc[31:0] / cyc[47:32] decoded live with no latch,
wl_en driving ops_done, a 64-entry freeze ring of contiguous records, SLVERR on diag reads while diag_open is
clear, sticky ALARM / margin counters, STATUS QUARANTINED with CM on. Every bus access advances the virtual
clock. The real HwIO / R3Board / D.burst / frozen_window / DL.compact code runs over it. Not modelled: the FTDI
driver, pyserial, Vivado and JTAG timing. SW tier, never evidence of the board."""
from __future__ import annotations

import struct
import time

from vlsi.r3.host import r3_hw, r3_session as R

CLK = 25e6
M32 = 1 << 32
OP_CLKS = 500                       # clks per op while the workload runs
ACCESS_S, BLOCK_S = 0.001, 0.010    # virtual time per register access / per block read
X = 330                             # every window x; b0 = 14 * 330 = 4620


class Board:
    """Board state, shared by every link opened to it (a reopen sees the same counters)."""

    def __init__(self, t: float = 1000.0, cyc_off_s: float = 0.64, tear: bool = False):
        self.t = t                                   # virtual seconds
        self.cyc0 = -int((t - cyc_off_s) * CLK)      # configured cyc_off_s before t: cyc = (t - t_cfg) * CLK
        self.tear = tear                             # push the clock across a low-word carry between word reads
        self.wl, self.ops, self.t_on, self.ops_on = False, 64, t, 64
        self.diag_open, self.alarm_cnt, self.margin_cnt, self.state = True, 0, 0, 7
        self.fail_next: list[BaseException] = []     # raised by the next accesses, one each
        self.dead = False                            # every access on an open handle fails until a reopen
        self.links = 0
        self.tears = 0
        self.events: list[tuple[float, object]] = []  # (virtual t, fn(board)), run in time order at the next access
        self.down_until = 0.0                        # every access fails before this virtual time (a USB stall)
        self.frozen = False                          # fz_status bit 31: the ring froze (margin_q / ALARM)
        self.stuck_wl = False                        # a workload-off write that does not take
        self.sysmon_start_s = 0.0                    # virtual time a new Sysmon (Vivado start + connect) costs

    # ------------------------------------------------------------------ virtual time
    def sleep(self, s: float) -> None:
        self.t += max(s, 0.0)

    def cyc(self) -> int:
        return int(self.t * CLK) + self.cyc0

    def _settle(self) -> None:
        if self.wl:
            self.ops = self.ops_on + int((self.t - self.t_on) * CLK / OP_CLKS)

    def record(self, j: int) -> list[int]:
        """Freeze-ring record of op j (r3_core fz_mem layout, decoded by r3_ref.freeze_record)."""
        c = int(self.t_on * CLK) + self.cyc0 + (j - self.ops_on + 1) * OP_CLKS
        xs = [X] * 14
        w = [j & 0xFFFFFFFF, c % M32, (c // M32) << 16 | 0x3FFF]
        w += [xs[2 * i] << 16 | xs[2 * i + 1] for i in range(7)]
        w += [sum(xs), 0, 0, self.state << 12 | 14, 0, j & 0xFFFFFFFF]
        return w


class Link:
    """One open host-link handle (HostLink's read_reg / write_reg / read_block / transact_many / close)."""

    def __init__(self, board: Board):
        self.bd, self.closed, self.stats = board, False, {}
        board.links += 1
        board.dead = False                            # a fresh open after a USB re-enumeration works

    def _access(self, s: float = ACCESS_S) -> None:
        bd = self.bd
        bd.events.sort(key=lambda e: e[0])
        while bd.events and bd.events[0][0] <= bd.t:
            bd.events.pop(0)[1](bd)
        if bd.t < bd.down_until:
            bd.t += s
            raise OSError("WriteFile failed (USB stall)")
        if self.closed or bd.dead:
            raise OSError("ClearCommError failed (the handle is dead)")
        if bd.fail_next:
            raise bd.fail_next.pop(0)
        bd.t += s
        bd._settle()

    def read_reg(self, a: int) -> int:
        from hl_driver import HLBusError
        from hl_proto import Frame, ST_SLVERR
        self._access()
        bd = self.bd
        if a == r3_hw.R_CYC_LO:
            c = bd.cyc()
            if bd.tear and c % M32 > M32 - int(0.6 * CLK):
                bd.t += 0.7                          # the low word wraps before the high word is read
                bd.tears += 1
            return c % M32
        if a == r3_hw.R_CYC_HI:
            return bd.cyc() // M32 & 0xFFFF
        if a in (r3_hw.R_FZ_STATUS, r3_hw.R_FZ_COUNT) and not bd.diag_open:
            raise HLBusError(Frame(0, ST_SLVERR, a, 0))
        return {r3_hw.R_ID: r3_hw.ID_VAL, r3_hw.R_STATUS: (1 << 31) | bd.state, r3_hw.R_OPS: bd.ops & 0xFFFFFFFF,
                r3_hw.R_FUC: 0, r3_hw.R_ALARM_CNT: bd.alarm_cnt, r3_hw.R_MARGIN_CNT: bd.margin_cnt,
                r3_hw.R_DIAG: int(bd.diag_open), r3_hw.R_FZ_STATUS: bd.frozen << 31 | bd.ops % 64,
                r3_hw.R_FZ_COUNT: bd.ops, r3_hw.R_WL: int(bd.wl)}.get(a, 0)

    def write_reg(self, a: int, v: int) -> None:
        self._access()
        bd = self.bd
        if a == r3_hw.R_WL and bool(v & 1) != bd.wl and not (bd.stuck_wl and bd.wl):
            bd._settle()
            bd.wl = bool(v & 1)
            if bd.wl:
                bd.t_on, bd.ops_on = bd.t, bd.ops

    def read_block(self, a: int, n: int) -> list[int]:
        self._access(BLOCK_S)
        bd = self.bd
        assert a == r3_hw.R_FZ and n == 1024, (hex(a), n)
        assert bd.ops - bd.ops_on >= 64, "a burst shorter than 64 ops"
        words = [0] * 1024
        for j in range(bd.ops - 64, bd.ops):
            words[16 * (j % 64):16 * (j % 64) + 16] = bd.record(j)
        return words

    def transact_many(self, reqs):
        raise AssertionError("no control frames during a session")

    def close(self) -> None:
        self.closed = True


class Sysmon:
    """regime_char.Sysmon stand-in: die T 40 degC. `board.sysmon_fail` failed reads; `board.vivado_dead` fails every
    read of this instance (a dead Vivado) until a new instance is made."""

    made = 0

    def __init__(self, board: Board):
        self.bd, self.dead = board, False
        Sysmon.made += 1

    def read(self):
        self.bd.t += 0.015
        if self.dead or getattr(self.bd, "vivado_dead", False):
            self.dead = True
            self.bd.vivado_dead = False
            raise TimeoutError("sysmon: no reply")
        if getattr(self.bd, "sysmon_fail", 0):
            self.bd.sysmon_fail -= 1
            raise RuntimeError("sysmon: read failed")
        return (self.bd.t, 40.0, 1.0)

    def kill(self):
        self.dead = True

    def close(self):
        self.dead = True


def install(monkeypatch, board: Board) -> None:
    """Route every board path of the session to `board`: R3Board.open (attach / recover), Sysmon, and time.sleep
    (D.burst, HwIO.wait) on the virtual clock."""
    from vlsi.r3.host import regime_char
    monkeypatch.setattr(r3_hw.R3Board, "open", classmethod(lambda cls: cls(Link(board))))
    monkeypatch.setattr(regime_char, "Sysmon", lambda *a, **k: (board.sleep(board.sysmon_start_s), Sysmon(board))[1])
    monkeypatch.setattr(time, "sleep", board.sleep)


def hwio(board: Board, head: str = "0" * 40, clock=None) -> R.HwIO:
    """A HwIO on the fake board, attached as after programming; the host-side identity and git calls answer as on a
    good host. program() returns t0 on the session clock (`clock`, default the board's virtual time), as
    HwIO.program returns steady_clock()."""
    io = R.HwIO.__new__(R.HwIO)
    io.R = None
    io.b = r3_hw.R3Board.open()
    io.sm = Sysmon(board)
    io.serial = lambda: R.SERIAL
    io.bitstream_sha = lambda: R.BITSTREAM_SHA
    io.head = lambda: head
    io.clock = clock or (lambda: board.t)
    io.program = lambda: io.clock()
    return io

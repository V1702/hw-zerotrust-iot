"""Host driver for the Nexys A7 UART -> AXI4-Lite bridge (rtl/hl_bridge.sv).

Talks to the FT2232 channel-B COM port directly (pyserial), never through Vivado.

    from hl_driver import HostLink
    with HostLink("COM5") as hl:              # or HostLink.auto()
        hl.write_reg(0x10, 0xCAFEF00D)
        assert hl.read_reg(0x10) == 0xCAFEF00D
        words = hl.read_block(0x0, 1024)
        hl.stream_in(lambda ws: len(ws) and False)  # see stream_in

Recovery discipline: every response is CRC-checked and address-matched. A CRC/framing
fault on either direction, a timeout, or a short read flushes the port and re-sends the
affected requests (all ops except BURST_FIXED are idempotent). A definitive bus error
(SLVERR/DECERR/BADOP) is NOT retried; it raises HLBusError.

LATENCY NOTE: the FTDI VCP driver holds short reads for its "latency timer" (default
16 ms) before shipping them over USB. A 12-byte response never fills a USB packet, so
every single access pays that timer. Set it to 1 ms (Device Manager -> the COM port ->
Port Settings -> Advanced -> Latency Timer) or per-access latency cannot meet 5 ms.
`ftdi_latency_timer_ms()` reads the current value from the registry.
"""
from __future__ import annotations

import sys
import time
from typing import Callable, Iterable, Sequence

import serial
from serial.tools import list_ports

from hl_proto import (FRAME_LEN, MAX_BURST, OP_BURST, OP_BURST_FIXED, OP_READ, OP_WRITE,
                      REG_CYCLES, ST_CRC, ST_FRAME, STATUS_NAMES, Deframer, Frame,
                      FrameError, pack)

FTDI_VID, FT2232_PID = 0x0403, 0x6010


class HLError(Exception):
    """Link could not deliver a transaction within the retry budget."""


class HLBusError(HLError):
    """The bridge answered, and the answer is a bus/protocol error (not retried)."""

    def __init__(self, frame: Frame):
        super().__init__(f"bus error {STATUS_NAMES.get(frame.status, hex(frame.status))} "
                         f"at 0x{frame.addr:08x}")
        self.frame = frame


class HostLink:
    def __init__(self, port: str, baud: int = 12_000_000, timeout: float = 0.05,
                 retries: int = 5, window: int = 16, ser: serial.Serial | None = None):
        self.baud = baud
        self.timeout = timeout
        self.retries = retries
        self.window = window          # must not exceed the bridge's command FIFO depth
        self.ser = ser or serial.Serial(port, baud, timeout=0.002, write_timeout=1.0)
        if hasattr(self.ser, "set_buffer_size"):
            self.ser.set_buffer_size(rx_size=1 << 20, tx_size=1 << 16)
        self.deframer = Deframer()
        self.stats = {"retries": 0, "crc_or_frame_faults": 0, "timeouts": 0,
                      "frames_tx": 0, "frames_rx": 0}
        self.flush()

    # ------------------------------------------------------------------ plumbing
    @classmethod
    def auto(cls, **kw) -> "HostLink":
        port = find_port()
        if port is None:
            raise HLError("no FT2232 channel-B COM port found (is the Nexys A7 attached?)")
        return cls(port, **kw)

    def close(self) -> None:
        self.ser.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def flush(self) -> None:
        """Let in-flight responses land, then discard them and any partial frame."""
        time.sleep(0.002 + 20 * FRAME_LEN * 10 / self.baud)
        self.ser.reset_input_buffer()
        self.deframer = Deframer()

    def _wire_time(self, n_frames: int) -> float:
        return n_frames * FRAME_LEN * 10 / self.baud

    def _collect(self, n: int, deadline_s: float) -> tuple[list[Frame], bool]:
        """Read until n good frames arrive; returns (frames, clean)."""
        got: list[Frame] = []
        clean = True
        end = time.perf_counter() + deadline_s
        while len(got) < n:
            chunk = self.ser.read(max(1, min(self.ser.in_waiting, (n - len(got)) * FRAME_LEN)))
            if chunk:
                for f in self.deframer.feed(chunk):
                    if isinstance(f, FrameError):
                        clean = False
                    else:
                        got.append(f)
            elif time.perf_counter() > end:
                self.stats["timeouts"] += 1
                return got, False
        self.stats["frames_rx"] += len(got)
        return got, clean

    def _run(self, reqs: Sequence[tuple[int, int, int]], expect: Sequence[tuple[int, int]]
             ) -> list[Frame]:
        """Send reqs back-to-back, expect len(expect) responses with (status_op, addr).

        Retries the whole group on any link fault. Caller keeps len(reqs) <= window.
        """
        payload = b"".join(pack(*r) for r in reqs)
        for attempt in range(self.retries + 1):
            if attempt:
                self.stats["retries"] += 1
                self.flush()
            self.ser.write(payload)
            self.stats["frames_tx"] += len(reqs)
            frames, clean = self._collect(len(expect), self.timeout + 2 * self._wire_time(len(expect)))
            if not clean:
                self.stats["crc_or_frame_faults"] += 1
            if not clean or len(frames) != len(expect):
                continue
            link_fault = False
            for f, (op, addr) in zip(frames, expect):
                if f.status in (ST_CRC, ST_FRAME):          # the bridge saw OUR frame corrupt
                    link_fault = True
                    self.stats["crc_or_frame_faults"] += 1
                    break
                if f.ok and (f.status != (op | 0x80) or f.addr != addr):
                    link_fault = True                       # out of step: resync and redo
                    break
            if link_fault:
                continue
            for f in frames:
                if not f.ok:
                    raise HLBusError(f)
            return frames
        raise HLError(f"gave up after {self.retries} retries ({len(reqs)} requests at "
                      f"0x{reqs[0][1]:08x})")

    # ------------------------------------------------------------------ API
    def read_reg(self, addr: int) -> int:
        return self._run([(OP_READ, addr, 0)], [(OP_READ, addr)])[0].data

    def write_reg(self, addr: int, data: int) -> None:
        self._run([(OP_WRITE, addr, data)], [(OP_WRITE, addr)])

    def transact_many(self, reqs: Iterable[tuple[int, int, int]]) -> list[Frame]:
        """Pipelined single READ/WRITE requests, `window` in flight. Order preserved."""
        reqs = list(reqs)
        out: list[Frame] = []
        for i in range(0, len(reqs), self.window):
            grp = reqs[i:i + self.window]
            out += self._run(grp, [(op, a) for op, a, _ in grp])
        return out

    def read_block(self, addr: int, n: int, chunk: int = 4096) -> list[int]:
        """n consecutive words from addr, one BURST request per chunk.

        Responses are address-tagged, so a fault mid-burst keeps the good prefix and
        re-requests only from the first missing word; the retry budget is per stall.
        """
        out: list[int] = []
        stalls = 0
        while n > 0:
            k = min(n, chunk, MAX_BURST)
            self.ser.write(pack(OP_BURST, addr, k))
            self.stats["frames_tx"] += 1
            frames, clean = self._collect(k, self.timeout + 2 * self._wire_time(k))
            got = 0
            for f in frames:
                if f.status != (OP_BURST | 0x80) or f.addr != addr + 4 * got:
                    if f.status not in (ST_CRC, ST_FRAME) and not f.ok and f.addr == addr + 4 * got:
                        raise HLBusError(f)
                    clean = False
                    break
                out.append(f.data)
                got += 1
            addr += 4 * got
            n -= got
            if got == k and clean:
                stalls = 0
                continue
            self.stats["crc_or_frame_faults"] += 0 if clean else 1
            stalls = 0 if got else stalls + 1
            if stalls > self.retries:
                raise HLError(f"block read stalled at 0x{addr:08x}")
            self.stats["retries"] += 1
            self.flush()
        return out

    def stream_in(self, callback: Callable[[list[int]], bool | None], addr: int = REG_CYCLES,
                  chunk: int = 256, max_words: int | None = None) -> int:
        """Repeatedly read `addr` (a FIFO pop port or live counter) in BURST_FIXED chunks,
        handing each chunk's good words to callback. Stops when callback returns False or
        max_words is reached. Returns words delivered.

        NOT retried: a pop is not idempotent, so a word whose response was corrupted is
        gone. Those are counted in stats["stream_lost"] instead of being hidden."""
        total = 0
        self.stats.setdefault("stream_lost", 0)
        while max_words is None or total < max_words:
            k = chunk if max_words is None else min(chunk, max_words - total)
            self.ser.write(pack(OP_BURST_FIXED, addr, k))
            self.stats["frames_tx"] += 1
            frames, _ = self._collect(k, self.timeout + 2 * self._wire_time(k))
            words = [f.data for f in frames if f.status == (OP_BURST_FIXED | 0x80) and f.addr == addr]
            if len(frames) < k:
                self.flush()
            self.stats["stream_lost"] += k - len(words)
            total += len(words)
            if callback(words) is False:
                break
        return total


# ---------------------------------------------------------------------- discovery
def find_port() -> str | None:
    """The FT2232's channel B (channel A is the JTAG Vivado uses)."""
    cands = [p for p in list_ports.comports() if p.vid == FTDI_VID and p.pid == FT2232_PID]
    for p in cands:
        if (p.serial_number or "").upper().endswith("B") or "MI_01" in (p.hwid or ""):
            return p.device
    return cands[-1].device if cands else None


def ftdi_latency_timer_ms(port: str) -> int | None:
    """Windows FTDI VCP latency timer for `port`, or None if not found / not Windows."""
    if sys.platform != "win32":
        return None
    import winreg
    root = r"SYSTEM\CurrentControlSet\Enum\FTDIBUS"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as k:
            i = 0
            while True:
                try:
                    dev = winreg.EnumKey(k, i)
                except OSError:
                    return None
                i += 1
                try:
                    with winreg.OpenKey(k, dev + r"\0000\Device Parameters") as p:
                        if winreg.QueryValueEx(p, "PortName")[0].upper() == port.upper():
                            return int(winreg.QueryValueEx(p, "LatencyTimer")[0])
                except OSError:
                    continue
    except OSError:
        return None

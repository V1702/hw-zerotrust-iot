"""Host driver for the Nexys A7 UART -> AXI4-Lite bridge (rtl/hl_bridge.sv, wire format v3).

Talks to the FT2232 channel-B COM port directly (pyserial), never through Vivado.

    from hl_driver import HostLink
    with HostLink("COM5") as hl:              # or HostLink.auto()
        hl.write_reg(0x10, 0xCAFEF00D)
        assert hl.read_reg(0x10) == 0xCAFEF00D
        words = hl.read_block(0x0, 1024)
        hl.stream_in(lambda ws: len(ws) and False)  # see stream_in

Recovery discipline. Every request carries an 8-bit SEQ and every response echoes it, so
responses are matched by SEQ (and address), never by arrival order. A request that is not
answered cleanly - response CRC/framing fault, timeout, or the bridge reporting OUR frame
corrupt (E1/E2) or dropped by a full FIFO (E6) - is re-sent with the SAME SEQ. The bridge
replays the cached answer for a SEQ it already executed, so a retry after a lost
acknowledgement does NOT fire a side-effect register twice. The bridge also executes a new
SEQ only in order (else 0xE8, not executed), so resending everything from the first
unanswered SEQ (go-back-N) can never let a pipelined READ overtake a lost WRITE. At most
`window` (<= 16, the bridge's replay depth) requests are outstanding. The link is SYNCed
(bridge SEQ space reset) on open and after any abandoned transaction. A definitive bus error (SLVERR/DECERR/
BADOP) is not retried; it raises HLBusError.

Nothing is hidden behind the retries: `stats` keeps the raw fault counts (see STAT_KEYS),
and a transaction the retry budget could not deliver raises HLError and is counted in
stats["unrecovered"].

LATENCY NOTE: the FTDI VCP driver holds short reads for its "latency timer" (default
16 ms) before shipping them over USB. A 13-byte response never fills a USB packet, so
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

from hl_proto import (FRAME_LEN, LINK_FAULTS, MAX_BURST, OP_BURST, OP_BURST_FIXED, OP_READ,
                      OP_RESEND, OP_SYNC, OP_WRITE, REG_CYCLES, REPLAY_DEPTH, STREAM_BUF,
                      ST_CRC, ST_DUP, ST_FRAME,
                      ST_OVF, ST_SEQ, STATUS_NAMES, Deframer, Frame, FrameError, pack)

FTDI_VID, FT2232_PID = 0x0403, 0x6010

STAT_KEYS = {
    "frames_tx": "request frames written (including re-sends)",
    "frames_rx": "good response frames received",
    "req_crc_reported": "bridge answered E1: it received one of our frames with a bad CRC",
    "req_frame_reported": "bridge answered E2: it received one of our frames with a bad EOF",
    "fifo_overflow_reported": "bridge answered E6: its command FIFO was full, frame dropped",
    "out_of_order_reported": "bridge answered E8: an earlier SEQ was missing, frame dropped",
    "resp_corrupt": "response frames that failed CRC/delimiters on the host (events)",
    "resp_missing": "requests whose response never arrived before the deadline",
    "stale_responses": "well-formed responses for a SEQ not outstanding (late/duplicate)",
    "seq_addr_mismatch": "a response with a pending SEQ but the wrong address",
    "timeouts": "collection deadlines that expired",
    "retries": "re-send rounds",
    "unrecovered": "transactions abandoned after the retry budget (HLError)",
    "syncs": "SYNC exchanges (link open + after each abandoned transaction)",
    "stream_frames_expected": "stream_in words requested (one response frame each)",
    "stream_missing_first_pass": "stream_in words whose first response was lost or corrupt",
    "stream_resend_requests": "RESEND requests sent to recover them from the bridge buffer",
    "stream_lost": "stream_in words NOT recovered even by RESEND (a real loss)",
}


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
        if not 1 <= window <= REPLAY_DEPTH:
            raise ValueError(f"window must be 1..{REPLAY_DEPTH} (the bridge's replay depth)")
        self.baud = baud
        self.timeout = timeout
        self.retries = retries
        self.window = window
        self.ser = ser or serial.Serial(port, baud, timeout=0.002, write_timeout=1.0)
        if hasattr(self.ser, "set_buffer_size"):
            self.ser.set_buffer_size(rx_size=1 << 20, tx_size=1 << 16)
        self.deframer = Deframer()
        self._bad_base = 0
        self.seq = 0
        self.stats = {k: 0 for k in STAT_KEYS}
        self.flush()
        self.sync()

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

    def next_seq(self) -> int:
        s = self.seq
        self.seq = (self.seq + 1) & 0xFF
        return s

    def sync(self) -> None:
        """Reset the bridge's SEQ space (clears its replay cache; our next SEQ is expected)."""
        for _ in range(self.retries + 1):
            s = self.next_seq()
            self.stats["syncs"] += 1
            self.send_raw([(s, OP_SYNC, 0, 0)])
            if any(f.seq == s and f.status == (OP_SYNC | 0x80)
                   for f in self.collect(1, self.timeout, want=lambda f: f.seq == s)):
                return
            self.flush()
        raise HLError("no answer to SYNC (board not programmed with hl_top/hl_emi_top?)")

    def _abandon(self, msg: str) -> HLError:
        self.stats["unrecovered"] += 1
        self.flush()
        try:
            self.sync()
        except HLError:
            pass
        return HLError(msg)

    def _sync_bad(self) -> None:
        self.stats["resp_corrupt"] += self.deframer.bad_frames - self._bad_base
        self._bad_base = self.deframer.bad_frames

    def flush(self) -> None:
        """Let in-flight responses land, then discard them and any partial frame."""
        time.sleep(0.002 + 20 * FRAME_LEN * 10 / self.baud)
        self.ser.reset_input_buffer()
        self._sync_bad()
        self.deframer = Deframer()
        self._bad_base = 0

    def _wire_time(self, n_frames: int) -> float:
        return n_frames * FRAME_LEN * 10 / self.baud

    def send_raw(self, frames: Sequence[tuple[int, int, int, int]]) -> None:
        """Write (seq, op, addr, data) frames as-is. For tests; the API calls use _run."""
        self.ser.write(b"".join(pack(*f) for f in frames))
        self.stats["frames_tx"] += len(frames)

    def collect(self, n: int, deadline_s: float, want: Callable[[Frame], bool] | None = None
                ) -> list[Frame]:
        """Read until n frames satisfying `want` arrive or the deadline passes.
        Frames failing `want` are returned too (the caller classifies them)."""
        got: list[Frame] = []
        hits = 0
        end = time.perf_counter() + deadline_s
        while hits < n:
            chunk = self.ser.read(max(1, min(self.ser.in_waiting, (n - hits) * FRAME_LEN)))
            if chunk:
                for f in self.deframer.feed(chunk):
                    if isinstance(f, FrameError):
                        continue
                    got.append(f)
                    self.stats["frames_rx"] += 1
                    if want is None or want(f):
                        hits += 1
            elif time.perf_counter() > end:
                self.stats["timeouts"] += 1
                break
        self._sync_bad()
        return got

    def _classify_fault(self, st: int) -> None:
        if st == ST_CRC:
            self.stats["req_crc_reported"] += 1
        elif st == ST_FRAME:
            self.stats["req_frame_reported"] += 1
        elif st == ST_OVF:
            self.stats["fifo_overflow_reported"] += 1
        elif st == ST_SEQ:
            self.stats["out_of_order_reported"] += 1

    def _run(self, reqs: Sequence[tuple[int, int, int]]) -> list[Frame]:
        """Single READ/WRITE requests (len <= window), answered exactly once each.
        Returns the responses in request order. The retry budget is per stall: it resets
        whenever an attempt gets at least one new answer."""
        assert len(reqs) <= self.window
        pend = {self.next_seq(): r for r in reqs}
        order = list(pend)
        done: dict[int, Frame] = {}
        stalls, first = 0, True
        while stalls <= self.retries:
            if not first:
                self.stats["retries"] += 1
                self.flush()
            first = False
            before = len(done)
            todo = [s for s in order if s not in done]
            self.send_raw([(s, *pend[s]) for s in todo])
            waiting, answered = set(todo), set()

            def want(f: Frame) -> bool:          # one hit per outstanding SEQ
                if f.seq in waiting and f.seq not in answered:
                    answered.add(f.seq)
                    return True
                return False

            for f in self.collect(len(todo), self.timeout + 2 * self._wire_time(len(todo)), want):
                if f.seq not in waiting:
                    self.stats["stale_responses"] += 1
                    continue
                op, addr, _ = pend[f.seq]
                if f.status in LINK_FAULTS:
                    self._classify_fault(f.status)        # not executed: resend same SEQ
                    continue
                if f.addr != addr or (f.ok and f.status != (op | 0x80)):
                    self.stats["seq_addr_mismatch"] += 1
                    continue
                done[f.seq] = f
                waiting.discard(f.seq)
            if len(done) == len(order):
                for s in order:
                    if not done[s].ok:
                        raise HLBusError(done[s])
                return [done[s] for s in order]
            self.stats["resp_missing"] += len(waiting - answered)
            stalls = 0 if len(done) > before else stalls + 1
        raise self._abandon(f"gave up after {self.retries} stalled retries ({len(reqs)} requests "
                            f"at 0x{reqs[0][1]:08x})")

    # ------------------------------------------------------------------ API
    def read_reg(self, addr: int) -> int:
        return self._run([(OP_READ, addr, 0)])[0].data

    def write_reg(self, addr: int, data: int) -> None:
        self._run([(OP_WRITE, addr, data)])

    def transact_many(self, reqs: Iterable[tuple[int, int, int]]) -> list[Frame]:
        """Pipelined single READ/WRITE requests, `window` in flight. Order preserved."""
        reqs = list(reqs)
        out: list[Frame] = []
        for i in range(0, len(reqs), self.window):
            out += self._run(reqs[i:i + self.window])
        return out

    def _burst(self, op: int, addr: int, n: int) -> tuple[int, list[Frame]]:
        """One BURST/BURST_FIXED request, executed at most once. Returns its good response
        frames in arrival order (possibly a partial set: those whose responses were lost
        are NOT re-read here, because the request already executed).

        A request that did not execute (E1/E2/E6/E8, or no answer at all) is re-sent
        with the SAME SEQ; if the bridge then answers E7 the first send had executed and
        all of its responses were lost, so no frames are returned. Returns (SEQ, frames)."""
        s = self.next_seq()
        for attempt in range(self.retries + 1):
            if attempt:
                self.stats["retries"] += 1
                self.flush()
            self.send_raw([(s, op, addr, n)])
            mine = []
            for f in self.collect(n, self.timeout + 2 * self._wire_time(n),
                                  want=lambda f: f.seq == s):
                if f.seq != s:
                    self.stats["stale_responses"] += 1
                else:
                    mine.append(f)
            good = [f for f in mine if f.status == (op | 0x80)]
            if good:
                return s, good
            if any(f.status == ST_DUP for f in mine):
                return s, []
            for f in mine:
                if f.status in LINK_FAULTS:
                    self._classify_fault(f.status)
                else:
                    raise HLBusError(f)
            if not mine:
                self.stats["resp_missing"] += 1
        raise self._abandon(f"burst at 0x{addr:08x} not accepted after {self.retries} retries")

    def read_block(self, addr: int, n: int, chunk: int = 4096) -> list[int]:
        """n consecutive words from addr, one BURST request per chunk.

        Responses are SEQ- and address-tagged, so a fault mid-burst keeps the good
        prefix and re-requests only from the first missing word, as a NEW request (a
        burst is not replayable). The retry budget is per stall."""
        out: list[int] = []
        stalls = 0
        while n > 0:
            k = min(n, chunk, MAX_BURST)
            got = 0
            for f in self._burst(OP_BURST, addr, k)[1]:
                if f.addr != addr + 4 * got:
                    break                       # a response in the middle was lost
                out.append(f.data)
                got += 1
            addr += 4 * got
            n -= got
            if got == k:
                stalls = 0
                continue
            self.stats["resp_missing"] += 1
            stalls = 0 if got else stalls + 1
            if stalls > self.retries:
                raise self._abandon(f"block read stalled at 0x{addr:08x}")
            self.stats["retries"] += 1
            self.flush()
        return out

    def stream_in(self, callback: Callable[[list[int]], bool | None], addr: int = REG_CYCLES,
                  chunk: int = STREAM_BUF, max_words: int | None = None) -> int:
        """Repeatedly read `addr` (a FIFO pop port or live counter) in BURST_FIXED chunks,
        handing each chunk's words to callback in order. Stops when callback returns False
        or max_words is reached. Returns words delivered.

        Each response carries its word index. A word whose response was lost is fetched
        again with RESEND from the bridge's stream buffer, which holds the words this
        burst popped: the source is never popped twice and nothing is lost. Only a word
        that still cannot be recovered within the retry budget (per stall) is counted in
        stats["stream_lost"] and skipped; verify_hl.py fails on any."""
        assert 1 <= chunk <= STREAM_BUF
        total = 0
        while max_words is None or total < max_words:
            k = chunk if max_words is None else min(chunk, max_words - total)
            bseq, frames = self._burst(OP_BURST_FIXED, addr, k)
            got = {f.addr: f.data for f in frames if f.addr < k}
            self.stats["stream_frames_expected"] += k
            self.stats["stream_missing_first_pass"] += k - len(got)
            stalls = 0
            while len(got) < k and stalls <= self.retries:
                self.flush()
                miss = [i for i in range(k) if i not in got]
                lo, n = miss[0], miss[-1] - miss[0] + 1
                self.stats["stream_resend_requests"] += 1
                before = len(got)
                _, fr = self._burst(OP_RESEND, (bseq << 24) | lo, n)
                for f in fr:
                    if lo <= f.addr < lo + n:
                        got.setdefault(f.addr, f.data)
                stalls = 0 if len(got) > before else stalls + 1
                if len(got) < k:
                    self.stats["retries"] += 1
            if len(got) < k:
                self.stats["stream_lost"] += k - len(got)
                self.flush()
            words = [got[i] for i in range(k) if i in got]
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

"""Host driver for the R3 device on the Nexys A7 (over the `hl` host link, wire v3).

Every number this module returns comes from the board; nothing is modelled here. The
verifier-side keys it uses (k_ctl to MAC control frames and check acks) are the ENROLLED
keys from the enrolment record, never read from the device (the device has no such path).
"""
from __future__ import annotations

import struct
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "vlsi" / "hostlink" / "host"))
from hl_driver import HostLink, find_port  # noqa: E402
from hl_proto import OP_WRITE  # noqa: E402

from vlsi.r3.host import r3_ref  # noqa: E402

VIVADO = r"F:\2026.1\Vivado\bin\vivado.bat"
PROGRAM_TCL = REPO / "vlsi" / "hostlink" / "syn" / "program_hl.tcl"

STATES = {0: "BOOT", 1: "PUF_READ", 2: "KDF", 3: "UNCAL", 4: "TRUSTED", 5: "DEGRADED",
          6: "ALARM", 7: "QUARANTINED", 8: "REVOKED"}
S = {v: k for k, v in STATES.items()}

# register map (r3_core.sv)
R_ID, R_BUILD, R_STATUS, R_CYC_LO, R_CYC_HI, R_KEY_IS_ZERO = 0x00, 0x04, 0x08, 0x0C, 0x10, 0x14
R_CTR_LO, R_CTR_HI, R_FUC, R_OPS, R_REL, R_SUP = 0x18, 0x1C, 0x20, 0x24, 0x28, 0x2C
R_WL, R_STIM_TS, R_ALARM_TS, R_GATE_TS = 0x30, 0x34, 0x38, 0x3C
R_HELPER_HI, R_HELPER_LO, R_DOORBELL, R_CAP_ARM = 0x40, 0x44, 0x48, 0x50
R_SEQ, R_LAST_DEV, R_THR = 0x54, 0x58, 0x5C
R_CT, R_PT, R_GO = 0x60, 0x70, 0x80
R_STIM_TS_HI, R_ALARM_TS_HI, R_GATE_TS_HI, R_CAP_SEQ, R_RK_LOADED = 0x84, 0x88, 0x8C, 0x90, 0x94
R_KEYLEAK = 0xA0                      # populated ONLY by the KEY_GUARD=0 mutant bitstream
R_FZ_STATUS, R_FZ_COUNT, R_FZ = 0x98, 0x9C, 0x1000   # freeze ring: reads need diag_open
R_XADC, R_BLK, R_PNONCE_HI, R_PNONCE_LO = 0xC0, 0xC4, 0xC8, 0xCC   # C-08 rebuild
R_ALARM_CNT, R_MARGIN_CNT, R_SEQ_HI, R_DIAG = 0xE0, 0xE4, 0xE8, 0xEC   # sticky counters, seq[63:32]
R_SUP_TS, R_SUP_TS_HI = 0xF0, 0xF4      # A-R3-3b: first CM per-op-gate suppression after onset (diag_open)
R_EV_CNT, R_EV = 0xF8, 0x0600          # A-R3-4 (b): provenance event count + 16 x 32-byte ring (diag_open)
R_MBOX, R_ACK, R_FRAME, R_CAP_X, R_CAP_VEC, R_CFG, R_PUF_CNT = (
    0x100, 0x140, 0x200, 0x300, 0x340, 0x360, 0x400)
ID_VAL = 0x5233_0001


def program(bitfile: Path, timeout: int = 600, keep_dir: Path | None = None) -> dict:
    """Program over JTAG with the hl program script. Returns the target line and timing. Vivado runs with -nolog, so a
    failure leaves no log of its own: with keep_dir the whole output (also of a timeout) is written there and named in "log"."""
    t0 = time.time()
    try:
        p = subprocess.run([VIVADO, "-mode", "batch", "-nojournal", "-nolog", "-source",
                            str(PROGRAM_TCL), "-tclargs", str(bitfile)],
                           capture_output=True, text=True, timeout=timeout, cwd=str(bitfile.parent))
        out, rc = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired as exc:
        part = [x.decode("utf-8", "replace") if isinstance(x, bytes) else (x or "") for x in (exc.stdout, exc.stderr)]
        out, rc = "".join(part) + f"\nTimeoutExpired after {timeout} s\n", None
    target = next((ln for ln in out.splitlines() if ln.startswith("HW_TARGET")), "")
    ok = rc == 0 and "PROGRAMMED" in out
    res = {"ok": ok, "target": target, "elapsed_s": round(time.time() - t0, 1), "tail": out[-1500:] if not ok else ""}
    if not ok and keep_dir is not None:
        keep_dir.mkdir(parents=True, exist_ok=True)
        log = keep_dir / f"program_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.log"
        log.write_text(out, encoding="utf-8", newline="\n")
        res["log"] = str(log)
    return res


@dataclass
class Status:
    raw: int

    @property
    def state(self) -> str: return STATES.get(self.raw & 0xF, f"?{self.raw & 0xF}")
    @property
    def cm(self) -> bool: return bool(self.raw >> 31 & 1)
    @property
    def out_open(self) -> bool: return bool(self.raw >> 30 & 1)
    @property
    def calibrated(self) -> bool: return bool(self.raw >> 29 & 1)
    @property
    def keys_ready(self) -> bool: return bool(self.raw >> 28 & 1)
    @property
    def helper_ok(self) -> bool: return bool(self.raw >> 27 & 1)
    @property
    def helper_locked(self) -> bool: return bool(self.raw >> 26 & 1)
    @property
    def det_state(self) -> int: return self.raw >> 24 & 3
    @property
    def severity(self) -> int: return self.raw >> 22 & 3
    @property
    def frame_ready(self) -> bool: return bool(self.raw >> 19 & 1)
    @property
    def ack_ready(self) -> bool: return bool(self.raw >> 18 & 1)
    @property
    def cap_full(self) -> bool: return bool(self.raw >> 16 & 1)
    @property
    def margin_q(self) -> bool: return bool(self.raw >> 21 & 1)
    @property
    def waster_alive(self) -> bool: return bool(self.raw >> 20 & 1)
    @property
    def rec_busy(self) -> bool: return bool(self.raw >> 17 & 1)
    @property
    def pend_valid(self) -> bool: return bool(self.raw >> 12 & 1)
    @property
    def stim_on(self) -> bool: return bool(self.raw >> 10 & 1)


class R3Board:
    def __init__(self, hl: HostLink):
        self.hl = hl
        self.ctl_seq = 0
        self.k_ctl: bytes | None = None

    @classmethod
    def open(cls) -> "R3Board":
        port = find_port()
        if port is None:
            raise RuntimeError("no Nexys A7 host-link COM port enumerated")
        return cls(HostLink(port))

    def close(self) -> None:
        self.hl.close()

    # ------------------------------------------------------------ basics
    def rd(self, a: int) -> int:
        return self.hl.read_reg(a)

    def wr(self, a: int, v: int) -> None:
        self.hl.write_reg(a, v & 0xFFFFFFFF)

    def rd_bytes(self, a: int, n: int) -> bytes:
        words = self.hl.read_block(a, (n + 3) // 4)
        return b"".join(struct.pack(">I", w) for w in words)[:n]

    def bind_calib(self, cal: "r3_ref.Calib") -> "r3_ref.Calib":
        """C-08: the calibration as THIS programming accepts it: the device's locked nonce, and the
        calibration's block select written to the device first (writable only before the first
        accepted CALIB). Raises if the nonce never locked (its source failed the health test: no
        CALIB can load) or the device holds another block select."""
        st = self.rd(R_BLK)
        if not st >> 3 & 1:
            raise RuntimeError("nonce not locked (reference-ring health test failed): no CALIB can load")
        if not st >> 2 & 1:
            self.wr(R_BLK, cal.blk_sel)
            st = self.rd(R_BLK)
        if st & 3 != cal.blk_sel:
            raise RuntimeError(f"device blk_sel {st & 3} != calibration blk_sel {cal.blk_sel} (locked)")
        return replace(cal, pnonce=self.rd(R_PNONCE_HI) << 32 | self.rd(R_PNONCE_LO))

    def status(self) -> Status:
        return Status(self.rd(R_STATUS))

    def rd_hilo(self, hi_a: int, lo_a: int) -> int:
        """A value split over two words and decoded live (no latch in r3_core): hi-lo-hi, retried on a carry (C-36).
        Bounded (RC-R3-17): a high word that changes on every try is a broken link, raised, never a silent hang."""
        for _ in range(8):
            hi = self.rd(hi_a)
            lo = self.rd(lo_a)
            if self.rd(hi_a) == hi:
                return (hi << 32) | lo
        raise RuntimeError(f"0x{hi_a:02x}/0x{lo_a:02x}: high word changed on 8 reads in a row")

    def cycles(self) -> int:
        return self.rd_hilo(R_CYC_HI, R_CYC_LO)

    def wait(self, pred, timeout_s: float, poll_s: float = 0.0):
        t0 = time.perf_counter()
        while True:
            st = self.status()
            if pred(st):
                return st
            if time.perf_counter() - t0 > timeout_s:
                raise TimeoutError(f"timeout; last state {st.state} raw {st.raw:08x}")
            if poll_s:
                time.sleep(poll_s)

    def wait_state(self, name: str, timeout_s: float = 5.0) -> Status:
        return self.wait(lambda s: s.state == name, timeout_s)

    # ------------------------------------------------------------ boot
    def write_helper(self, helper: bytes) -> None:
        self.wr(R_HELPER_HI, struct.unpack(">I", helper[:4])[0])
        self.wr(R_HELPER_LO, struct.unpack(">I", helper[4:])[0])

    def puf_counts(self) -> list[int]:
        """ENROLMENT bitstream only (the production build answers SLVERR here)."""
        return self.hl.read_block(R_PUF_CNT, 16)

    # ------------------------------------------------------------ control channel
    def ctl_raw(self, frame53: bytes, timeout_s: float = 2.0) -> dict:
        padded = frame53 + b"\x00" * (56 - len(frame53))
        reqs = [(OP_WRITE, R_MBOX + 4 * w, struct.unpack(">I", padded[4 * w:4 * w + 4])[0])
                for w in range(14)]
        reqs.append((OP_WRITE, R_DOORBELL, 1))
        self.hl.transact_many(reqs)
        self.wait(lambda s: s.ack_ready, timeout_s)
        ack = self.rd_bytes(R_ACK, 31)
        body, tag = ack[:15], ack[15:]
        typ, seq, status, st, ctr = struct.unpack(">BIBBQ", body)
        ok = self.k_ctl is not None and tag == r3_ref.aes_cmac(
            self.k_ctl, bytes([r3_ref.ACK_DOMAIN]) + body)
        return {"type": typ, "seq": seq, "status": status, "state": st, "counter": ctr,
                "ack_mac_ok": ok, "ack": ack}

    def ctl(self, typ: int, arg: bytes = b"", seq: int | None = None) -> dict:
        if seq is None:
            self.ctl_seq += 1
            seq = self.ctl_seq
        return self.ctl_raw(r3_ref.ctl_frame(self.k_ctl, typ, seq, arg.ljust(32, b"\x00")))

    def diag(self, open_: bool) -> None:
        """Open/close the per-op data reads (capture, last_dev, freeze ring): an authenticated
        CTL DIAG frame. Closed out of reset; closed, those reads answer SLVERR."""
        a = self.ctl(r3_ref.CTL_DIAG, bytes([int(open_)]))
        assert a["status"] == r3_ref.ACK_EXECUTED and self.rd(R_DIAG) == int(open_), a

    def seq64(self) -> int:
        return self.rd_hilo(R_SEQ_HI, R_SEQ)

    def schr(self, nonce: bytes, timeout_s: float = 2.0) -> tuple[dict, bytes]:
        ack = self.ctl(r3_ref.CTL_NONCE, nonce)
        if ack["status"] != r3_ref.ACK_EXECUTED:
            return ack, b""
        self.wait(lambda s: s.frame_ready, timeout_s)
        return ack, self.rd_bytes(R_FRAME, 220)

    # ------------------------------------------------------------ data / capture
    def capture_op(self, timeout_s: float = 2.0) -> tuple[list[int], list[int], int]:
        self.wr(R_CAP_ARM, 1)
        self.wait(lambda s: s.cap_full, timeout_s)
        xs = [w & 0xFFFF for w in self.hl.read_block(R_CAP_X, 14)]
        vec = [struct.unpack(">i", struct.pack(">I", w))[0]
               for w in self.hl.read_block(R_CAP_VEC, 5)]
        return xs, vec, self.rd(R_CAP_SEQ)

    def ct(self) -> bytes:
        return self.rd_bytes(R_CT, 16)

    def set_workload(self, on: bool, stim: bool = False) -> None:
        self.wr(R_WL, int(on) | (int(stim) << 1))

    def timestamps(self, sup: bool = False) -> dict:
        def ts(lo, hi):
            return self.rd_hilo(hi, lo)
        out = {"stim": ts(R_STIM_TS, R_STIM_TS_HI), "alarm": ts(R_ALARM_TS, R_ALARM_TS_HI),
               "gate": ts(R_GATE_TS, R_GATE_TS_HI)}
        if sup:                                    # needs diag_open
            out["sup"] = ts(R_SUP_TS, R_SUP_TS_HI)
        return out

    def events(self, seen: int) -> tuple[int, list[dict]]:
        """A-R3-4 (b) provenance (needs diag_open): the event count and every ring entry written
        after `seen` events that the 16-entry ring still holds (oldest overwritten: `lost` counts)."""
        n = self.rd(R_EV_CNT)
        new = list(range(max(seen, n - 16), n))
        out = [r3_ref.event_record(self.rd_bytes(R_EV + 32 * (i % 16), 20)) | {"index": i} for i in new]
        if n - seen > 16:
            out.append({"lost": n - seen - 16})
        return n, out

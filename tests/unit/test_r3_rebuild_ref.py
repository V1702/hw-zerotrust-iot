"""C-08 rebuild reference: selectable block size and the per-programming calibration nonce.

The RTL side of both is checked bit-exactly in RTL-SIM (vlsi/r3/tb/test_det.py segment `blk_sel`,
test_core.py `rebuild`). These tests pin the host reference those benches compare against.
"""
import re
import struct
from pathlib import Path

import pytest

from vlsi.r3.host import r3_ref

RTL = Path(__file__).resolve().parents[2] / "vlsi" / "r3" / "rtl"


def _cal(**kw):
    base = dict(median=100, mad=1, k1=10, w=16, n=4, q=3, se2_q=361, sr2_q=303, con_q=100 * 256)
    base.update(kw)
    return r3_ref.Calib(**base)


@pytest.mark.parametrize("sel,size", [(0, 11), (1, 22), (2, 44), (3, 88)])
def test_block_size_follows_blk_sel(sel, size):
    assert r3_ref.block_size(sel) == size
    d = r3_ref.DetectorRef(_cal(blk_sel=sel))
    ends = [i for i in range(3 * size) if d.op(100, True, 21)["block"]]
    assert ends == [size - 1, 2 * size - 1, 3 * size - 1]


def test_block_size_rejects_out_of_range():
    with pytest.raises(ValueError):
        r3_ref.block_size(4)
    with pytest.raises(ValueError):
        _cal(blk_sel=4).arg()


def test_wide_block_sum_is_exact_at_saturation():
    # 88 ops at the |d| saturation: S = 88 * 0xFFFFF needs 27 bits + sign (the RTL widened s_acc)
    d = r3_ref.DetectorRef(_cal(blk_sel=3, con_q=1))
    last = [d.op(70000, True, 0) for _ in range(88)][-1]
    assert last["block"] and last["ev_s"] == 88 * r3_ref.DQ_SAT and last["ev_r1"]


def test_bigger_block_detects_a_smaller_shift():
    # a sustained shift the 11-op block misses and the 88-op block catches (the reason for (c))
    def first_block_hit(sel, shift_q8):
        d = r3_ref.DetectorRef(_cal(blk_sel=sel, con_q=100 * 256 - shift_q8))
        return any(d.op(100, True, 21).get("block_hit") for _ in range(r3_ref.block_size(sel)))
    shift = next(s for s in range(1, 4096) if first_block_hit(3, s))
    assert not first_block_hit(0, shift)


def test_arg_carries_nonce_and_blk_sel_and_old_layout_is_unchanged():
    old = _cal()
    assert old.arg()[20:] == b"\x00" * 12                        # defaults: byte-identical to before
    c = _cal(pnonce=0x0123_4567_89AB_CDEF, blk_sel=2)
    a = c.arg()
    assert len(a) == 32 and a[:20] == old.arg()[:20]
    assert struct.unpack(">QB", a[20:29]) == (0x0123_4567_89AB_CDEF, 2) and a[29:] == b"\x00" * 3
    assert r3_ref.Calib.from_json({**{k: getattr(c, k) for k in
                                      ("median", "mad", "k1", "w", "n", "q", "se2_q", "sr2_q", "con_q")},
                                   "pnonce": c.pnonce, "blk_sel": 2}) == c
    # the config digest covers both (a calibration is bound to its programming and block size)
    h = bytes(32)
    assert len({r3_ref.config_digest(h, x) for x in (old, c, _cal(pnonce=c.pnonce), _cal(blk_sel=2))}) == 4


def test_rtl_arg_fields_match_the_reference():
    src = (RTL / "rec_r3.sv").read_text()
    # arg bytes 20..27 = pnonce (bits 95:32), byte 28 low 2 bits = blk_sel (bits 25:24)
    assert "m_arg[95:32] != pnonce" in src and "m_arg[25:24] != blk_sel" in src
    det = (RTL / "detector_r3.sv").read_text()
    assert re.search(r"localparam int N_BLK = 11;", det)


def test_differential_input_matches_rtl():
    src = (RTL / "r3_core.sv").read_text()
    assert "REF_OFS = 32'sd32768" in src and "{10'h0, ref_tot, 4'h0}" in src      # x16, +2^15
    assert r3_ref.b0_diff(4622, 289) == 4622 + 32768 - 16 * 289
    # a 10 % common-mode slowdown of every ring (B0 = 16 R0, sensing and reference alike) moves B0 by
    # ~462 counts and the differential input by at most the integer rounding (first-order cancellation)
    b0, r0 = 4624, 289
    raw = b0 * 9 // 10 - b0
    diff = r3_ref.b0_diff(b0 * 9 // 10, r0 * 9 // 10) - r3_ref.b0_diff(b0, r0)
    assert raw <= -462 and abs(diff) <= r3_ref.REF_SCALE


def test_nonce_fold_matches_rtl_and_health_rule():
    src = (RTL / "r3_core.sv").read_text()
    # the RTL fold the host model mirrors, and the stop-then-read source (never a running read)
    assert "pnonce[63] ^ pnonce[62] ^ pnonce[60] ^ pnonce[59]}" in src and "^ {{(64-RCW){1'b0}}, ref_sub}" in src
    assert "if (kdf_done && pn_hok)" in src and "NSMP / 32" in src and "(wl_en || go_pulse) && pn_lock;" in src
    assert "ref_smp <= 1'b1;" in (RTL / "sensor_r3.sv").read_text()
    assert r3_ref.pnonce_fold([]) == r3_ref.PNONCE_INIT
    a, b = r3_ref.pnonce_fold([5120, 5121, 5119]), r3_ref.pnonce_fold([5120, 5121, 5120])
    assert a != b and 0 < a < 1 << 64                      # every sample bit reaches the state
    # health: a full run, no zero sample, not all equal
    assert r3_ref.pnonce_healthy([5120, 5121, 5120, 5122], 4)
    assert not r3_ref.pnonce_healthy([5120] * 4, 4)        # stuck: no jitter seen
    assert not r3_ref.pnonce_healthy([5120, 0, 5121, 5122], 4)   # a dead sample
    assert not r3_ref.pnonce_healthy([5120, 5121, 5122], 4)      # short run
    run = [5120] * 256
    assert not r3_ref.pnonce_healthy(run[:250] + [5121] * 6, 256)       # 1 change: < 8 of 255
    assert r3_ref.pnonce_healthy([5120 + (i % 2) for i in range(256)], 256)


class _FakeBoard:
    """r3_hw.R3Board's register side only: 0x00C4 {pn_lock, blk_lock, blk_sel} and the nonce."""
    def __init__(self, locked=True, blk_lock=False, blk_sel=0, nonce=0x0123_4567_89AB_CDEF):
        self.c4 = (locked << 3) | (blk_lock << 2) | blk_sel
        self.nonce, self.writes = nonce, []

    def rd(self, a):
        return {0xC4: self.c4, 0xC8: self.nonce >> 32, 0xCC: self.nonce & 0xFFFF_FFFF}[a]

    def wr(self, a, v):
        self.writes.append((a, v))
        if a == 0xC4 and not self.c4 >> 2 & 1:
            self.c4 = (self.c4 & ~3) | (v & 3)


def test_host_binds_calibration_to_this_programming():
    from vlsi.r3.host import r3_hw
    bind = r3_hw.R3Board.bind_calib
    fb = _FakeBoard()
    c = bind(fb, _cal(blk_sel=2))
    assert c.pnonce == fb.nonce and c.blk_sel == 2 and fb.writes == [(0xC4, 2)]
    with pytest.raises(RuntimeError, match="nonce not locked"):
        bind(_FakeBoard(locked=False), _cal())
    with pytest.raises(RuntimeError, match="blk_sel"):
        bind(_FakeBoard(blk_lock=True, blk_sel=1), _cal(blk_sel=2))

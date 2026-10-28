"""A-R3-3b detector reference: ROM == schedule enumeration == RTL, CM off == rule v2, CM scale."""
import re
import struct
from pathlib import Path

import numpy as np

from vlsi.r3.host import cm_model, r3_ref, rule_v2

RTL = Path(__file__).resolve().parents[2] / "vlsi" / "r3" / "rtl" / "detector_r3.sv"


def test_em_rom_is_the_enumeration_and_the_rtl():
    t = cm_model.em_table()["e_m_given_t"]
    assert r3_ref.EM_Q == [round(t.get(str(i), 28.0) * 256) for i in range(64)]
    src = RTL.read_text()
    rom = {int(a): int(b) for a, b in re.findall(r"6'd(\d+):\s*em_q = 16'd(\d+);", src)}
    dflt = int(re.search(r"default: em_q = 16'd(\d+);", src).group(1))
    assert [rom.get(i, dflt) for i in range(64)] == r3_ref.EM_Q
    assert f"localparam int N_BLK = {r3_ref.N_BLK};" in src


def test_cm_off_is_rule_v2():
    rng = np.random.default_rng(3)
    cal = r3_ref.Calib(median=4625, mad=1, k1=6, w=16, n=4, q=3, se2_q=361, sr2_q=303)
    for row in rng.integers(4615, 4636, size=(300, 64)):
        d = r3_ref.DetectorRef(cal)
        ev = [d.op(int(v)) for v in row]
        alarm = next((i for i, e in enumerate(ev) if e["both"]), None)
        mq = next((i for i, e in enumerate(ev) if e["margin_q"]), None)
        assert (alarm, mq) == rule_v2.replay(row.tolist(), 4625, 6)


def test_cm_block_judges_every_eleventh_op_and_cm_off_cuts_the_block():
    cal = r3_ref.Calib(median=100, mad=1, k1=10, w=16, n=4, q=3, se2_q=361, sr2_q=303, con_q=100 * 256)
    d = r3_ref.DetectorRef(cal)
    blocks = [i for i in range(33) if d.op(100, True, 21)["block"]]
    assert blocks == [10, 21, 32]
    for _ in range(5):
        d.op(100, True, 21)
    d.op(100, False)                                  # a CM-off op discards the partial block
    assert [i for i in range(11) if d.op(100, True, 21)["block"]] == [10]


def test_cm_per_op_threshold_scales_with_t():
    cal = r3_ref.Calib(median=0, mad=1, k1=10, w=16, n=4, q=3, se2_q=361, sr2_q=303, con_q=1)
    edge = []
    for t in (0, 21, 42):
        d = r3_ref.DetectorRef(cal)
        edge.append(next(x for x in range(200) if d.op(x, True, t)["op_hit"]))
    assert edge[0] == 11 and edge[0] < edge[1] < edge[2]   # T = 0 (m = 2) is the CM-off threshold


def test_calib_arg_layout():
    c = r3_ref.Calib(median=4629, mad=1, k1=10, w=16, n=4, q=3, se2_q=0x1234, sr2_q=0xABCD, con_q=-5)
    a = c.arg()
    assert len(a) == 32 and a[20:] == b"\x00" * 12
    assert struct.unpack(">IIBBBBHHi", a[:20]) == (4629, 1, 10, 16, 4, 3, 0x1234, 0xABCD, -5)
    assert r3_ref.Calib.from_json({"median": 4629, "mad": 1, "k1": 10, "w": 16, "n": 4, "q": 3,
                                   "se2_q": 0x1234, "sr2_q": 0xABCD, "con_q": -5}) == c
    # the RTL reads c_on from arg bits [127:96] = bytes 16..19
    assert "x_cal_con <= m_arg[127:96];" in (RTL.parent / "rec_r3.sv").read_text()


def test_cm_without_c_on_is_held_and_pushes_nothing():
    d = r3_ref.DetectorRef(r3_ref.Calib(median=100, mad=1, k1=10, w=1, n=2, q=1, se2_q=361, sr2_q=303))
    ev = [d.op(100, True, 21) for _ in range(33)]
    assert all(e["op_hit"] and not e["ev_push"] and e["det_state"] == 0 for e in ev)
    assert not d.margin_q and d.hist == 0


def test_c_on_centres_the_cm_deviation():
    # a CM-on mean 2 counts below the CM-off median: centred on c_on, a block of it sums to 0;
    # centred on the median (no c_on term), the same ops shift every block sum by 22 counts
    cal = dict(median=4630, mad=1, k1=9, w=16, n=4, q=3, se2_q=353, sr2_q=378)
    on = r3_ref.DetectorRef(r3_ref.Calib(**cal, con_q=4628 * 256))
    off = r3_ref.DetectorRef(r3_ref.Calib(**cal, con_q=4630 * 256))
    a = [on.op(4628, True, 21)["ev_s"] for _ in range(11)][-1]
    b = [off.op(4628, True, 21)["ev_s"] for _ in range(11)][-1]
    assert a == 0 and b == -22 * 256


def test_a_window_never_mixes_modes():
    # w 16, n 4, q 1: one CM-off rung-1 hit opens a margin window; a clean CM-on block that
    # completed that window would raise margin_q (the old carry-over). The mode switch clears it.
    cal = r3_ref.Calib(median=100, mad=1, k1=9, w=16, n=4, q=1, se2_q=353, sr2_q=378, con_q=100 * 256)
    d = r3_ref.DetectorRef(cal)
    for i in range(15):
        d.op(150 if i == 7 else 100)                   # 15 CM-off judgements, one hit
    assert d.wpos == 15 and d.hist & 0xFFFF
    for _ in range(11):
        e = d.op(100, True, 21)
    assert e["ev_push"] and not e["margin_q"] and d.wpos == 1 and d.hist == 0 and d.mwin == 0
    d.op(100)                                          # and back: the CM window is dropped too
    assert d.wpos == 1 and d.hist == 0


def test_cm_scale_is_the_registered_estimator():
    rng = np.random.default_rng(5)
    boots, want_se, want_sr, tot = [], 0.0, 0.0, 0
    for b in range(3):
        x = rng.integers(320, 340, size=(640, 14))
        recs = [{"x": r.tolist(), "b0": int(r.sum())} for r in x]
        st = None
        for i in range(0, 640, 64):
            st = rule_v2.add_stats(st, rule_v2.round_stats(recs[i:i + 64]))
        boots.append({"round_stats": st})
        se2 = float(x.var(axis=0).mean()) / 2
        want_se += 640 * se2
        want_sr += 640 * max(0.0, float(x.sum(axis=1).var()) - 2 * se2)
        tot += 640
    cm = rule_v2.cm_scale(boots)
    assert np.isclose(cm["sigma_e2"], want_se / tot, rtol=1e-9) and np.isclose(cm["sigma_real2"], want_sr / tot, rtol=1e-9)
    assert cm["se2_q"] == max(1, round(cm["sigma_e2"] * 256))


def test_fit_carries_the_cm_scale_only_when_measured():
    rng = np.random.default_rng(1)
    boots = []
    for b in range(3):
        wins, st = [], None
        for _ in range(1500):
            x = rng.integers(328, 333, size=(64, 14))
            recs = [{"x": r.tolist(), "b0": int(r.sum())} for r in x]
            wins.append({"ok": True, "b0": [e["b0"] for e in recs]})
            st = rule_v2.add_stats(st, rule_v2.round_stats(recs))
        boots.append({"windows": wins, "round_stats": st})
    f = rule_v2.fit({"boots": boots})
    assert {"se2_q", "sr2_q"} <= f["calib"].keys() and f["calib"]["se2_q"] == f["cm_scale"]["se2_q"]
    assert "se2_q" not in rule_v2.fit({"boots": [{"windows": b["windows"]} for b in boots]})["calib"]

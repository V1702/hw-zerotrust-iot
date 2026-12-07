"""Phase A2 STEP 1: the detector-path check. detector_r3 alone vs r3_ref.DetectorRef, bit-exact, CM-on
block mode, with the EXACT CALIB frame check C loaded (calibration 7bc9b32 for prod 6698a72d). RTL-SIM.

The frame is Calib.arg() of the committed calibration; it is sliced into the detector's cal_* inputs the
way rec_r3.sv:277-281 does (m_arg[255:224] median ... m_arg[127:96] c_on), so the encoding under test is
the chip's, not the reference's. After the load the detector's internal reference (median, thr, thr2,
se2, sr2, var_off, con, con_ok) is read and compared with the reference.

Segments, CM on, T drawn from the Phase A C-cell schedule (MEASURED-HW T values; B0 SYNTHETIC):
  off_0 / off_2p2 / off_9p5   B0 = round(c_on + offset + N(0, 5.25)) (5.25 = Phase A per-op SD)
For every op: all outputs equal the reference; ev_d == (B0 << 8) - con_q (the deviation is from c_on,
not the median); at each block end ev_s == the sum of the block's ev_d.
Reported per segment: mean d and mean S/11 over ALL blocks, and over the blocks the provenance ring
logs (r3_core.sv:366, ev_hit = judged && (op_det || ev_r1 || ev_mq || both)).
Mutation controls on the reference (each must DISAGREE with the RTL's recorded outputs; the first three
must also change a verdict: op_hit / det_state / both / ev_r1):
  median_for_con   c_on replaced by the CM-off median (the median-vs-c_on mix-up)
  con_sign_flip    c_on negated
  con_q8_16bit     c_on truncated to a 16-bit field (Q8.8 cannot hold 4618)
  con_integer      c_on encoded without the 8 fractional bits (round(c_on), Q.0)
  em_index_plus1   E[m|T] read at T + 1
NOT exercised here (the bench drives b0 / v_t itself): the r3_core wiring b0 = vec[159:128] and
v_t = dummies_last. Those rest on code reading (feat_r3.sv:64,70; r3_core.sv:109,147-148,220).
"""
import json
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

sys.path.insert(0, os.environ.get("R3_REPO", "/repo"))
from vlsi.r3.host import r3_ref                                   # noqa: E402
from test_det import KEYS, judge, load                             # noqa: E402

REPO = os.environ.get("R3_REPO", "/repo")
CAL = os.path.join(REPO, "vlsi/reports/r3_rule_v2_calibration_6698a72d47d453be.json")
PHASE_A = os.path.join(REPO, "vlsi/reports/r3_regime_char_6698a72d47d453be_20261029T073112Z.jsonl")
OFFSETS = {"off_0": 0.0, "off_2p2": 2.2, "off_9p5": 9.5}
N_BLOCKS = 300
SD = 5.25
VERDICT = ("op_hit", "det_state", "both", "ev_r1")


def frame_fields(arg: bytes) -> dict:
    """The CALIB arg as rec_r3.sv:277-281 slices m_arg (byte 0 = m_arg[255:248])."""
    m = int.from_bytes(arg, "big")
    f = lambda hi, lo: (m >> lo) & ((1 << (hi - lo + 1)) - 1)
    return {"median": f(255, 224), "mad": f(223, 192), "k1": f(191, 184), "w": f(183, 176), "n": f(175, 168),
            "q": f(167, 160), "se2_q": f(159, 144), "sr2_q": f(143, 128), "con_q": f(127, 96)}


def ring_logs(e: dict) -> bool:
    return bool(e["op_hit"] or e["ev_r1"] or e["ev_mq"] or e["both"])     # op_det == op_hit with c_on loaded


def replay(cal, ops, em=None):
    d = r3_ref.DetectorRef(cal, em)
    return [d.op(b0, 1, t) for b0, t in ops]


@cocotb.test()
async def detector_path_a2(dut):
    cocotb.start_soon(Clock(dut.clk, 40, units="ns").start())
    for s in ("cal_load", "v_valid", "b0", "v_cm", "v_t", "clear_hist", "cal_median", "cal_mad",
              "cal_k1", "cal_w", "cal_n", "cal_q", "cal_se2", "cal_sr2", "cal_con", "blk_sel"):
        getattr(dut, s).value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    random.seed(20261029)

    calj = json.load(open(CAL))
    cal_reg = r3_ref.Calib.from_json(calj)
    arg = cal_reg.arg()
    fields = frame_fields(arg)
    con_signed = fields["con_q"] - (1 << 32) if fields["con_q"] >> 31 else fields["con_q"]
    cal = r3_ref.Calib(**{**fields, "con_q": con_signed})          # what the chip's slices carry
    out = {"calibration_file": os.path.relpath(CAL, REPO), "frame_hex": arg.hex(), "frame_fields": fields,
           "c_on_counts": con_signed / 256}
    await load(dut, cal)
    ref = r3_ref.DetectorRef(cal)
    internal = {k: int(getattr(dut, k).value) for k in ("median", "thr", "thr2", "se2", "sr2", "var_off", "con", "con_ok")}
    want = {"median": ref.median, "thr": ref.thr, "thr2": ref.thr2, "se2": ref.se2, "sr2": ref.sr2,
            "var_off": ref.var_off, "con": ref.con & 0xFFFFFFFF, "con_ok": 1}
    out["internal_reference"] = {"rtl": internal, "ref": want}

    ts = [t for line in open(PHASE_A) for r in [json.loads(line)]
          if r.get("kind") == "block" and r.get("cell") == "C" for t in r.get("t") or []]
    segs, rtl_ops = {}, []
    for name, off in OFFSETS.items():
        ref = r3_ref.DetectorRef(cal)
        ops = [(round(con_signed / 256 + off + random.gauss(0, SD)), random.choice(ts)) for _ in range(11 * N_BLOCKS)]
        s_all, s_ring, d_sum, d_bad, s_bad, blk_d, mism = [], [], 0, 0, 0, 0, 0
        for b0, t in ops:
            lat, got = await judge(dut, b0, 1, t)
            exp = ref.op(b0, 1, t)
            mism += lat != 5 or {k: got[k] for k in KEYS} != {k: exp[k] for k in KEYS}
            rtl_ops.append((name, b0, t, {k: got[k] for k in KEYS}))
            d_bad += got["ev_d"] != (b0 << 8) - con_signed
            d_sum += got["ev_d"]
            blk_d += got["ev_d"]
            if got["ev_blk"]:
                s_bad += got["ev_s"] != blk_d
                blk_d = 0
                s_all.append(got["ev_s"] / 256 / 11)
                if ring_logs(got):
                    s_ring.append(got["ev_s"] / 256 / 11)
        mean = lambda x: sum(x) / len(x) if x else None
        segs[name] = {"offset": off, "ops": len(ops), "blocks": len(s_all), "mismatches": mism,
                      "ev_d_not_b0_minus_con": d_bad, "ev_s_not_block_sum": s_bad,
                      "input_mean_minus_c_on": mean([b0 - con_signed / 256 for b0, _ in ops]),
                      "mean_d_counts": d_sum / len(ops) / 256, "mean_S_over_11_all_blocks": mean(s_all),
                      "ring_logged_blocks": len(s_ring), "mean_S_over_11_ring_logged": mean(s_ring)}
        await FallingEdge(dut.clk)
        dut.clear_hist.value = 1
        await FallingEdge(dut.clk)
        dut.clear_hist.value = 0
    out["segments"] = segs

    def mutant(cal_m, em=None, verdict_required=False):
        per = {k: 0 for k in KEYS}
        for seg in OFFSETS:
            ops = [(b0, t) for s, b0, t, _ in rtl_ops if s == seg]
            got = [g for s, _, _, g in rtl_ops if s == seg]
            for e, g in zip(replay(cal_m, ops, em), got):
                for k in KEYS:
                    per[k] += e[k] != g[k]
        verdict = sum(per[k] for k in VERDICT)
        return {"mismatches_per_field": per, "verdict_mismatches": verdict, "verdict_required": verdict_required,
                "detected": any(per.values()) and (verdict > 0 or not verdict_required)}
    rep = lambda **kw: r3_ref.Calib(**{**cal.__dict__, **kw})
    # verdicts are required to change where c_on moves; an E[m|T] slip moves only v(T), so it may be
    # caught on ev_v alone (the DIAG ring's field)
    out["mutation_controls"] = {
        "median_for_con": mutant(rep(con_q=cal.median * 256), verdict_required=True),
        "con_sign_flip": mutant(rep(con_q=-con_signed), verdict_required=True),
        "con_q8_16bit": mutant(rep(con_q=con_signed & 0xFFFF), verdict_required=True),
        "con_integer": mutant(rep(con_q=round(con_signed / 256))),
        "em_index_plus1": mutant(cal, r3_ref.EM_Q[1:] + r3_ref.EM_Q[-1:]),
    }
    out["checks"] = {
        "frame_round_trips": r3_ref.Calib(**{**fields, "con_q": con_signed}) == cal_reg,
        "internal_reference_equal": internal == want,
        "bit_exact_all_ops": all(s["mismatches"] == 0 for s in segs.values()),
        "d_is_b0_minus_c_on": all(s["ev_d_not_b0_minus_con"] == 0 for s in segs.values()),
        "s_is_block_sum": all(s["ev_s_not_block_sum"] == 0 for s in segs.values()),
        "mutations_detected": all(m["detected"] for m in out["mutation_controls"].values()),
    }
    out["result"] = "pass" if all(out["checks"].values()) else "fail"
    json.dump(out, open(os.environ["R3_TB_RESULT"], "w"), indent=1)
    assert all(out["checks"].values()), out["checks"]

"""detector_r3 alone vs r3_ref.DetectorRef, bit-exact, both modes (A-R3-3b). RTL-SIM.

Segments (history cleared between them):
  off_replay   the 4096 measured CM-off ops of the A-R3-3 model test (cm 0)
  on_replay    the 8192 measured CM-on ops (cm 1, their measured T): 0 rung-1 block hits required
  old_rule     the same CM-on ops judged with cm forced 0 (= the CM-off rule, unchanged): it must hit
  boundary     per T, the d values where the per-op verdict for E[m|T] differs from E[m|T+-1]
  power        a sustained small CM-on shift the 11-op block catches and the per-op gate does not
  random       random B0, mode runs of random length (blocks cut by CM-off ops), random T
Every judged op: both, op_hit, det_state, severity, last_dev, margin_q equal the reference; the
judgement arrives 1 cycle after v_valid in CM off, 5 in CM on.

Calibration: median 4629 / thr 10 (rule-v2 calibration c77d3f5 on 9594f021), sigma_e^2 / sigma_real^2
from that test's CM-off capture (benign, CM off). The board recalibrates on the new bitstream.
"""
import json
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

sys.path.insert(0, os.environ.get("R3_REPO", "/repo"))
from vlsi.r3.host import r3_ref                                   # noqa: E402

REPORT = os.path.join(os.environ.get("R3_REPO", "/repo"), "vlsi/reports/r3_cm_model_9594f02138ed4b99.json")


def calib(rep):
    inp = rep["evaluation"]["inputs"]
    return r3_ref.Calib(median=4629, mad=1, k1=10, w=16, n=4, q=3,
                        se2_q=round(inp["sigma_e2"] * 256), sr2_q=round(inp["sigma_real2"] * 256))


async def load(dut, cal):
    await FallingEdge(dut.clk)
    for k, v in (("median", cal.median), ("mad", cal.mad), ("k1", cal.k1), ("w", cal.w),
                 ("n", cal.n), ("q", cal.q), ("se2", cal.se2_q), ("sr2", cal.sr2_q)):
        getattr(dut, f"cal_{k}").value = v
    dut.cal_load.value = 1
    await FallingEdge(dut.clk)
    dut.cal_load.value = 0
    for _ in range(400):
        await FallingEdge(dut.clk)
        if int(dut.calibrated.value):
            return
    raise AssertionError("never calibrated")


async def clear(dut, ref):
    await FallingEdge(dut.clk)
    dut.clear_hist.value = 1
    await FallingEdge(dut.clk)
    dut.clear_hist.value = 0
    ref.clear()


async def judge(dut, b0, cm, t):
    await FallingEdge(dut.clk)
    dut.b0.value = b0 & 0xFFFFFFFF
    dut.v_cm.value = int(cm)
    dut.v_t.value = t
    dut.v_valid.value = 1
    await FallingEdge(dut.clk)
    dut.v_valid.value = 0
    for lat in range(1, 12):
        if int(dut.judged.value):
            return lat, {"both": bool(int(dut.both.value)), "op_hit": bool(int(dut.op_hit.value)),
                         "det_state": int(dut.det_state.value), "severity": int(dut.severity.value),
                         "last_dev": int(dut.last_dev.value), "margin_q": bool(int(dut.margin_q.value))}
        await FallingEdge(dut.clk)
    raise AssertionError("op never judged")


async def segment(dut, ref, name, ops, out):
    keys = ("both", "op_hit", "det_state", "severity", "last_dev", "margin_q")
    st = {"ops": 0, "block_hits": 0, "op_hits": 0, "r1_off": 0, "both": 0, "margin_q": False}
    for b0, cm, t in ops:
        lat, got = await judge(dut, b0, cm, t)
        exp = ref.op(b0, cm, t)
        assert lat == (5 if cm else 1), f"{name}: latency {lat} for cm={cm}"
        assert {k: got[k] for k in keys} == {k: exp[k] for k in keys}, \
            f"{name} op {st['ops']} b0={b0} cm={cm} t={t}: rtl {got} ref {exp}"
        st["ops"] += 1
        st["block_hits"] += int(exp.get("block_hit", False))
        st["op_hits"] += int(exp["op_hit"])
        st["r1_off"] += int(not cm and exp["det_state"] > 0)
        st["both"] += int(exp["both"])
        st["margin_q"] |= exp["margin_q"]
    out[name] = st
    await clear(dut, ref)
    return st


def boundary_ops(ref):
    """(b0, 1, T) at every d where E[m|T]'s per-op verdict differs from a neighbour's."""
    em = ref.em
    hit = lambda d, t: d * d * ref.var_off > ref.thr2 * (ref.sr2 + ((em[t] * ref.se2) >> 8))
    ops = []
    for t in range(43):
        for d in range(0, 120):
            if any(0 <= u < 64 and hit(d, u) != hit(d, t) for u in (t - 1, t + 1)):
                ops.append((ref.median + d * random.choice((1, -1)), 1, t))
    return ops


@cocotb.test()
async def detector_both_modes(dut):
    cocotb.start_soon(Clock(dut.clk, 40, units="ns").start())
    for s in ("cal_load", "v_valid", "b0", "v_cm", "v_t", "clear_hist", "cal_median", "cal_mad",
              "cal_k1", "cal_w", "cal_n", "cal_q", "cal_se2", "cal_sr2"):
        getattr(dut, s).value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    random.seed(21299)
    rep = json.load(open(REPORT))
    cal = calib(rep)
    await load(dut, cal)
    ref = r3_ref.DetectorRef(cal)
    out = {"calib": cal.__dict__, "var_off_q": ref.var_off, "thr2": ref.thr2}

    await segment(dut, ref, "off_replay", [(r["b0"], 0, r["t"]) for r in rep["ops_off"]], out)
    on = await segment(dut, ref, "on_replay", [(r["b0"], 1, r["t"]) for r in rep["ops_on"]], out)
    old = await segment(dut, ref, "old_rule", [(r["b0"], 0, r["t"]) for r in rep["ops_on"]], out)
    bnd = boundary_ops(ref)
    await segment(dut, ref, "boundary", bnd, out)
    # sustained 10 LSB on every CM op at the median T (21): the block threshold is ~8.6 LSB per op,
    # the per-op one ~28 LSB (thr * sqrt(v(21) / var_off))
    pw = await segment(dut, ref, "power", [(ref.median + 10, 1, 21)] * (r3_ref.N_BLK * 8), out)
    rnd = []
    while len(rnd) < 3000:
        cm = random.random() < 0.7
        for _ in range(random.randint(1, 40)):
            rnd.append((ref.median + random.randint(-70, 70), int(cm), random.randint(0, 63) if cm else 0))
    await segment(dut, ref, "random", rnd, out)

    out["checks"] = {"on_replay_zero_block_hits": on["block_hits"] == 0,
                     "old_rule_fails_on_replay": old["r1_off"] > 0,
                     "boundary_nonvacuous": len(bnd) > 0,
                     "power_block_hits_per_op_silent": pw["block_hits"] > 0 and pw["op_hits"] == 0}
    json.dump(out, open(os.environ["R3_TB_RESULT"], "w"), indent=1)
    assert all(out["checks"].values()), out["checks"]
    out["result"] = "pass"
    json.dump(out, open(os.environ["R3_TB_RESULT"], "w"), indent=1)

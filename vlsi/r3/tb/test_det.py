"""detector_r3 alone vs r3_ref.DetectorRef, bit-exact, both modes (A-R3-3b, A-R3-4, A-R3-5). RTL-SIM.

Segments (history cleared between them):
  off_replay   the 4096 measured CM-off ops of the A-R3-3 model test (cm 0)
  on_replay    the 8192 measured CM-on ops (cm 1, their measured T), judged against c_on = the mean of
               these same ops (IN-SAMPLE: c_on is fitted on the replayed data): 0 rung-1 block hits required
  old_rule     the same CM-on ops judged with cm forced 0 (= the CM-off rule, unchanged): it must hit
  boundary     per T, the B0 values where the per-op verdict for E[m|T] differs from E[m|T+-1]
  power        a sustained small CM-on shift from c_on the 11-op block catches and the per-op gate does not
  random       random B0, mode runs of random length (mode switches clear the window), random T
  no_con       a calibration without c_on: every CM op held (op_hit), no window push
  blk_sel      C-08 (c): blk_sel 1..3 (22 / 44 / 88-op blocks): the CM-on replay, a saturated 88-op block
               (the widened S / V accumulators), and a sustained shift the 88-op block catches that the
               11-op block misses at the same calibration
Every judged op: both, op_hit, det_state, severity, last_dev, margin_q and the provenance outputs
ev_* equal the reference; the judgement arrives 1 cycle after v_valid in CM off, 5 in CM on.
Reported, not gated: the same CM-on replay centred on the CM-off median (no c_on term, reference only).

Calibration: median 4629 / thr 10 (rule-v2 calibration c77d3f5 on 9594f021), sigma_e^2 / sigma_real^2
from that test's CM-off capture (benign, CM off). The board recalibrates on the new bitstream.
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

REPORT = os.path.join(os.environ.get("R3_REPO", "/repo"), "vlsi/reports/r3_cm_model_9594f02138ed4b99.json")
KEYS = ("both", "op_hit", "det_state", "severity", "last_dev", "margin_q",
        "ev_push", "ev_cm", "ev_r1", "ev_blk", "ev_mq", "ev_t", "ev_d", "ev_s", "ev_v")


def calib(rep, con_q):
    inp = rep["evaluation"]["inputs"]
    return r3_ref.Calib(median=4629, mad=1, k1=10, w=16, n=4, q=3,
                        se2_q=round(inp["sigma_e2"] * 256), sr2_q=round(inp["sigma_real2"] * 256), con_q=con_q)


async def load(dut, cal):
    await FallingEdge(dut.clk)
    for k, v in (("median", cal.median), ("mad", cal.mad), ("k1", cal.k1), ("w", cal.w),
                 ("n", cal.n), ("q", cal.q), ("se2", cal.se2_q), ("sr2", cal.sr2_q),
                 ("con", cal.con_q & 0xFFFFFFFF)):
        getattr(dut, f"cal_{k}").value = v
    dut.cal_load.value = 1
    await FallingEdge(dut.clk)
    dut.cal_load.value = 0
    for _ in range(400):
        await FallingEdge(dut.clk)
        if int(dut.calibrated.value):
            assert int(dut.con_ok.value) == (cal.con_q != 0), "con_ok != (c_on loaded)"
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
            g = {k: int(getattr(dut, k).value) for k in ("det_state", "severity", "last_dev", "ev_t", "ev_v")}
            g |= {k: bool(int(getattr(dut, k).value)) for k in ("both", "op_hit", "margin_q", "ev_push",
                                                                 "ev_cm", "ev_r1", "ev_blk", "ev_mq")}
            g |= {k: getattr(dut, k).value.signed_integer for k in ("ev_d", "ev_s")}
            return lat, g
        await FallingEdge(dut.clk)
    raise AssertionError("op never judged")


async def segment(dut, ref, name, ops, out):
    st = {"ops": 0, "block_hits": 0, "op_hits": 0, "r1_off": 0, "both": 0, "margin_q": False,
          "margin_rises": 0}
    for b0, cm, t in ops:
        lat, got = await judge(dut, b0, cm, t)
        exp = ref.op(b0, cm, t)
        assert lat == (5 if cm else 1), f"{name}: latency {lat} for cm={cm}"
        assert {k: got[k] for k in KEYS} == {k: exp[k] for k in KEYS}, \
            f"{name} op {st['ops']} b0={b0} cm={cm} t={t}: rtl {got} ref {exp}"
        st["ops"] += 1
        st["block_hits"] += int(exp.get("block_hit", False))
        st["op_hits"] += int(exp["op_hit"])
        st["r1_off"] += int(not cm and exp["det_state"] > 0)
        st["both"] += int(exp["both"])
        st["margin_rises"] += int(exp["ev_mq"])
        st["margin_q"] |= exp["margin_q"]
    out[name] = st
    await clear(dut, ref)
    return st


def boundary_ops(ref):
    """(b0, 1, T) at every B0 where E[m|T]'s per-op verdict differs from a neighbour's."""
    em, c = ref.em, round(ref.con / 256)

    def hit(b0, t):
        a = min(abs((b0 << 8) - ref.con), r3_ref.DQ_SAT)
        return a * a * ref.var_off > (ref.thr2 * (ref.sr2 + ((em[t] * ref.se2) >> 8))) << 16
    ops = []
    for t in range(43):
        for b0 in range(c - 120, c + 120):
            if any(0 <= u < 64 and hit(b0, u) != hit(b0, t) for u in (t - 1, t + 1)):
                ops.append((b0, 1, t))
    return ops


def replay_ref(cal, ops):
    """Reference-only replay: block hits and margin rises (reported, not gated)."""
    d = r3_ref.DetectorRef(cal)
    ev = [d.op(b0, cm, t) for b0, cm, t in ops]
    return {"block_hits": sum(e.get("block_hit", False) for e in ev), "op_hits": sum(e["op_hit"] for e in ev),
            "margin_rises": sum(e["ev_mq"] for e in ev), "both": sum(e["both"] for e in ev)}


@cocotb.test()
async def detector_both_modes(dut):
    cocotb.start_soon(Clock(dut.clk, 40, units="ns").start())
    for s in ("cal_load", "v_valid", "b0", "v_cm", "v_t", "clear_hist", "cal_median", "cal_mad",
              "cal_k1", "cal_w", "cal_n", "cal_q", "cal_se2", "cal_sr2", "cal_con", "blk_sel"):
        getattr(dut, s).value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    random.seed(21299)
    rep = json.load(open(REPORT))
    on_ops = [(r["b0"], 1, r["t"]) for r in rep["ops_on"]]
    con_q = round(256 * sum(b for b, _, _ in on_ops) / len(on_ops))          # in-sample c_on
    cal = calib(rep, con_q)
    await load(dut, cal)
    ref = r3_ref.DetectorRef(cal)
    out = {"calib": cal.__dict__, "var_off_q": ref.var_off, "thr2": ref.thr2,
           "c_on": {"con_q": con_q, "counts": con_q / 256, "label": "IN-SAMPLE (mean of the replayed 8192 CM-on ops)"}}

    await segment(dut, ref, "off_replay", [(r["b0"], 0, r["t"]) for r in rep["ops_off"]], out)
    on = await segment(dut, ref, "on_replay", on_ops, out)
    old = await segment(dut, ref, "old_rule", [(b, 0, t) for b, _, t in on_ops], out)
    bnd = boundary_ops(ref)
    await segment(dut, ref, "boundary", bnd, out)
    # sustained 10 LSB from c_on on every CM op at the median T (21): the block threshold is ~8.6 LSB
    # per op, the per-op one ~28 LSB (thr * sqrt(v(21) / var_off))
    c = round(con_q / 256)
    pw = await segment(dut, ref, "power", [(c + 10, 1, 21)] * (r3_ref.N_BLK * 8), out)
    rnd = []
    while len(rnd) < 3000:
        cm = random.random() < 0.7
        for _ in range(random.randint(1, 40)):
            rnd.append((c + random.randint(-70, 70), int(cm), random.randint(0, 63) if cm else 0))
    await segment(dut, ref, "random", rnd, out)
    # no c_on: every CM op held, nothing pushed (fail closed); then the c_on calibration back
    cal0 = r3_ref.Calib(**{**cal.__dict__, "con_q": 0})
    await load(dut, cal0)
    ref = r3_ref.DetectorRef(cal0)
    nc = await segment(dut, ref, "no_con", on_ops[:11 * 6], out)
    # C-08 (c): selectable block size, bit-exact against the reference at every size
    blk = {}
    for sel in (1, 2, 3):
        calb = r3_ref.Calib(**{**cal.__dict__, "blk_sel": sel})
        dut.blk_sel.value = sel
        await load(dut, calb)
        ref = r3_ref.DetectorRef(calb)
        size = r3_ref.block_size(sel)
        st = await segment(dut, ref, f"blk{sel}_replay", on_ops[:size * 12], out)
        blk[sel] = st
    # 88 ops at the |d| saturation: S = 88 * 0xFFFFF (27 bits + sign), V summed over 88 ops
    sat = await segment(dut, ref, "blk3_saturated", [(c + 70000, 1, 63)] * 88, out)
    # a shift the 11-op block misses and the 88-op block catches (same calibration, same ops)
    shift_ops = [(c + 5, 1, 21)] * 88          # block threshold per op: ~8.6 at 11 ops, ~3.0 at 88
    s88 = await segment(dut, ref, "blk3_small_shift", shift_ops, out)
    dut.blk_sel.value = 0
    cal11 = r3_ref.Calib(**{**cal.__dict__, "blk_sel": 0})
    await load(dut, cal11)
    ref = r3_ref.DetectorRef(cal11)
    s11 = await segment(dut, ref, "blk0_small_shift", shift_ops, out)
    out["median_centred_replay_ref_only"] = replay_ref(r3_ref.Calib(**{**cal.__dict__, "con_q": cal.median * 256}), on_ops)

    out["checks"] = {"on_replay_zero_block_hits": on["block_hits"] == 0,
                     "old_rule_fails_on_replay": old["r1_off"] > 0,
                     "boundary_nonvacuous": len(bnd) > 0,
                     "power_block_hits_per_op_silent": pw["block_hits"] > 0 and pw["op_hits"] == 0,
                     "no_con_all_held": nc["op_hits"] == nc["ops"] and nc["block_hits"] == 0,
                     "blk_sel_replays_judged": all(blk[s]["ops"] == r3_ref.block_size(s) * 12 for s in blk),
                     "blk3_saturated_block_hits": sat["block_hits"] == 1,
                     "blk3_catches_shift_blk0_misses": s88["block_hits"] > 0 and s11["block_hits"] == 0}
    json.dump(out, open(os.environ["R3_TB_RESULT"], "w"), indent=1)
    assert all(out["checks"].values()), out["checks"]
    out["result"] = "pass"
    json.dump(out, open(os.environ["R3_TB_RESULT"], "w"), indent=1)

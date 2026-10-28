"""fsm_r3 + detector_r3 (fd_top.sv): the two A-R3-4 mode-transition fixes, RTL-SIM.

  bounce     margin_q latched in DEGRADED, then an executed VERDICT TRUSTED: the state must land in
             TRUSTED and stay there (A-R3-4 (a): clear_hist is combinational on TRUSTED entry). The
             pre-fix RTL (registered clear) enters TRUSTED, sees the stale margin_q and bounces back.
  carry      w 16 / n 4 / q 1: 15 CM-off judgements in TRUSTED with one rung-1 hit, VERDICT DEGRADED,
             one clean CM block: no margin event (A-R3-4 (e): the window is cleared on the mode
             switch). The pre-fix RTL completes the CM-off window with the CM judgement -> margin_q.
Each scenario records what it saw; the bench asserts the fixed behaviour. The mutation controls
(verify_r3 sim stage) run this bench on the pre-fix variants and must see it FAIL.
"""
import json
import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

S_UNCAL, S_TRUSTED, S_DEGRADED = 3, 4, 5
V_TRUSTED, V_DEGRADED = 0, 1


async def pulse(dut, name, **vals):
    await FallingEdge(dut.clk)
    for k, v in vals.items():
        getattr(dut, k).value = v
    getattr(dut, name).value = 1
    await FallingEdge(dut.clk)
    getattr(dut, name).value = 0


async def load(dut, **cal):
    await FallingEdge(dut.clk)
    for k, v in cal.items():
        getattr(dut, f"cal_{k}").value = v
    await pulse(dut, "cal_load")
    for _ in range(400):
        await FallingEdge(dut.clk)
        if int(dut.calibrated.value):
            await ClockCycles(dut.clk, 2)          # the FSM takes the calibration the next cycle
            return
    raise AssertionError("never calibrated")


async def op(dut, b0, cm, t=21):
    await pulse(dut, "v_valid", b0=b0, v_cm=int(cm), v_t=t)
    await ClockCycles(dut.clk, 8)


async def verdict(dut, code):
    await pulse(dut, "x_verdict", x_verdict_code=code)


async def states(dut, n):
    out = []
    for _ in range(n):
        await FallingEdge(dut.clk)
        out.append(int(dut.state.value))
    return out


@cocotb.test()
async def mode_transitions(dut):
    cocotb.start_soon(Clock(dut.clk, 40, units="ns").start())
    for s in ("helper_set", "puf_done", "kdf_done", "x_verdict", "x_clear", "x_verdict_code", "cal_load",
              "cal_median", "cal_mad", "cal_con", "cal_k1", "cal_w", "cal_n", "cal_q", "cal_se2", "cal_sr2",
              "v_valid", "v_cm", "b0", "v_t"):
        getattr(dut, s).value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    dut.helper_set.value = 1
    await ClockCycles(dut.clk, 2)
    await pulse(dut, "puf_done")
    await pulse(dut, "kdf_done")
    out = {}
    base = dict(median=100, mad=1, k1=9, se2=353, sr2=378, con=100 * 256)

    # ---- bounce: w 1 / n 2 / q 1 -> one rung-1 block push is a margin window -> margin_q
    await load(dut, **base, w=1, n=2, q=1)
    assert int(dut.state.value) == S_TRUSTED, "UNCAL did not enter TRUSTED on calibration"
    await verdict(dut, V_DEGRADED)
    await ClockCycles(dut.clk, 2)
    for _ in range(11):
        await op(dut, 200, True)                       # a block far from c_on
    mq = int(dut.margin_q.value)
    await FallingEdge(dut.clk)                         # the verdict pulse, sampled from its own cycle
    dut.x_verdict_code.value = V_TRUSTED
    dut.x_verdict.value = 1
    seen = []
    for i in range(20):
        await FallingEdge(dut.clk)
        dut.x_verdict.value = 0
        seen.append(int(dut.state.value))
    out["bounce"] = {"margin_q_before": mq, "states_after_verdict": seen,
                     "bounced": S_TRUSTED in seen and seen[-1] == S_DEGRADED,
                     "final": seen[-1], "margin_q_after": int(dut.margin_q.value)}
    json.dump(out, open(os.environ["R3_TB_RESULT"], "w"), indent=1)
    assert mq == 1, f"scenario vacuous: margin_q not latched in DEGRADED {out['bounce']}"
    assert seen[-1] == S_TRUSTED and not out["bounce"]["bounced"] and set(seen) == {S_TRUSTED}, \
        f"bounce: VERDICT TRUSTED with a latched margin_q did not stay in TRUSTED {out['bounce']}"

    # ---- carry-over: w 16 / n 4 / q 1
    await load(dut, **base, w=16, n=4, q=1)
    assert int(dut.state.value) == S_TRUSTED
    for i in range(15):
        await op(dut, 150 if i == 7 else 100, False)  # 15 CM-off judgements, one rung-1 hit
    wpos_off = int(dut.dbg_wpos.value)
    await verdict(dut, V_DEGRADED)
    await ClockCycles(dut.clk, 2)
    for _ in range(11):
        await op(dut, 100, True)                       # one clean CM block (at c_on)
    out["carry"] = {"wpos_after_cm_off": wpos_off, "state": int(dut.state.value),
                    "margin_q": int(dut.margin_q.value), "wpos": int(dut.dbg_wpos.value),
                    "hist": int(dut.dbg_hist.value)}
    json.dump(out, open(os.environ["R3_TB_RESULT"], "w"), indent=1)
    assert wpos_off == 15 and out["carry"]["state"] == S_DEGRADED, f"scenario vacuous {out['carry']}"
    assert out["carry"]["margin_q"] == 0 and out["carry"]["hist"] == 0, \
        f"carry-over: a CM-on judgement completed a CM-off window {out['carry']}"
    out["result"] = "pass"
    json.dump(out, open(os.environ["R3_TB_RESULT"], "w"), indent=1)

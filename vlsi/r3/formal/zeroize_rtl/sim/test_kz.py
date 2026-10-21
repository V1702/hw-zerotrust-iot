"""RTL-SIM of the kz harness (real fsm_r3 + kdf glue + real hkdf_r3/sha256_r3) from reset.

Checks the SAME properties as the formal model, line for line (formal text in the comment
above each check). Sampling: every falling edge = one formal step (all state is posedge
registered, inputs are driven only at falling edges, so the async2sync model and this
sim see the same per-step values). $past(x) = the value sampled one step earlier.
"""
import json
import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

ALARM, UNCAL = 6, 3
HOLD = 8                                          # ALARM cycles observed
INPUTS = ("rst_n", "helper_set", "puf_done", "calibrated", "both", "margin_q", "x_verdict",
          "x_clear", "x_verdict_code", "response")


def snap(dut):
    k = dut.u_kdf
    return {"rst_n": int(dut.rst_n.value), "state": int(dut.state.value),
            "zero_aes": int(dut.zero_aes.value), "kdf_pending": int(dut.kdf_pending.value),
            "run": int(k.run.value), "prk": int(k.prk.value), "ms": int(k.ms.value),
            "tmp": int(k.tmp.value), "hash": int(k.hash.value), "sha_fz": int(k.sha_fz.value),
            "in": {n: int(getattr(dut, n).value) for n in INPUTS}}


def body(s):
    # formal: !run && prk == 0 && ms == 0 && tmp == 0 && hash == 0 && sha_fz
    return (not s["run"] and s["prk"] == 0 and s["ms"] == 0 and s["tmp"] == 0
            and s["hash"] == 0 and s["sha_fz"] == 1)


@cocotb.test()
async def kz_from_reset(dut):
    variant, prop = os.environ["KZ_VARIANT"], os.environ["KZ_PROP"]
    cocotb.start_soon(Clock(dut.clk, 40, units="ns").start())
    for n in ("helper_set", "puf_done", "calibrated", "both", "margin_q", "x_verdict",
              "x_clear", "x_verdict_code"):
        getattr(dut, n).value = 0
    dut.response.value = 0x5A3C96
    dut.rst_n.value = 0                           # formal: initial assume (!rst_n)
    trace, viol, kz_viol = [], None, None
    alarm_at, step = None, 0
    while True:
        await FallingEdge(dut.clk)
        s = snap(dut)
        trace.append(s)
        p = trace[-2] if len(trace) > 1 else None
        # kz_top: always_comb if (rst_n && zero_aes) assert (!kdf_pending);
        if s["rst_n"] and s["zero_aes"] and s["kdf_pending"] and kz_viol is None:
            kz_viol = step
        if prop == "strict":
            # hkdf: always_comb if (rst_n && zeroize_aes) assert (<body>);
            bad = s["rst_n"] and s["zero_aes"] and not body(s)
        else:
            # hkdf: always @(posedge clk) if (rst_n && zeroize_aes && $past(zeroize_aes)
            #        && $past(rst_n)) assert (<body>);
            bad = (p is not None and s["rst_n"] and s["zero_aes"] and p["zero_aes"]
                   and p["rst_n"] and not body(s))
        if bad and viol is None:
            viol = step
        if s["state"] == ALARM and alarm_at is None:
            alarm_at = step
        if alarm_at is not None and step - alarm_at >= HOLD:
            break
        assert step < 3000, f"no ALARM by step {step}, state {s['state']}"
        # stimulus for the NEXT step, driven at the falling edge (free inputs in formal)
        dut.rst_n.value = 0 if step < 1 else 1
        dut.helper_set.value = 1
        dut.puf_done.value = 1
        dut.both.value = int(s["state"] == UNCAL)  # one both-rungs verdict once UNCAL
        step += 1
    kdf_steps = [i for i, t in enumerate(trace) if t["state"] == 2]
    e = trace[alarm_at]
    res = {"variant": variant, "property": prop, "tool": "sim (cocotb + icarus, sv2v)",
           "verdict": "FAIL" if viol is not None or kz_viol is not None else "PASS",
           "violation_step": viol, "kz_top_assert_violation_step": kz_viol,
           "alarm_entry_step": alarm_at, "cover_state_eq_6_reached_at_step": alarm_at,
           "s_kdf_dwell_steps": len(kdf_steps),
           "at_alarm_entry": {k: hex(e[k]) for k in ("hash", "prk", "ms", "tmp")}
           | {"sha_fz": e["sha_fz"], "run": e["run"]},
           "at_alarm_entry_plus_1": {k: hex(trace[alarm_at + 1][k]) for k in ("hash", "prk", "ms", "tmp")}
           | {"sha_fz": trace[alarm_at + 1]["sha_fz"]},
           "assumes_checked": {
               "initial assume (!rst_n)": trace[0]["rst_n"] == 0},
           "steps": len(trace)}
    assert res["assumes_checked"]["initial assume (!rst_n)"], "trace violates the formal assume"
    json.dump(res, open(os.environ["KZ_OUT"], "w"), indent=1)
    # every input on every step + the observed state: replay_alarm.py re-drives this exact
    # sequence into the formal model
    json.dump({"inputs": [t["in"] for t in trace], "state": [t["state"] for t in trace],
               "kdf_pending": [t["kdf_pending"] for t in trace], "zero_aes": [t["zero_aes"] for t in trace],
               "alarm_entry_step": alarm_at}, open(os.environ["KZ_OUT"].replace(".json", "_stim.json"), "w"))
    dut._log.info(json.dumps(res))

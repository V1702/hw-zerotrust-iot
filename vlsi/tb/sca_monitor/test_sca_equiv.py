"""
test_sca_equiv.py — RIGOROUS functional-equivalence harness for the SCA monitor
feature extractor across its implementation variants (base / _hf / _hf2).

The standard test_sca_monitor.py couples the attack stimulus PHASE to the
capture latency (its `attack` square wave is a function of a per-run cycle
counter that resets, while the DUT's window phase is continuous). A deeper
pipeline shifts when capture starts, so it averages a different set of windows
— which makes its centroids latency-dependent and therefore useless as an
equivalence proof.

This harness removes that coupling: it drives ONE continuous, deterministic
sim_activity / op stream (a pure function of the absolute clock since reset,
identical for every variant) and records EVERY feature vector in EMISSION
ORDER. Because all variants share the same 32-sample windowing and the same
sensor, the Nth emitted vector covers the Nth window in every variant — only
the emit cycle differs (latency). Writing the ordered vectors to
vlsi/reports/equiv_<TOPLEVEL>.json lets an external diff prove that variant B
produces bit-identical vectors to variant A, window for window.
"""
import json
import os
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge

from tb_utils import clock_gen, reset_dut

REPORTS = Path(__file__).resolve().parents[2] / "reports"

FEATURE_WINDOW = 32
SENSOR_WINDOW = 8
N_FEATURES = 16
N_VECTORS = 12            # feature vectors to capture (in emission order)


def activity_for(cyc):
    """Deterministic, phase-fixed stimulus (function of absolute clock only).

    Rich enough to exercise mean/variance/range and a clear periodic component:
      * slow stepped baseline      -> non-trivial mean / drift
      * period-64 square wave       -> lights a specific WHT sequency bin
      * deterministic LFSR-ish wobble (cyc-derived) -> non-zero variance
    """
    base = 300 + 80 * ((cyc // 97) % 5)
    periodic = 220 if ((cyc >> 5) & 1) else 0
    wobble = ((cyc * 2654435761) >> 7) & 0x3F        # 0..63, deterministic
    return (base + periodic + wobble) & 0xFFFF


def parse_features(v):
    return [(v >> (240 - 16 * i)) & 0xFFFF for i in range(N_FEATURES)]


@cocotb.test()
async def test_sca_equiv_capture(dut):
    top = os.environ.get("TOPLEVEL", "unknown")
    cocotb.start_soon(clock_gen(dut.clk))
    dut.sim_activity.value = 0
    dut.op_start.value = 0
    dut.op_done.value = 0
    await reset_dut(dut)

    vecs = []
    counting = False
    done_at = -1
    next_start = 20
    idx = 0
    cyc = 0
    cap = N_VECTORS * FEATURE_WINDOW * SENSOR_WINDOW + 8000

    while len(vecs) < N_VECTORS and cyc < cap:
        await RisingEdge(dut.clk)
        cyc += 1
        dut.sim_activity.value = activity_for(cyc)

        # deterministic op timing markers (jittered durations, fixed schedule)
        os_, od_ = 0, 0
        if (not counting) and cyc >= next_start:
            os_ = 1
            counting = True
            done_at = cyc + (30 + (idx % 6) * 12)
            idx += 1
        if counting and cyc == done_at:
            od_ = 1
            counting = False
            next_start = cyc + 9
        dut.op_start.value = os_
        dut.op_done.value = od_

        if int(dut.feature_valid.value) == 1:
            vecs.append(parse_features(int(dut.features.value)))

    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / f"equiv_{top}.json"
    out.write_text(json.dumps({"top": top, "n": len(vecs), "vectors": vecs}, indent=2))
    dut._log.info("equiv: captured %d vectors -> %s", len(vecs), out.name)
    for i, v in enumerate(vecs):
        dut._log.info("  win[%2d] = %s", i, v)

    assert len(vecs) == N_VECTORS, f"{top}: captured {len(vecs)}/{N_VECTORS}"

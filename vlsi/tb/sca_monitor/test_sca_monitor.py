"""
test_sca_monitor.py — cocotb verification of the SCA Monitor (patent core).

Drives the monitor with two switching-activity regimes and checks that the
on-chip hardware feature extractor (a) produces STABLE feature vectors for
steady ("normal") activity and (b) produces clearly DIFFERENT feature
vectors for an "attack-like" periodic regime — i.e. the two classes are
SEPARABLE in the HW feature space the AI engine consumes.

  normal : constant switching activity            -> low variance, flat WHT
  attack : periodic high-amplitude activity        -> high range, a lit WHT bin
           (models a repetitive DPA-style crypto loop) + timing jitter

Also validates the AXI4-Lite feature readback path and the ID register.

Writes vlsi/reports/sim_sca.json
  {passed, metrics:{feature_count, separability_metric, steady_features_stable}}.
"""
import json
import math
from pathlib import Path
from statistics import mean

import cocotb
from cocotb.triggers import RisingEdge

from tb_utils import clock_gen, reset_dut, axi_read, axi_write

REPORTS = Path(__file__).resolve().parents[2] / "reports"

FEATURE_WINDOW = 32
SENSOR_WINDOW = 8
N_FEATURES = 16

REG_FEATURE0 = 0x00
REG_STATUS = 0x40
REG_CTRL = 0x44
REG_ID = 0x48
SCA_MAGIC = 0x5CA0_0001

SEP_THRESHOLD = 20.0          # min centroid L2 distance for "separable"


def activity_for(pattern, cyc):
    if pattern == "normal":
        return 400                                   # steady switching
    # attack: square wave, period 64 cycles (= 8 sensor samples)
    return 100 if ((cyc >> 5) & 1) == 0 else 900


def parse_features(v):
    """Unpack the 256-bit features bus into 16 x 16-bit ints (feature 0 = MSBs)."""
    return [(v >> (240 - 16 * i)) & 0xFFFF for i in range(N_FEATURES)]


async def run_pattern(dut, pattern, n_windows, start_cyc):
    """Drive one activity regime; capture n_windows feature vectors."""
    vecs = []
    st = {"counting": False, "done_at": -1, "next_start": start_cyc + 5, "idx": 0}
    cyc = 0
    cap = n_windows * FEATURE_WINDOW * SENSOR_WINDOW * 4 + 4000
    while len(vecs) < n_windows and cyc < cap:
        await RisingEdge(dut.clk)
        cyc += 1
        dut.sim_activity.value = activity_for(pattern, cyc)

        # operation timing markers: normal = constant 50-cycle ops,
        # attack = jittered 30..105-cycle ops (constant-time violation)
        os_, od_ = 0, 0
        if (not st["counting"]) and cyc >= st["next_start"]:
            os_ = 1
            st["counting"] = True
            dur = 50 if pattern == "normal" else (30 + (st["idx"] % 6) * 15)
            st["done_at"] = cyc + dur
            st["idx"] += 1
        if st["counting"] and cyc == st["done_at"]:
            od_ = 1
            st["counting"] = False
            st["next_start"] = cyc + 10
        dut.op_start.value = os_
        dut.op_done.value = od_

        if int(dut.feature_valid.value) == 1:
            vecs.append(parse_features(int(dut.features.value)))
    assert len(vecs) == n_windows, f"{pattern}: only {len(vecs)}/{n_windows} windows"
    return vecs


def centroid(vecs):
    return [mean(v[i] for v in vecs) for i in range(N_FEATURES)]


@cocotb.test()
async def test_sca_monitor_separability(dut):
    cocotb.start_soon(clock_gen(dut.clk))
    dut.sim_activity.value = 0
    dut.op_start.value = 0
    dut.op_done.value = 0
    await reset_dut(dut)

    # warm up one window so the first captured vector is fully formed
    normal = await run_pattern(dut, "normal", 6, start_cyc=0)
    attack = await run_pattern(dut, "attack", 6, start_cyc=0)

    c_norm = centroid(normal)
    c_atk = centroid(attack)

    # separability = Euclidean distance between class centroids
    separability = math.sqrt(sum((a - b) ** 2 for a, b in zip(c_norm, c_atk)))

    # stability = per-feature spread across the steady (normal) windows
    spreads = []
    for i in range(N_FEATURES):
        col = [v[i] for v in normal]
        spreads.append(max(col) - min(col))
    # steady features are "stable" if each varies little vs its magnitude
    steady_stable = all(
        sp <= 6 + 0.15 * abs(c_norm[i]) for i, sp in enumerate(spreads))

    dut._log.info("normal centroid = %s", [round(x, 1) for x in c_norm])
    dut._log.info("attack centroid = %s", [round(x, 1) for x in c_atk])
    dut._log.info("separability=%.2f  max_spread=%d  stable=%s",
                  separability, max(spreads), steady_stable)

    # ---- AXI readback path: freeze (enable=0), verify regs == packed bus ----
    await axi_write(dut, REG_CTRL, 0x2)            # enable=0, irq_enable=1
    await RisingEdge(dut.clk)
    packed = parse_features(int(dut.features.value))
    axi_ok = True
    for i in range(N_FEATURES):
        rd = await axi_read(dut, REG_FEATURE0 + 4 * i) & 0xFFFF
        if rd != packed[i]:
            axi_ok = False
            dut._log.error("AXI feat[%d]=0x%04x != bus 0x%04x", i, rd, packed[i])
    ident = await axi_read(dut, REG_ID)
    status = await axi_read(dut, REG_STATUS)
    axi_ok = axi_ok and (ident == SCA_MAGIC) and (status & 0x1)
    await axi_write(dut, REG_CTRL, 0x3)            # re-enable

    metrics = {
        "feature_count": N_FEATURES,
        "separability_metric": round(separability, 3),
        "steady_features_stable": bool(steady_stable),
        "axi_readback_ok": bool(axi_ok),
        "normal_centroid": [round(x, 1) for x in c_norm],
        "attack_centroid": [round(x, 1) for x in c_atk],
    }
    passed = (separability > SEP_THRESHOLD) and steady_stable and axi_ok \
        and (N_FEATURES >= 8)

    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "sim_sca.json").write_text(json.dumps(
        {"target": "sim-sca", "passed": passed, "metrics": metrics}, indent=2))

    assert separability > SEP_THRESHOLD, \
        f"separability {separability:.2f} <= {SEP_THRESHOLD} (classes not separable)"
    assert steady_stable, f"steady features unstable (max spread {max(spreads)})"
    assert axi_ok, "AXI feature readback / ID / status check failed"
    dut._log.info("SCA monitor test PASSED (separability=%.2f)", separability)

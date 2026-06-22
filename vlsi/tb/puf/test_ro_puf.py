"""
test_ro_puf.py — cocotb verification of the Ring-Oscillator PUF.

Two PUF quality metrics, using the seeded SIM variation profile to emulate
manufacturing variation (see ro_puf.sv header for the methodology):

  UNIQUENESS (inter-chip): K independent seeds == K "chips". Average pairwise
    Hamming distance between their responses should be ~50% (ideal PUF).
    Assert in [40%, 60%].

  RELIABILITY (intra-chip): re-evaluate each chip with small injected noise
    (temperature/voltage drift proxy). Responses should be stable >90%.

Writes vlsi/reports/sim_puf.json {passed, metrics:{uniqueness_pct,
reliability_pct, ...}}.
"""
import json
import random
from pathlib import Path
from statistics import mean

import cocotb
from cocotb.triggers import RisingEdge, ClockCycles

from tb_utils import clock_gen, reset_dut

# Must match ro_puf.sv defaults (the tb Makefile does not override params).
M_RO = 128
RESP_W = 64
FREQ_W = 16

# Experiment knobs
K_CHIPS = 10        # number of emulated chips (seeds)
T_NOISE = 5         # noisy re-evaluations per chip (reliability)
NOISE = 40          # +/- injected freq noise (drift proxy)
FMIN, FMAX = 1000, 60000

REPORTS = Path(__file__).resolve().parents[2] / "reports"


def _pack_freq(freqs):
    """Pack per-RO frequency words into the flat sim_freq bus value."""
    val = 0
    for i, f in enumerate(freqs):
        val |= (int(f) & ((1 << FREQ_W) - 1)) << (FREQ_W * i)
    return val


async def measure(dut, freqs):
    """Run one PUF measurement with the given per-RO frequency profile.

    `done` is held high between runs, so after issuing start we wait one edge
    for the FSM's done<=0 (at start) to propagate before polling for the fresh
    done — otherwise a stale done=1 would be sampled and the run skipped.
    """
    dut.sim_freq.value = _pack_freq(freqs)
    # start pulse (DUT in IDLE)
    await RisingEdge(dut.clk)
    dut.start.value = 1
    await RisingEdge(dut.clk)
    dut.start.value = 0
    await RisingEdge(dut.clk)          # let done<=0 (from start) become visible
    # wait for fresh completion
    while int(dut.done.value) == 0:
        await RisingEdge(dut.clk)
    await ClockCycles(dut.clk, 1)
    return int(dut.response.value)


def _hamming(a, b):
    return bin(a ^ b).count("1")


@cocotb.test()
async def test_ro_puf_uniqueness_reliability(dut):
    cocotb.start_soon(clock_gen(dut.clk))
    dut.start.value = 0
    dut.sim_freq.value = 0
    await reset_dut(dut)

    master = random.Random(0xA5A5_1234)

    # ---- enroll K chips (independent seeds) ----
    chips = []
    for _ in range(K_CHIPS):
        seed = master.randrange(1 << 31)
        crng = random.Random(seed)
        freqs = [crng.randint(FMIN, FMAX) for _ in range(M_RO)]
        chips.append((seed, freqs))

    base = []
    for _, freqs in chips:
        base.append(await measure(dut, freqs))

    # ---- uniqueness: average pairwise Hamming distance ----
    dists = []
    for i in range(K_CHIPS):
        for j in range(i + 1, K_CHIPS):
            dists.append(_hamming(base[i], base[j]) / RESP_W * 100.0)
    uniqueness = mean(dists)

    # ---- reliability: stability under injected noise ----
    sims = []
    for idx, (seed, freqs) in enumerate(chips):
        nrng = random.Random(seed ^ 0xBEEF)
        for _ in range(T_NOISE):
            noisy = [min(FMAX, max(FMIN, f + nrng.randint(-NOISE, NOISE))) for f in freqs]
            r = await measure(dut, noisy)
            same = RESP_W - _hamming(r, base[idx])
            sims.append(same / RESP_W * 100.0)
    reliability = mean(sims)

    dut._log.info("PUF uniqueness=%.2f%%  reliability=%.2f%%", uniqueness, reliability)

    metrics = {
        "uniqueness_pct": round(uniqueness, 2),
        "reliability_pct": round(reliability, 2),
        "response_bits": RESP_W, "chips": K_CHIPS,
        "ring_oscillators": M_RO,
    }
    passed = (40.0 <= uniqueness <= 60.0) and (reliability > 90.0)

    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "sim_puf.json").write_text(json.dumps(
        {"target": "sim-puf", "passed": passed, "metrics": metrics}, indent=2))

    assert 40.0 <= uniqueness <= 60.0, f"uniqueness {uniqueness:.1f}% outside [40,60]"
    assert reliability > 90.0, f"reliability {reliability:.1f}% <= 90"
    dut._log.info("RO-PUF test PASSED")

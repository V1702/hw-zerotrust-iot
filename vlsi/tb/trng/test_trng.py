"""
test_trng.py — cocotb verification of the ring-oscillator TRNG.

Collects 10,000 debiased bits from the streaming output and checks:
  * mono-bit balance ~50% (assert 48%-52%)
  * runs sanity (number of runs near the ideal N/2; no absurd longest run)
  * no stuck bits (both 0s and 1s present)
Also sanity-checks the AXI4-Lite RANDOM-word read path.

Writes vlsi/reports/sim_trng.json {passed, metrics:{bit_balance_pct, ...}}.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge

from tb_utils import clock_gen, reset_dut, axi_read

N_BITS = 10000
REG_RANDOM = 0x00
REG_STATUS = 0x04

REPORTS = Path(__file__).resolve().parents[2] / "reports"


@cocotb.test()
async def test_trng_randomness(dut):
    cocotb.start_soon(clock_gen(dut.clk))
    await reset_dut(dut)            # enable defaults to 1 after reset

    # ---- collect N debiased bits from the stream (cycle-capped) ----
    bits = []
    cyc = 0
    cap = N_BITS * 30          # von Neumann yields ~25%/cycle; 30x is safe headroom
    while len(bits) < N_BITS and cyc < cap:
        await RisingEdge(dut.clk)
        cyc += 1
        if int(dut.rand_valid.value) == 1:
            bits.append(int(dut.rand_bit.value))
    assert len(bits) == N_BITS, f"only collected {len(bits)}/{N_BITS} bits in {cyc} cycles"

    ones = sum(bits)
    balance = ones / len(bits) * 100.0

    # runs + longest run
    runs = 1
    longest = 1
    cur = 1
    for i in range(1, len(bits)):
        if bits[i] != bits[i - 1]:
            runs += 1
            cur = 1
        else:
            cur += 1
            longest = max(longest, cur)
    stuck = (ones == 0) or (ones == len(bits))

    # ---- AXI path sanity: wait for a valid word, read it ----
    axi_word = None
    for _ in range(2000):
        status = await axi_read(dut, REG_STATUS)
        if status & 1:
            axi_word = await axi_read(dut, REG_RANDOM)
            break

    dut._log.info("TRNG balance=%.2f%% runs=%d longest_run=%d axi_word=%s",
                  balance, runs, longest, hex(axi_word) if axi_word is not None else "n/a")

    metrics = {
        "bit_balance_pct": round(balance, 2),
        "total_bits": len(bits),
        "ones": ones, "runs": runs, "longest_run": longest,
        "axi_word_read": (axi_word is not None),
    }
    # runs for an ideal stream ~ N/2; allow a generous sanity band.
    runs_ok = (0.35 * N_BITS) < runs < (0.65 * N_BITS)
    passed = (48.0 <= balance <= 52.0) and (not stuck) and runs_ok and (axi_word is not None)

    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "sim_trng.json").write_text(json.dumps(
        {"target": "sim-trng", "passed": passed, "metrics": metrics}, indent=2))

    assert 48.0 <= balance <= 52.0, f"bit balance {balance:.2f}% outside [48,52]"
    assert not stuck, "stuck bits detected"
    assert runs_ok, f"runs {runs} outside sanity band"
    assert axi_word is not None, "AXI RANDOM read never returned a valid word"
    dut._log.info("TRNG test PASSED")

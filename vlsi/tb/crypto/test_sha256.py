"""
test_sha256.py — cocotb verification of the SHA-256 core (FIPS 180-4)
against standard known-answer vectors.

The core hashes ONE padded 512-bit block from the standard IV, so the
testbench performs SHA-256 padding in Python and feeds single-block
messages (length <= 55 bytes).  Expected digests are taken from Python's
hashlib (stdlib) — including the canonical "abc" and empty-string vectors.

Writes vlsi/reports/sim_sha256.json
  {passed, metrics:{vectors_passed, vectors_total}}.
"""
import json
import hashlib
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge, ClockCycles

from tb_utils import clock_gen, reset_dut

REPORTS = Path(__file__).resolve().parents[2] / "reports"

# Single-block messages (<= 55 bytes so message+padding fit one 512-bit block).
MESSAGES = [
    b"abc",                                             # FIPS 180-4 example
    b"",                                                # empty string
    b"The quick brown fox jumps over the lazy dog",     # 43 bytes
    b"abcdbcdecdefdefgefghfghighijhijk",                # 32 bytes
]


def pad_single_block(msg: bytes) -> int:
    """SHA-256 pad a <=55-byte message into one 512-bit block (as an int)."""
    assert len(msg) <= 55, "message too long for a single block"
    bitlen = len(msg) * 8
    padded = msg + b"\x80"
    padded += b"\x00" * (56 - len(padded))
    padded += bitlen.to_bytes(8, "big")
    assert len(padded) == 64
    return int.from_bytes(padded, "big")


async def run_sha(dut, block_int):
    """Drive one block through the core; return the 256-bit digest int."""
    dut.block.value = block_int
    await RisingEdge(dut.clk)
    dut.start.value = 1
    await RisingEdge(dut.clk)
    dut.start.value = 0
    await RisingEdge(dut.clk)          # let done<=0 (from start) propagate
    while int(dut.done.value) == 0:
        await RisingEdge(dut.clk)
    await ClockCycles(dut.clk, 1)
    return int(dut.hash.value)


@cocotb.test()
async def test_sha256_kat(dut):
    cocotb.start_soon(clock_gen(dut.clk))
    dut.start.value = 0
    dut.block.value = 0
    await reset_dut(dut)

    vectors_total = len(MESSAGES)
    vectors_passed = 0

    for i, msg in enumerate(MESSAGES):
        exp = int.from_bytes(hashlib.sha256(msg).digest(), "big")
        got = await run_sha(dut, pad_single_block(msg))
        ok = (got == exp)
        if ok:
            vectors_passed += 1
        dut._log.info("vec %d (%r): got=%064x exp=%064x %s",
                      i, msg[:16], got, exp, "OK" if ok else "MISMATCH")

    metrics = {"vectors_passed": vectors_passed, "vectors_total": vectors_total}
    passed = (vectors_passed == vectors_total)

    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "sim_sha256.json").write_text(json.dumps(
        {"target": "sim-crypto/sha256", "passed": passed, "metrics": metrics},
        indent=2))

    assert vectors_passed == vectors_total, \
        f"SHA-256 KAT {vectors_passed}/{vectors_total} passed"
    dut._log.info("SHA-256 KAT test PASSED (%d/%d)", vectors_passed, vectors_total)

"""
test_aes256.py — cocotb verification of the AES-256 cores against NIST
known-answer test (KAT) vectors.

DUT: aes_tb_top, which holds the reference core (aes256_core) and the
first-order masked core (aes256_masked) in parallel.

Checks, in one simulation:
  1. KAT — reference ciphertext == NIST expected, for every vector
       * FIPS-197 Appendix C.3 (AES-256 example)
       * NIST SP800-38A F.1.5/F.1.6 ECB-AES-256 (4 blocks)
  2. MASKED FUNCTIONAL EQUIVALENCE — masked ciphertext == reference
     ciphertext (and == expected) for every vector, under a non-zero
     random mask.  Masking changes the power signature, not the result.

Writes vlsi/reports/sim_aes256.json
  {passed, metrics:{vectors_passed, vectors_total, masked_matches_unmasked}}.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge, ClockCycles

from tb_utils import clock_gen, reset_dut

REPORTS = Path(__file__).resolve().parents[2] / "reports"

# ---- NIST AES-256 known-answer vectors (hex) ----
# (key, plaintext, expected_ciphertext)
KAT = [
    # FIPS-197 Appendix C.3
    ("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f",
     "00112233445566778899aabbccddeeff",
     "8ea2b7ca516745bfeafc49904b496089"),
    # NIST SP800-38A F.1.5/F.1.6 ECB-AES256 — 4 successive blocks
    ("603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4",
     "6bc1bee22e409f96e93d7e117393172a",
     "f3eed1bdb5d2a03c064b5a7e3db181f8"),
    ("603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4",
     "ae2d8a571e03ac9c9eb76fac45af8e51",
     "591ccb10d410ed26dc5ba74a31362870"),
    ("603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4",
     "30c81c46a35ce411e5fbc1191a0a52ef",
     "b6ed21b99ca6f4f9f153e7b1beafed1d"),
    ("603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4",
     "f69f2445df4f9b17ad2b417be66c3710",
     "23304b7a39f9f3ff067d8d8f9e24ecc7"),
]

MASK = 0x0f1e2d3c4b5a69788796a5b4c3d2e1f0   # non-zero mask (stand-in for TRNG)


async def run_aes(dut, key, pt, mask):
    """Drive one encryption on both cores; return (ref_ct, masked_ct)."""
    dut.key.value = key
    dut.plaintext.value = pt
    dut.mask_in.value = mask
    await RisingEdge(dut.clk)
    dut.start.value = 1
    await RisingEdge(dut.clk)
    dut.start.value = 0
    await RisingEdge(dut.clk)          # let done<=0 (from start) propagate
    while int(dut.done.value) == 0:
        await RisingEdge(dut.clk)
    # masked core has identical latency, but make sure it has also finished
    while int(dut.done_masked.value) == 0:
        await RisingEdge(dut.clk)
    await ClockCycles(dut.clk, 1)
    return int(dut.ciphertext.value), int(dut.ciphertext_masked.value)


@cocotb.test()
async def test_aes256_kat_and_masking(dut):
    cocotb.start_soon(clock_gen(dut.clk))
    dut.start.value = 0
    dut.key.value = 0
    dut.plaintext.value = 0
    dut.mask_in.value = 0
    await reset_dut(dut)

    vectors_total = len(KAT)
    vectors_passed = 0
    masked_matches = True

    for i, (k_hex, pt_hex, ct_hex) in enumerate(KAT):
        key = int(k_hex, 16)
        pt = int(pt_hex, 16)
        exp = int(ct_hex, 16)

        ref_ct, msk_ct = await run_aes(dut, key, pt, MASK)

        ref_ok = (ref_ct == exp)
        msk_ok = (msk_ct == exp)
        if ref_ok:
            vectors_passed += 1
        if not msk_ok:
            masked_matches = False

        dut._log.info(
            "vec %d: ref=%032x exp=%032x %s | masked=%032x %s",
            i, ref_ct, exp, "OK" if ref_ok else "MISMATCH",
            msk_ct, "OK" if msk_ok else "MISMATCH")

    metrics = {
        "vectors_passed": vectors_passed,
        "vectors_total": vectors_total,
        "masked_matches_unmasked": masked_matches,
    }
    passed = (vectors_passed == vectors_total) and masked_matches

    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "sim_aes256.json").write_text(json.dumps(
        {"target": "sim-crypto/aes256", "passed": passed, "metrics": metrics},
        indent=2))

    assert vectors_passed == vectors_total, \
        f"AES KAT {vectors_passed}/{vectors_total} passed"
    assert masked_matches, "masked AES ciphertext != reference (masking must be functionally transparent)"
    dut._log.info("AES-256 KAT + masked-equivalence test PASSED (%d/%d)",
                  vectors_passed, vectors_total)

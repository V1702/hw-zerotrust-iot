"""
test_aes_power.py — REAL-RTL TVLA campaign (Phase V8.2, Verilator).

Drives a fixed-vs-random plaintext campaign (fixed key) on both AES cores and
records the actual per-cycle working-state register (st_obs / sm_obs) from the
RTL simulation.  Writes:
  reports/saif/real_state_unmasked.txt   "<grp> <run> <cyc> <hex32>"
  reports/saif/real_state_masked.txt
  reports/saif/real_inputs.txt           "<grp> <run> <pt_hex> <mask_hex>"
so sca/tvla_real.py can compute the measured-RTL TVLA t-curve and
sca/model_vs_real.py can prove aes_rt_model is bit-exact with the silicon RTL.

Masked core gets a FRESH random mask per encryption (sound first-order config).
Deterministic PRNG (seeded) for reproducibility.
"""
import os
import random
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge

from tb_utils import clock_gen, reset_dut

REPORTS = Path(__file__).resolve().parents[2] / "reports" / "saif"

KEY    = 0x000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f
PT_FIX = 0x00112233445566778899aabbccddeeff
NCYC   = 15          # registered states captured per encryption (ARK + 14 rounds)


async def run_enc(dut, grp, rid, pt, mask, fu, fm, finp):
    dut.key.value = KEY
    dut.plaintext.value = pt
    dut.mask_in.value = mask
    await RisingEdge(dut.clk)
    dut.start.value = 1
    await RisingEdge(dut.clk)        # IDLE+start -> latches st<=pt^rk0 this edge
    dut.start.value = 0
    finp.write(f"{grp} {rid} {pt:032x} {mask:032x}\n")
    for c in range(NCYC):
        await RisingEdge(dut.clk)
        fu.write(f"{grp} {rid} {c} {int(dut.st_obs.value):032x}\n")
        fm.write(f"{grp} {rid} {c} {int(dut.sm_obs.value):032x}\n")
    for _ in range(4):               # let both cores return to IDLE
        await RisingEdge(dut.clk)


@cocotb.test()
async def tvla_campaign(dut):
    nfix  = int(os.environ.get("NFIX", "500"))
    nrand = int(os.environ.get("NRAND", "500"))
    rng = random.Random(int(os.environ.get("SEED", "8")))

    cocotb.start_soon(clock_gen(dut.clk))
    dut.start.value = 0
    dut.key.value = 0
    dut.plaintext.value = 0
    dut.mask_in.value = 0
    await reset_dut(dut)

    REPORTS.mkdir(parents=True, exist_ok=True)
    fu   = open(REPORTS / "real_state_unmasked.txt", "w")
    fm   = open(REPORTS / "real_state_masked.txt", "w")
    finp = open(REPORTS / "real_inputs.txt", "w")

    def r128():
        return rng.getrandbits(128)

    for i in range(nfix):
        await run_enc(dut, 0, i, PT_FIX, r128(), fu, fm, finp)
    for i in range(nrand):
        await run_enc(dut, 1, i, r128(), r128(), fu, fm, finp)

    fu.close(); fm.close(); finp.close()
    dut._log.info("real TVLA campaign done: nfix=%d nrand=%d cyc=%d", nfix, nrand, NCYC)

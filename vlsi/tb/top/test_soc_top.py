"""
test_soc_top.py — cocotb end-to-end verification of the Security SoC top.

Drives only the top-level AXI4-Lite host port (+ tamper pin) and proves the
whole integration works as a system:

  1. INTEGRATION   — after reset the Secure Control FSM runs its lifecycle
       RESET -> SELF_TEST -> PUF_ENROLL -> KEY_DERIVE and reaches IDLE with
       self_test_pass set and a non-zero device-key checksum (key derived).
  2. AES via AXI   — write a NIST AES-256 key + plaintext through the bus,
       trigger the (TRNG-masked) AES core, read the ciphertext back and check
       it against the FIPS-197 known-answer vector.
  3. SCA monitor   — while the AES operations run, the on-chip SCA monitor
       keeps producing feature vectors, and those produced during the crypto
       burst clearly differ from the idle baseline (the monitor sees the op).
  4. TAMPER        — assert tamper over AXI; the FSM jumps to ALARM and the
       key registers zeroize (checksum -> 0, key_valid -> 0).

Writes vlsi/reports/sim_top.json
  {passed, metrics:{integration_ok, aes_via_axi_ok, features_during_crypto,
                    tamper_zeroize_ok, ...}}.
"""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge, ClockCycles

from tb_utils import clock_gen, reset_dut, axi_read, axi_write

REPORTS = Path(__file__).resolve().parents[2] / "reports"

# ---- region bases (security_pkg BASE_*) ----
BASE_PUF, BASE_TRNG, BASE_AES = 0x1000, 0x2000, 0x3000
BASE_SHA, BASE_CTRLFSM, BASE_SCA = 0x4000, 0x5000, 0x6000

# ---- register offsets ----
REG_FSM_STATUS, REG_FSM_CTRL, REG_FSM_KEYSUM, REG_FSM_ID = 0x00, 0x04, 0x08, 0x0C
REG_AES_KEY0, REG_AES_PT0 = 0x00, 0x20
REG_AES_CTRL, REG_AES_STATUS, REG_AES_CT0, REG_AES_ID = 0x30, 0x34, 0x40, 0x50

CTRL_IDLE, CTRL_CRYPTO, CTRL_ALARM = 4, 5, 8
CTRLFSM_MAGIC, AES_MAGIC = 0xC7F00001, 0xAE500001

N_FEATURES = 16

# FIPS-197 Appendix C.3 AES-256 known-answer vector
KAT_KEY = 0x000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f
KAT_PT  = 0x00112233445566778899aabbccddeeff
KAT_CT  = 0x8ea2b7ca516745bfeafc49904b496089


def parse_features(v):
    """Unpack the 256-bit features bus into 16 x 16-bit ints (feature 0 = MSBs)."""
    return [(v >> (240 - 16 * i)) & 0xFFFF for i in range(N_FEATURES)]


@cocotb.test()
async def test_soc_top_end_to_end(dut):
    cocotb.start_soon(clock_gen(dut.clk))
    dut.tamper.value = 0
    await reset_dut(dut)

    # -- background SCA-feature monitor (top outputs only) --
    fmon = {"pulses": 0, "last": [0] * N_FEATURES,
            "active": False, "pulses_active": 0, "max_mean": 0}

    async def feature_monitor():
        while True:
            await RisingEdge(dut.clk)
            if int(dut.feature_valid.value) == 1:
                feats = parse_features(int(dut.features.value))
                fmon["pulses"] += 1
                fmon["last"] = feats
                if fmon["active"]:
                    fmon["pulses_active"] += 1
                    fmon["max_mean"] = max(fmon["max_mean"], feats[0])

    cocotb.start_soon(feature_monitor())

    # ===============================================================
    # 1) INTEGRATION — wait for the FSM to reach IDLE after self-test
    # ===============================================================
    status = 0
    state = -1
    for _ in range(4000):
        status = await axi_read(dut, BASE_CTRLFSM | REG_FSM_STATUS)
        state = status & 0xF
        if state == CTRL_IDLE:
            break
    self_test_pass = (status >> 6) & 1
    fsm_id = await axi_read(dut, BASE_CTRLFSM | REG_FSM_ID)
    keysum_before = await axi_read(dut, BASE_CTRLFSM | REG_FSM_KEYSUM)
    integration_ok = (state == CTRL_IDLE) and bool(self_test_pass) \
        and (fsm_id == CTRLFSM_MAGIC) and (keysum_before != 0)
    dut._log.info("integration: state=%d self_test_pass=%d keysum=0x%08x id=0x%08x",
                  state, self_test_pass, keysum_before, fsm_id)

    # idle baseline feature vector (power_mean while no crypto running)
    p0 = fmon["pulses"]
    while fmon["pulses"] == p0:
        await RisingEdge(dut.clk)
    baseline_mean = fmon["last"][0]

    # ===============================================================
    # 2/3) AES via AXI (+ SCA features during the crypto burst)
    # ===============================================================
    for j in range(8):
        await axi_write(dut, BASE_AES | (REG_AES_KEY0 + 4 * j),
                        (KAT_KEY >> (32 * j)) & 0xFFFFFFFF)
    for j in range(4):
        await axi_write(dut, BASE_AES | (REG_AES_PT0 + 4 * j),
                        (KAT_PT >> (32 * j)) & 0xFFFFFFFF)
    aes_id = await axi_read(dut, BASE_AES | REG_AES_ID)

    fmon["active"] = True
    aes_ok = True
    ct = 0
    for _ in range(16):                      # burst > one feature window
        await axi_write(dut, BASE_AES | REG_AES_CTRL, 0x1)   # start pulse
        await ClockCycles(dut.clk, 2)        # let done<=0 propagate (avoid stale)
        for _ in range(200):
            if (await axi_read(dut, BASE_AES | REG_AES_STATUS)) & 1:
                break
        ct = 0
        for j in range(4):
            w = await axi_read(dut, BASE_AES | (REG_AES_CT0 + 4 * j))
            ct |= (w & 0xFFFFFFFF) << (32 * j)
        if ct != KAT_CT:
            aes_ok = False
    fmon["active"] = False

    aes_via_axi_ok = aes_ok and (ct == KAT_CT) and (aes_id == AES_MAGIC)
    features_during_crypto = (fmon["pulses_active"] > 0) and \
        (abs(fmon["max_mean"] - baseline_mean) > 10)
    dut._log.info("aes: ct=0x%032x exp=0x%032x ok=%s | feat_pulses_active=%d "
                  "baseline_mean=%d crypto_mean=%d",
                  ct, KAT_CT, aes_via_axi_ok, fmon["pulses_active"],
                  baseline_mean, fmon["max_mean"])

    # ===============================================================
    # 4) TAMPER -> ALARM -> key zeroize
    # ===============================================================
    for _ in range(200):                     # settle back to IDLE
        if (await axi_read(dut, BASE_CTRLFSM | REG_FSM_STATUS)) & 0xF == CTRL_IDLE:
            break
    await axi_write(dut, BASE_CTRLFSM | REG_FSM_CTRL, 0x8)    # tamper = bit3
    await ClockCycles(dut.clk, 6)

    status = await axi_read(dut, BASE_CTRLFSM | REG_FSM_STATUS)
    state_a       = status & 0xF
    key_valid     = (status >> 4) & 1
    key_zeroized  = (status >> 5) & 1
    alarm         = (status >> 8) & 1
    keysum_after  = await axi_read(dut, BASE_CTRLFSM | REG_FSM_KEYSUM)
    tamper_zeroize_ok = (state_a == CTRL_ALARM) and bool(key_zeroized) \
        and (key_valid == 0) and (keysum_after == 0) and (keysum_before != 0) \
        and bool(alarm)
    dut._log.info("tamper: state=%d alarm=%d key_valid=%d key_zeroized=%d "
                  "keysum_after=0x%08x", state_a, alarm, key_valid,
                  key_zeroized, keysum_after)

    # ===============================================================
    # results
    # ===============================================================
    metrics = {
        "integration_ok": bool(integration_ok),
        "aes_via_axi_ok": bool(aes_via_axi_ok),
        "features_during_crypto": bool(features_during_crypto),
        "tamper_zeroize_ok": bool(tamper_zeroize_ok),
        "idle_state_reached": int(state),
        "self_test_pass": int(self_test_pass),
        "keysum_before": int(keysum_before),
        "keysum_after": int(keysum_after),
        "baseline_power_mean": int(baseline_mean),
        "crypto_power_mean": int(fmon["max_mean"]),
        "feature_pulses_during_crypto": int(fmon["pulses_active"]),
    }
    passed = all([integration_ok, aes_via_axi_ok,
                  features_during_crypto, tamper_zeroize_ok])

    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "sim_top.json").write_text(json.dumps(
        {"target": "sim-top", "passed": passed, "metrics": metrics}, indent=2))

    assert integration_ok, f"SoC did not reach IDLE / derive key (state={state})"
    assert aes_via_axi_ok, f"AES via AXI mismatch: ct=0x{ct:032x} exp=0x{KAT_CT:032x}"
    assert features_during_crypto, \
        f"SCA monitor produced no distinct features during crypto " \
        f"(pulses={fmon['pulses_active']}, base={baseline_mean}, " \
        f"crypto={fmon['max_mean']})"
    assert tamper_zeroize_ok, "tamper did not drive ALARM + key zeroize"
    dut._log.info("SoC end-to-end integration test PASSED")

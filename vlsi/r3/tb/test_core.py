"""r3_core end to end in RTL-SIM (R3_SIM ring model; PUF window 2^PUF_LOG2).

Lifecycle: helper -> PUF -> KDF (key_is_zero 0) -> UNCAL (ciphertext closed,
features captured and checked bit-exactly) -> CALIB frame (ack MAC checked) -> TRUSTED
(ciphertext released; known-PT ciphertext checked against r3_ref) -> SCHR (dumped for the host verifier) -> synthetic droop (the sim
rates drop: a MODEL of the waster) -> ALARM: output suppressed, key_is_zero 1, in-use round key 0,
CM datapath -> replayed / bad-MAC / out-of-order control frames -> CLEAR -> re-derive ->
DEGRADED (known-PT ciphertext again: same data key) -> verdict TRUSTED -> TRUSTED, output open again.

Tier: RTL-SIM. The rings are a model here; silicon is verify_r3's MEASURED-HW stage.
"""
import json
import os
import struct
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb.utils import get_sim_time

sys.path.insert(0, os.environ.get("R3_REPO", "/repo"))
from core.zerotrust import schr_v2                              # noqa: E402
from vlsi.r3.host import r3_ref, sim_profile                    # noqa: E402

DEVICE_ID = sim_profile.DEVICE_ID
RATES = sim_profile.RATES                                        # counts / clk (R3_SIM model)
PUF_LOG2 = int(os.environ.get("R3_PUF_LOG2", str(sim_profile.PUF_LOG2)))
RTL_HASH = bytes.fromhex(os.environ["R3_RTL_HASH"])
# nonces ISSUED BY THE REAL VERIFIER in the host process that launched this sim (verify_r3);
# a standalone run uses fixed ones (its frames then cannot pass a verifier's nonce step)
NONCES = [bytes.fromhex(n) for n in os.environ.get("R3_NONCES", "").split(",") if n] or     [bytes(range(16)), bytes(range(16, 32)), bytes(range(32, 48))]
OUT = {}

S = {"BOOT": 0, "PUF": 1, "KDF": 2, "UNCAL": 3, "TRUSTED": 4, "DEGRADED": 5, "ALARM": 6,
     "QUAR": 7, "REVOKED": 8}


class Bus:
    def __init__(self, dut):
        self.d = dut

    async def wr(self, addr, data, expect_err=0):
        await FallingEdge(self.d.clk)
        self.d.bus_addr.value = addr
        self.d.bus_wdata.value = data & 0xFFFFFFFF
        self.d.bus_we.value = 1
        self.d.bus_req.value = 1
        await Timer(1, units="ns")
        err = int(self.d.bus_err.value)
        await FallingEdge(self.d.clk)
        self.d.bus_req.value = 0
        self.d.bus_we.value = 0
        assert err == expect_err, f"bus_err={err} on write 0x{addr:04x}"

    async def rd(self, addr, expect_err=0):
        await FallingEdge(self.d.clk)
        self.d.bus_addr.value = addr
        await Timer(1, units="ns")
        assert int(self.d.bus_err.value) == expect_err, f"bus_err on read 0x{addr:04x}"
        return int(self.d.bus_rdata.value)

    async def rd_bytes(self, addr, nbytes):
        words = [await self.rd(addr + 4 * i) for i in range((nbytes + 3) // 4)]
        return b"".join(struct.pack(">I", w) for w in words)[:nbytes]

    async def state(self):
        return (await self.rd(0x0008)) & 0xF

    async def status(self):
        return await self.rd(0x0008)

    async def wait_state(self, want, limit=400_000):
        for _ in range(limit // 64):
            if await self.state() == want:
                return
            await ClockCycles(self.d.clk, 64)
        raise AssertionError(f"state {await self.state()} never became {want}")

    async def wait_bit(self, bit, limit=200_000):
        for _ in range(limit // 32):
            if (await self.status()) >> bit & 1:
                return
            await ClockCycles(self.d.clk, 32)
        raise AssertionError(f"status bit {bit} never set")


def set_rates(dut, rates):
    v = 0
    for i, r in enumerate(rates):
        v |= (r & 0xFF) << (8 * i)
    dut.sim_rate.value = v


class Ctl:
    """The verifier side: builds CMAC'd control frames, checks the device's acks."""

    def __init__(self, bus, k_ctl):
        self.bus, self.k = bus, k_ctl
        self.seq = 0
        self.log = []

    async def send_raw(self, frame53):
        padded = frame53 + b"\x00" * (56 - len(frame53))
        for w in range(14):
            await self.bus.wr(0x0100 + 4 * w, struct.unpack(">I", padded[4 * w:4 * w + 4])[0])
        await self.bus.wr(0x0048, 1)                                  # doorbell
        await ClockCycles(self.bus.d.clk, 4)
        await self.bus.wait_bit(18)                                   # ack_ready
        ack = await self.bus.rd_bytes(0x0140, 31)
        body, tag = ack[:15], ack[15:]
        ok = tag == r3_ref.aes_cmac(self.k, bytes([r3_ref.ACK_DOMAIN]) + body)
        typ, seq, status, st, ctr = struct.unpack(">BIBBQ", body)
        rec = {"type": typ, "seq": seq, "status": status, "state": st, "counter": ctr,
               "ack_mac_ok": ok, "ack": ack.hex()}
        self.log.append(rec)
        assert ok, f"ack MAC wrong {rec}"
        return rec

    async def send(self, typ, arg=b"\x00" * 32, seq=None):
        if seq is None:
            self.seq += 1
            seq = self.seq
        return await self.send_raw(r3_ref.ctl_frame(self.k, typ, seq, arg.ljust(32, b"\x00")))


async def capture_op(bus):
    await bus.wr(0x0050, 1)
    await bus.wait_bit(16)                                            # cap_full
    xs = [await bus.rd(0x0300 + 4 * i) for i in range(14)]
    vec = [struct.unpack(">i", struct.pack(">I", await bus.rd(0x0340 + 4 * i)))[0]
           for i in range(5)]
    return xs, vec


async def known_pt(bus, key):
    """Workload off, one host-PT op, its released ciphertext vs AES(key, PT) in software."""
    pt = bytes(range(0xA0, 0xB0))
    await bus.wr(0x0030, 0)
    await ClockCycles(bus.d.clk, 2000)                                # in-flight op resolves
    for i in range(4):
        await bus.wr(0x0070 + 4 * i, struct.unpack(">I", pt[4 * i:4 * i + 4])[0])
    rel = await bus.rd(0x0028)
    await bus.wr(0x0080, 1)                                           # go
    for _ in range(400):
        if await bus.rd(0x0028) > rel:
            break
        await ClockCycles(bus.d.clk, 32)
    else:
        raise AssertionError("known-PT op never released")
    ct, exp = await bus.rd_bytes(0x0060, 16), r3_ref.aes_block(key, pt)
    assert ct == exp, f"known-PT ct {ct.hex()} != {exp.hex()}"
    return ct.hex()


async def schr(bus, ctl, nonce):
    rec = await ctl.send(r3_ref.CTL_NONCE, nonce + b"\x00" * 16)
    assert rec["status"] == r3_ref.ACK_EXECUTED, rec
    await bus.wait_bit(19, limit=400_000)                             # frame_ready
    # simulated device time of the frame (the verifier's virtual clock, sim_verify.VirtualClock)
    OUT.setdefault("frame_t_ns", []).append(get_sim_time("ns"))
    frame = await bus.rd_bytes(0x0200, 220)
    # fdig must cover the features the frame carries (rec_r3 once hashed live last4, which
    # shifted between the digest and the body latch: feature_digest_mismatch at the verifier)
    cfg = schr_v2.load_config_v2()
    off = 4 + len(DEVICE_ID) + 8 + 16 + 32 + 10
    fraw = frame[off:off + cfg.features_bytes]
    assert frame[off + cfg.features_bytes:off + cfg.features_bytes + 32] == \
        schr_v2.feature_digest_v2(cfg, fraw), "fdig does not cover the frame's features"
    return frame


@cocotb.test()
async def lifecycle(dut):
    cocotb.start_soon(Clock(dut.clk, 40, units="ns").start())
    for s in ("bus_req", "bus_we", "bus_addr", "bus_wdata"):
        getattr(dut, s).value = 0
    set_rates(dut, RATES)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    bus = Bus(dut)
    assert await bus.rd(0x0000) == 0x5233_0001
    await bus.rd(0x0F00, expect_err=1)                                # unmapped: SLVERR both ways
    await bus.wr(0x0F00, 0, expect_err=1)
    await bus.wr(0x0054, 0, expect_err=1)                             # read-only seq: no write decode
    await bus.wr(0x0138, 0, expect_err=1)                             # one past the mailbox
    assert await bus.state() == S["BOOT"]

    # ---- expected keys from the software reference (the sim counts are rate * 2^PUF_LOG2)
    helper = sim_profile.helper()
    hb = r3_ref.helper_bytes(helper)
    response = sim_profile.response(PUF_LOG2)
    keys = r3_ref.derive(response, DEVICE_ID)
    OUT.update(response=response.hex(), helper=hb.hex())

    # ---- helper (write-once), PUF, KDF
    await bus.wr(0x0040, struct.unpack(">I", hb[:4])[0])
    await bus.wr(0x0044, struct.unpack(">I", hb[4:])[0])
    await bus.wr(0x0040, 0xFFFFFFFF)                                  # locked: ignored
    assert await bus.rd(0x0040) == struct.unpack(">I", hb[:4])[0]
    await bus.wait_state(S["UNCAL"], limit=(1 << PUF_LOG2) * 4 + 200_000)
    assert await bus.rd(0x0014) == 0, "key_is_zero set after the KDF"
    st = await bus.status()
    assert not (st >> 30 & 1), "output gate open while UNCAL"

    # ---- UNCAL: run ops, ciphertext stays closed; capture and check features bit-exactly
    await bus.wr(0x0030, 1)                                           # workload on
    xs, vec = await capture_op(bus)
    OUT["uncal_capture"] = {"x": xs, "vec": vec}
    assert vec == schr_v2.round_features(xs), (xs, vec)
    b0s = []
    for _ in range(12):
        x2, v2 = await capture_op(bus)
        assert v2 == schr_v2.round_features(x2)
        b0s.append(v2[0])
    assert await bus.rd(0x0028) == 0 and await bus.rd(0x002C) > 0     # released 0, suppressed > 0
    assert [await bus.rd(0x0060 + 4 * i) for i in range(4)] == [0] * 4

    # ---- calibration (attack-blind: from these benign B0 only)
    b0s.sort()
    med = b0s[len(b0s) // 2]
    mad = max(1, sorted(abs(b - med) for b in b0s)[len(b0s) // 2])
    cal = r3_ref.Calib(median=med, mad=mad, k1=8, w=16, n=4, q=3)
    ctl = Ctl(bus, keys["r3_ctl"])
    rec = await ctl.send(r3_ref.CTL_CALIB, cal.arg())
    assert rec["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_state(S["TRUSTED"])
    for _ in range(200):                                              # CFG job runs after the ack
        if not (await bus.status()) >> 17 & 1:                        # rec_busy
            break
        await ClockCycles(dut.clk, 16)
    cfg = await bus.rd_bytes(0x0360, 32)
    assert cfg == r3_ref.config_digest(RTL_HASH, cal), "config_digest mismatch"
    OUT["calib"] = {"median": med, "mad": mad, "config_digest": cfg.hex()}

    # ---- TRUSTED: ciphertext released
    rel0 = await bus.rd(0x0028)
    await ClockCycles(dut.clk, 3000)
    assert await bus.rd(0x0028) > rel0, "no ciphertext released in TRUSTED"
    ct = await bus.rd_bytes(0x0060, 16)
    assert ct != b"\x00" * 16
    OUT["known_pt_trusted"] = await known_pt(bus, keys["r3_aes"])
    await bus.wr(0x0030, 1)                                           # workload back on

    # ---- SCHR #1 (counter floor first: reconciled with the verifier)
    rec = await ctl.send(r3_ref.CTL_COUNTER_FLOOR, struct.pack(">Q", 100))
    assert rec["status"] == r3_ref.ACK_EXECUTED and rec["counter"] == 100
    frames = [await schr(bus, ctl, NONCES[0])]

    # ---- replay of the last control frame: the cached ack, nothing re-executed
    last = r3_ref.ctl_frame(ctl.k, r3_ref.CTL_NONCE, ctl.seq, bytes(range(16)) + b"\x00" * 16)
    ack_before = ctl.log[-1]["ack"]
    rep = await ctl.send_raw(last)
    assert rep["ack"] == ack_before, "replay did not return the cached ack"
    assert await bus.rd(0x0018) == 101                                # counter unchanged
    # ---- bad MAC and out-of-order: acked, no effect
    bad = bytearray(r3_ref.ctl_frame(ctl.k, r3_ref.CTL_VERDICT, ctl.seq + 1, b"\x03" + b"\x00" * 31))
    bad[-1] ^= 1
    r = await ctl.send_raw(bytes(bad))
    assert r["status"] == r3_ref.ACK_BAD_MAC and await bus.state() == S["TRUSTED"]
    r = await ctl.send(r3_ref.CTL_VERDICT, b"\x03", seq=ctl.seq + 5)
    assert r["status"] == r3_ref.ACK_OUT_OF_ORDER and await bus.state() == S["TRUSTED"]
    assert (await bus.rd(0x0020)) >> 16 == 1                          # failed_unlock_count

    # ---- synthetic droop (MODEL of the waster): all rings slow by ~12 %
    await bus.wr(0x0030, 0b11)                                        # workload + stimulus
    set_rates(dut, [r - r // 8 for r in RATES])
    await bus.wait_state(S["ALARM"], limit=400_000)
    st = await bus.status()
    stim_ts = await bus.rd(0x0034)
    alarm_ts = await bus.rd(0x0038)
    gate_ts = await bus.rd(0x003C)
    OUT["alarm"] = {"status": st, "stim_ts": stim_ts, "alarm_ts": alarm_ts, "gate_ts": gate_ts,
                    "key_is_zero": await bus.rd(0x0014), "rk_loaded": await bus.rd(0x0094),
                    "ct": (await bus.rd_bytes(0x0060, 16)).hex(),
                    "released": await bus.rd(0x0028), "suppressed": await bus.rd(0x002C)}
    assert not (st >> 30 & 1), "output gate open in ALARM"
    assert st >> 31 & 1, "datapath not in countermeasure mode"
    assert OUT["alarm"]["key_is_zero"] == 1 and OUT["alarm"]["rk_loaded"] == 0
    assert OUT["alarm"]["ct"] == "00" * 16
    rel = await bus.rd(0x0028)
    await ClockCycles(dut.clk, 5000)
    assert await bus.rd(0x0028) == rel, "ciphertext released during ALARM"
    frames.append(await schr(bus, ctl, NONCES[1]))                    # reports LOCKED + BOTH

    # ---- CLEAR (droop removed first: the PUF re-read must see the same rates)
    set_rates(dut, RATES)
    await bus.wr(0x0030, 0b01)
    rec = await ctl.send(r3_ref.CTL_CLEAR)
    assert rec["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_state(S["DEGRADED"], limit=(1 << PUF_LOG2) * 4 + 400_000)
    assert await bus.rd(0x0014) == 0, "key_is_zero set after re-derive"
    st = await bus.status()
    assert st >> 31 & 1 and st >> 30 & 1                              # CM on, output open
    OUT["known_pt_rederived"] = await known_pt(bus, keys["r3_aes"])   # same data key
    await bus.wr(0x0030, 1)
    rec = await ctl.send(r3_ref.CTL_VERDICT, b"\x00")                 # TRUSTED
    assert rec["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_state(S["TRUSTED"])
    frames.append(await schr(bus, ctl, NONCES[2]))
    # ---- a CLEAR outside ALARM is refused (acked, no effect)
    rec = await ctl.send(r3_ref.CTL_CLEAR)
    assert rec["status"] == r3_ref.ACK_REFUSED and await bus.state() == S["TRUSTED"]

    OUT["frames"] = [f.hex() for f in frames]
    OUT["acks"] = ctl.log
    OUT["nonces"] = [n.hex() for n in NONCES]
    OUT["device_id"] = DEVICE_ID
    OUT["result"] = "pass"
    json.dump(OUT, open(os.environ["R3_TB_RESULT"], "w"), indent=1)

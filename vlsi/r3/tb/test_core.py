"""r3_core end to end in RTL-SIM (R3_SIM ring model; PUF window 2^PUF_LOG2).

Lifecycle: helper -> PUF -> KDF (key_is_zero 0) -> UNCAL (ciphertext closed,
features captured and checked bit-exactly) -> VERDICT QUARANTINED -> VERDICT TRUSTED while
uncalibrated (REFUSED, output stays closed) -> CALIB without c_on -> TRUSTED -> VERDICT DEGRADED: CM on,
output closed, nothing released (A-R3-5) -> CALIB frame with c_on (ack MAC checked) -> VERDICT TRUSTED -> TRUSTED
(ciphertext released; known-PT ciphertext checked against r3_ref) -> SCHR (dumped for the host verifier) -> synthetic droop (the sim
rates drop: a MODEL of the waster) -> ALARM: output suppressed, key_is_zero 1, in-use round key 0,
CM datapath; the provenance ring holds the ALARM judgement (DIAG only) -> replayed / bad-MAC / out-of-order control frames -> CLEAR -> re-derive ->
DEGRADED (known-PT ciphertext again: same data key) -> verdict TRUSTED -> TRUSTED, output open again.

C-08 rebuild (all through the same lifecycle): the reference ring runs (REF_RATE) and the detector
is calibrated on B0 + 2^15 - 16 R0, so a detector fed plain B0 alarms at once; the XADC register
(sim model) reads and advances; the per-programming nonce reads 0 before it locks and is locked
and nonzero after the KDF (the reference ring's rate is jittered during the PUF read: a MODEL of
ring jitter); a CALIB with another programming's nonce, with the pre-rebuild arg (nonce 0), or
with a block select other than the register's is REFUSED and leaves the output closed; blk_sel is
writable before the first accepted CALIB, not while a control frame is in flight, and locked
after it. Tests nonce_health_stuck / _dead / _glitch: a reference ring with no jitter, a dead one, or
one that jitters but drops to 0 for a sample, never locks the nonce: no data op runs, every CALIB is REFUSED and the output stays closed.

Tier: RTL-SIM. The rings are a model here; silicon is verify_r3's MEASURED-HW stage.
"""
import dataclasses
import json
import os
import struct
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time

sys.path.insert(0, os.environ.get("R3_REPO", "/repo"))
from core.zerotrust import schr_v2, schr_v3                      # noqa: E402
from vlsi.r3.host import r3_ref, sim_profile                    # noqa: E402

DEVICE_ID = sim_profile.DEVICE_ID
RATES = sim_profile.RATES                                        # counts / clk (R3_SIM model)
PUF_LOG2 = int(os.environ.get("R3_PUF_LOG2", str(sim_profile.PUF_LOG2)))
RTL_HASH = bytes.fromhex(os.environ["R3_RTL_HASH"])
PER_OP = (0x0300, 0x0340, 0x0058, 0x0098, 0x009C, 0x1000, 0x00F0, 0x00F4, 0x0600, 0x00F8,
          0x0354)                                                        # diag_open only (0x0354: R0, C-08)
REF_RATE = 20                                                    # reference ring (C-08 (b)), counts / clk
R0 = {}                                                          # the (constant-rate) per-op R0 seen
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


def set_rates(dut, rates, ref=REF_RATE):
    v = (ref & 0xFF) << 128                                      # ring 16 = the reference ring
    for i, r in enumerate(rates):
        v |= (r & 0xFF) << (8 * i)
    dut.sim_rate.value = v


async def jitter_ref(dut, stop):
    """A MODEL of reference-ring jitter during the PUF read: the ring's rate wanders 18..22
    counts/clk (xorshift, fixed seed); the 16 PUF rings stay constant (the PUF response is exact)."""
    st = 0x2545F491
    while not stop["done"]:
        st ^= (st << 13) & 0xFFFFFFFF
        st ^= st >> 17
        st ^= (st << 5) & 0xFFFFFFFF
        set_rates(dut, RATES, ref=18 + st % 5)
        await ClockCycles(dut.clk, 97)
    set_rates(dut, RATES)


async def glitch_ref(dut, stop):
    """A reference ring that jitters but drops out: rate 0 for 600 clks, 20 for 600, repeating (a
    PUF sub-window is 2^8 clks, so at least one counted sample is 0 and the others change)."""
    while not stop["done"]:
        set_rates(dut, RATES, ref=0)
        await ClockCycles(dut.clk, 600)
        set_rates(dut, RATES, ref=20)
        await ClockCycles(dut.clk, 600)
    set_rates(dut, RATES)


# Production-size nonce (#29 review): R3_NONCE_PROD=1 with R3_PUF_LOG2=16, R3_PUF_SUB_LOG2=8 gives the
# production 256 samples per PUF run (r3_core default 18/10); only the nonce_prod_* tests run then.
NONCE_PROD = os.environ.get("R3_NONCE_PROD") == "1"


def stepped_ref(changes, zero_at=None, log=None):
    """A reference ring whose counted samples change EXACTLY `changes` times in a PUF run: sample index k
    (0-based) runs at rate 20 + (min(k, changes) & 1), optionally 0 for sample index `zero_at`. The rate for
    the next window is set while the rings are stopped (sensor pring falling into P_STOP, inside the SETTLE
    clocks before the sample is read), so every counted window sees one rate; `log` records what the DEVICE
    sampled (ref_sub on ref_smp). Assumes the first pring fall after puf_start ends the warm-up window
    (sensor_r3 P_S0 -> P_RUN -> P_STOP with pwarm); the callers' 256-sample / change-count asserts on the
    device's own log fail loudly if that changes."""
    def rate(k):
        if zero_at is not None and k == zero_at:
            return 0
        return 20 + (min(k, changes) & 1)

    async def run(dut, stop):
        n, warm, prev = 0, True, 0
        set_rates(dut, RATES, ref=rate(0))
        while not stop["done"]:
            await RisingEdge(dut.clk)
            pring = int(dut.u_sens.pring.value)
            if dut.puf_start.value == 1:
                n, warm = 0, True
                if log is not None:
                    log.clear()
                set_rates(dut, RATES, ref=rate(0))
            if dut.ref_smp.value == 1:
                if log is not None:
                    log.append(int(dut.ref_sub.value))
                n += 1
            if prev == 1 and pring == 0:                 # a window just ended: rings stopped
                set_rates(dut, RATES, ref=rate(0 if warm else n + 1))
                warm = False
            prev = pring
        set_rates(dut, RATES)
    return run


async def boot_to_uncal(dut, ref_jitter, ref=REF_RATE, pattern=None):
    """Reset, helper, PUF, KDF; returns (bus, keys) in UNCAL."""
    cocotb.start_soon(Clock(dut.clk, 40, units="ns").start())
    for s in ("bus_req", "bus_we", "bus_addr", "bus_wdata"):
        getattr(dut, s).value = 0
    set_rates(dut, RATES, ref)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    bus = Bus(dut)
    stop = {"done": False}
    if ref_jitter:
        cocotb.start_soon(jitter_ref(dut, stop))
    if pattern is not None:
        cocotb.start_soon(pattern(dut, stop))
    hb = r3_ref.helper_bytes(sim_profile.helper())
    await bus.wr(0x0040, struct.unpack(">I", hb[:4])[0])
    await bus.wr(0x0044, struct.unpack(">I", hb[4:])[0])
    await bus.wait_state(S["UNCAL"], limit=(1 << PUF_LOG2) * 4 + 200_000)
    stop["done"] = True
    await ClockCycles(dut.clk, 200)
    return bus, r3_ref.derive(sim_profile.response(PUF_LOG2), DEVICE_ID)


async def nonce_health(dut, name, ref, pattern=None, smp=None):
    bus, keys = await boot_to_uncal(dut, ref_jitter=False, ref=ref, pattern=pattern)
    ctl = Ctl(bus, keys["r3_ctl"])
    st0 = await bus.rd(0x00C4)
    hi, lo = await bus.rd(0x00C8), await bus.rd(0x00CC)
    # the nonce the device HOLDS unlocked (its fold of the known sim samples: the guard under test
    # is "locked", not the compare), the reset constant (the LFSR start) and 0
    sub = int(os.environ.get("R3_PUF_SUB_LOG2", "8"))
    held = r3_ref.pnonce_fold([(ref << sub) & 0x3FFF] * (1 << (PUF_LOG2 - sub))) if pattern is None else 1
    res = {"c4": st0, "pnonce_read": hi << 32 | lo, "held_value": f"{held:016x}"}
    if smp is not None:                                   # the stimulus the DEVICE sampled, for the judge
        res["stim"] = {"samples": len(smp), "changes": sum(a != b for a, b in zip(smp, smp[1:])),
                       "zeros": smp.count(0)}
    for tag, n in (("held", held), ("reset_constant", r3_ref.PNONCE_INIT), ("zero", 0)):
        cal = r3_ref.Calib(median=40000, mad=4, k1=8, w=16, n=4, q=3, se2_q=256, sr2_q=256, pnonce=n)
        rec = await ctl.send(r3_ref.CTL_CALIB, cal.arg())
        await ClockCycles(dut.clk, 400)
        st = await bus.status()
        res[tag] = {"ack": rec["status"], "calibrated": st >> 29 & 1, "out_open": st >> 30 & 1}
    await bus.wr(0x0030, 1)                                           # workload on: no op may start
    await ClockCycles(dut.clk, 3000)
    res["ops"] = await bus.rd(0x0024)
    exp = {"ack": r3_ref.ACK_REFUSED, "calibrated": 0, "out_open": 0}
    assert st0 >> 3 & 1 == 0, f"nonce locked without a healthy source ({name}) {res}"
    assert res["pnonce_read"] == 0, f"nonce readable before lock ({name}) {res}"
    assert all(res[t] == exp for t in ("held", "reset_constant", "zero")), f"CALIB loaded with no healthy nonce ({name}) {res}"
    assert res["ops"] == 0, f"data op before the nonce locked ({name}) {res}"
    path = os.environ["R3_TB_RESULT"]
    out = json.load(open(path)) if os.path.exists(path) else {}
    out.setdefault("nonce_health", {})[name] = res
    json.dump(out, open(path, "w"), indent=1)


def b0d(b0):
    """The detector input for an op of this run (R0 is constant: the sim rates are)."""
    return r3_ref.b0_diff(b0, R0["r0"])


class Ctl:
    """The verifier side: builds CMAC'd control frames, checks the device's acks."""

    def __init__(self, bus, k_ctl):
        self.bus, self.k = bus, k_ctl
        self.seq = 0
        self.log = []

    async def send_raw(self, frame53, during=None):
        padded = frame53 + b"\x00" * (56 - len(frame53))
        for w in range(14):
            await self.bus.wr(0x0100 + 4 * w, struct.unpack(">I", padded[4 * w:4 * w + 4])[0])
        await self.bus.wr(0x0048, 1)                                  # doorbell
        if during is not None:
            await during()                                            # bus access while the frame is in flight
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

    async def send(self, typ, arg=b"\x00" * 32, seq=None, during=None):
        if seq is None:
            self.seq += 1
            seq = self.seq
        return await self.send_raw(r3_ref.ctl_frame(self.k, typ, seq, arg.ljust(32, b"\x00")), during)


async def check_freeze(bus, cal):
    """The ring froze on ALARM entry; its newest record is the alarming op (diag_open)."""
    fst, cnt = await bus.rd(0x0098), await bus.rd(0x009C)
    assert fst >> 31 & 1 and not fst >> 30 & 1, f"not frozen by ALARM: {fst:08x}"
    await ClockCycles(bus.d.clk, 2000)
    assert await bus.rd(0x009C) == cnt and await bus.rd(0x0098) == fst, "ring moved after freeze"
    n = min(cnt, 64)
    ents = [r3_ref.freeze_record(await bus.rd_bytes(0x1000 + 64 * ((fst - n + i) & 63), 64))
            for i in range(n)]
    last = ents[-1]
    assert last["both"] and last["det_state"] == 2 and last["state"] == S["TRUSTED"], last
    assert abs(b0d(last["b0"]) - cal.median) > cal.k1 * cal.mad and last["dev"] == abs(b0d(last["b0"]) - cal.median)
    assert [e["seq"] for e in ents] == list(range(last["seq"] - n + 1, last["seq"] + 1))
    for e in ents:
        if e["mask"] == 0x3FFF and e["nx"] == 14:
            assert e["b0"] == sum(e["x"]), e
    OUT["freeze"] = {"status": fst, "count": cnt, "last": last, "n": n}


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
    # SCHR v3: whole-frame CMAC under the MAC key; the per-op block decrypts under the CTR key
    # (counter block nonce[0:11] || u32(counter) || i) and its fdig covers the decrypted
    # features (rec_r3 once hashed live last4: feature_digest_mismatch at the verifier)
    v3 = schr_v3.load_config_v3()
    assert frame[0] == 3 and frame[-16:] == r3_ref.aes_cmac(ctl.keys["schr_v3_mac"], frame[:-16])
    off = 4 + len(DEVICE_ID)
    counter = struct.unpack(">Q", frame[off:off + 8])[0]
    assert frame[off + 8:off + 24] == nonce
    ct = frame[off + 8 + 16 + 32 + 10:][:v3.enc_bytes]
    ks = schr_v3.aes_ecb(ctl.keys["schr_v3_enc"], schr_v3.counter_blocks(nonce, counter))
    fraw, fdig, det, sev = schr_v3.split_plaintext(v3, schr_v3.xor(ct, ks))
    assert fdig == schr_v2.feature_digest_v2(v3.v2, fraw), "fdig does not cover the frame's features"
    assert fraw not in frame, "plaintext features on the bus"
    return frame


@cocotb.test(skip=NONCE_PROD)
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
    # C-08 (d): before the KDF the nonce is not locked and reads 0 (its LFSR state stays private)
    pre = [await bus.rd(0x00C4), await bus.rd(0x00C8), await bus.rd(0x00CC)]
    assert pre == [0, 0, 0], f"nonce readable before lock {pre}"
    stop = {"done": False}
    cocotb.start_soon(jitter_ref(dut, stop))
    await bus.rd(0x0F00, expect_err=1)                                # unmapped: SLVERR both ways
    await bus.wr(0x0F00, 0, expect_err=1)
    await bus.wr(0x0054, 0, expect_err=1)                             # read-only seq: no write decode
    await bus.wr(0x0138, 0, expect_err=1)                             # one past the mailbox
    for a in PER_OP:                                                  # closed out of reset
        await bus.rd(a, expect_err=1)
    assert await bus.rd(0x00EC) == 0 and await bus.rd(0x00E0) == 0 and await bus.rd(0x00E4) == 0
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
    stop["done"] = True
    await ClockCycles(dut.clk, 200)
    assert await bus.rd(0x0014) == 0, "key_is_zero set after the KDF"
    st = await bus.status()
    assert not (st >> 30 & 1), "output gate open while UNCAL"

    # ---- C-08: XADC temperature register (sim model), nonce, block select
    t0 = await bus.rd(0x00C0)
    await ClockCycles(dut.clk, 200)
    t1 = await bus.rd(0x00C0)
    assert t0 & 0xFFF == 0x9C4 and t1 >> 16 != t0 >> 16, (hex(t0), hex(t1))
    pnonce = (await bus.rd(0x00C8)) << 32 | await bus.rd(0x00CC)
    assert pnonce != 0 and await bus.rd(0x00C4) == 0b1000, "nonce not locked / zero after the KDF"
    await bus.wr(0x00C4, 2)
    assert await bus.rd(0x00C4) == 0b1010                             # writable, unlocked
    await bus.wr(0x00C4, 0)
    OUT["rebuild"] = {"xadc": [t0, t1], "pnonce": f"{pnonce:016x}"}

    # ---- per-op data opens only on an AUTHENTICATED DIAG frame
    ctl = Ctl(bus, keys["r3_ctl"])
    ctl.keys = keys
    bad = bytearray(r3_ref.ctl_frame(ctl.k, r3_ref.CTL_DIAG, ctl.seq + 1, b"\x01" + b"\x00" * 31))
    bad[-1] ^= 1
    r = await ctl.send_raw(bytes(bad))
    assert r["status"] == r3_ref.ACK_BAD_MAC and await bus.rd(0x00EC) == 0
    for a in PER_OP:
        await bus.rd(a, expect_err=1)
    rec = await ctl.send(r3_ref.CTL_DIAG, b"\x01")
    assert rec["status"] == r3_ref.ACK_EXECUTED and await bus.rd(0x00EC) == 1

    # ---- UNCAL: run ops, ciphertext stays closed; capture and check features bit-exactly
    await bus.wr(0x0030, 1)                                           # workload on
    xs, vec = await capture_op(bus)
    OUT["uncal_capture"] = {"x": xs, "vec": vec}
    assert vec == schr_v2.round_features(xs), (xs, vec)
    # C-08 (b): R0 (DIAG-gated) is the reference ring over the same counted clocks as B0, exactly
    R0["r0"] = await bus.rd(0x0354)
    assert R0["r0"] > 0 and vec[0] * REF_RATE == R0["r0"] * sum(RATES), (vec[0], R0["r0"])
    b0s = []
    for _ in range(12):
        x2, v2 = await capture_op(bus)
        assert v2 == schr_v2.round_features(x2)
        assert await bus.rd(0x0354) == R0["r0"]
        b0s.append(b0d(v2[0]))                                        # the detector's input
    OUT["rebuild"]["r0"] = R0["r0"]
    assert await bus.rd(0x0028) == 0 and await bus.rd(0x002C) > 0     # released 0, suppressed > 0
    assert [await bus.rd(0x0060 + 4 * i) for i in range(4)] == [0] * 4

    # ---- fail closed (BUGS_FIXED R3 gap): uncalibrated, no verdict opens the output.
    # UNCAL -> VERDICT QUARANTINED -> VERDICT TRUSTED: REFUSED, stays QUARANTINED, gate shut.
    rec = await ctl.send(r3_ref.CTL_VERDICT, bytes([r3_ref.V_QUARANTINED]))
    assert rec["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_state(S["QUAR"])
    rec = await ctl.send(r3_ref.CTL_VERDICT, bytes([r3_ref.V_TRUSTED]))
    await ClockCycles(dut.clk, 3000)
    st = await bus.status()
    OUT["uncal_verdict_trusted"] = {"ack_status": rec["status"], "state": st & 0xF,
                                    "out_open": st >> 30 & 1, "calibrated": st >> 29 & 1,
                                    "released": await bus.rd(0x0028)}
    assert (st & 0xF) == S["QUAR"] and not st >> 30 & 1 and await bus.rd(0x0028) == 0,         f"uncalibrated TRUSTED verdict left QUARANTINED or opened the output {OUT['uncal_verdict_trusted']}"
    assert rec["status"] == r3_ref.ACK_REFUSED, OUT["uncal_verdict_trusted"]

    # ---- calibration (attack-blind: from these benign B0 only; the sim rings are constant, so
    # sigma_e^2 / sigma_real^2 are nominal 1.0 in Q8.8)
    b0s.sort()
    med = b0s[len(b0s) // 2]
    mad = max(1, sorted(abs(b - med) for b in b0s)[len(b0s) // 2])
    # A-R3-5: first a calibration WITHOUT the CM-on centre: TRUSTED opens, CM-on DEGRADED stays closed
    cal0 = r3_ref.Calib(median=med, mad=mad, k1=8, w=16, n=4, q=3, se2_q=256, sr2_q=256, pnonce=pnonce)
    # C-08 (d)/(c): a calibration for another programming (nonce differs), the pre-rebuild arg
    # (nonce 0) and a block select the register does not hold are all REFUSED; nothing loads
    refused = {}
    for name, bad_cal in (("other_programming", dataclasses.replace(cal0, pnonce=pnonce ^ (1 << 40))),
                          ("pre_rebuild_arg", dataclasses.replace(cal0, pnonce=0)),
                          ("blk_sel_mismatch", dataclasses.replace(cal0, blk_sel=1))):
        rec = await ctl.send(r3_ref.CTL_CALIB, bad_cal.arg())
        await ClockCycles(dut.clk, 400)
        st = await bus.status()
        refused[name] = {"ack": rec["status"], "calibrated": st >> 29 & 1, "out_open": st >> 30 & 1}
        assert refused[name] == {"ack": r3_ref.ACK_REFUSED, "calibrated": 0, "out_open": 0}, (name, refused)
    OUT["rebuild"]["refused"] = refused
    # the accepted CALIB, with a blk_sel write issued while the frame is in flight (not yet
    # locked: only the in-flight guard can stop it)
    async def poke():
        await bus.wait_bit(17)                                        # rec_busy: the frame is in flight
        await bus.wr(0x00C4, 1)
    rec = await ctl.send(r3_ref.CTL_CALIB, cal0.arg(), during=poke)
    assert rec["status"] == r3_ref.ACK_EXECUTED, f"blk_sel written while a control frame was in flight {rec}"
    assert await bus.rd(0x00C4) == 0b1100, "blk_sel written while a control frame was in flight"
    for _ in range(200):                                              # CFG job after the ack: wait it out,
        if not (await bus.status()) >> 17 & 1:                        # so only the lock guard is under test
            break
        await ClockCycles(dut.clk, 16)
    await bus.wr(0x00C4, 3)                                           # locked now: ignored
    assert await bus.rd(0x00C4) == 0b1100, "blk_sel writable after an accepted CALIB"
    await bus.wait_bit(29)                                            # calibrated (QUARANTINED holds)
    assert await bus.state() == S["QUAR"]
    rec = await ctl.send(r3_ref.CTL_VERDICT, bytes([r3_ref.V_TRUSTED]))
    assert rec["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_state(S["TRUSTED"])
    await bus.wr(0x0030, 1)
    # C-08 (b): calibrated on B0 + 2^15 - 16 R0 from these same (constant-rate) ops, benign ops stay
    # TRUSTED and release: a detector fed any other input (e.g. plain B0) leaves TRUSTED at once
    rel0 = await bus.rd(0x0028)
    await ClockCycles(dut.clk, 3000)
    dstate, drel = await bus.state(), await bus.rd(0x0028) - rel0
    assert dstate == S["TRUSTED"] and drel > 0, f"detector input is not B0 + 2^15 - 16 R0 (state {dstate}, released {drel})"
    rec = await ctl.send(r3_ref.CTL_VERDICT, bytes([r3_ref.V_DEGRADED]))
    assert rec["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_state(S["DEGRADED"])
    rel0, ops0 = await bus.rd(0x0028), await bus.rd(0x0024)
    await ClockCycles(dut.clk, 6000)
    st = await bus.status()
    OUT["no_con_degraded"] = {"state": st & 0xF, "cm": st >> 31 & 1, "out_open": st >> 30 & 1,
                              "calibrated": st >> 29 & 1, "released": await bus.rd(0x0028) - rel0,
                              "ops": await bus.rd(0x0024) - ops0}
    assert OUT["no_con_degraded"] == {**OUT["no_con_degraded"], "state": S["DEGRADED"], "cm": 1, "out_open": 0,
                                      "calibrated": 1, "released": 0} and OUT["no_con_degraded"]["ops"] > 0,         f"CM-on output open (or vacuous) without c_on {OUT['no_con_degraded']}"
    # then the full calibration: the sim rings are constant, so the CM-on centre is the median
    cal = r3_ref.Calib(median=med, mad=mad, k1=8, w=16, n=4, q=3, se2_q=256, sr2_q=256, con_q=med * 256,
                       pnonce=pnonce)
    rec = await ctl.send(r3_ref.CTL_CALIB, cal.arg())
    assert rec["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_bit(30)                                            # out_open: DEGRADED with c_on
    assert await bus.state() == S["DEGRADED"]
    rec = await ctl.send(r3_ref.CTL_VERDICT, bytes([r3_ref.V_TRUSTED]))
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

    # ---- SCHR v3 IV discipline: no record (no keystream) before the counter is floored
    rec = await ctl.send(r3_ref.CTL_NONCE, NONCES[0] + b"\x00" * 16)
    assert rec["status"] == r3_ref.ACK_REFUSED and await bus.rd(0x0018) == 0
    assert not (await bus.status()) >> 19 & 1, "a record was built before COUNTER_FLOOR"
    # ---- SCHR #1 (counter floor first: reconciled with the verifier)
    rec = await ctl.send(r3_ref.CTL_COUNTER_FLOOR, struct.pack(">Q", 100))
    assert rec["status"] == r3_ref.ACK_EXECUTED and rec["counter"] == 100
    frames = [await schr(bus, ctl, NONCES[0])]
    # the same nonce again (a fresh, authentic frame): REFUSED before any keystream, no record
    rec = await ctl.send(r3_ref.CTL_NONCE, NONCES[0] + b"\x00" * 16)
    assert rec["status"] == r3_ref.ACK_REFUSED and await bus.rd(0x0018) == 101
    assert await bus.rd_bytes(0x0200, 220) == frames[0], "the record changed on a refused nonce"
    # a FLOOR that would repeat the IV's low counter word is REFUSED: a high-word jump once
    # floored (low word wraps back), or a low word left at FFFFFFFF
    for fl in ((1 << 32) + 200, 0xFFFF_FFFF):
        rec = await ctl.send(r3_ref.CTL_COUNTER_FLOOR, struct.pack(">Q", fl))
        assert rec["status"] == r3_ref.ACK_REFUSED and rec["counter"] == 101, hex(fl)

    # ---- replay of the last control seq (keyed on seq, not type): the cached ack, nothing re-executed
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
    assert (await bus.rd(0x0020)) >> 16 == 2                          # failed_unlock_count (+ bad DIAG)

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
    # ALARM entry closed the per-op data gate (opened before the ALARM); reopening needs a new
    # authenticated DIAG frame
    assert await bus.rd(0x00EC) == 0
    for a in PER_OP:
        await bus.rd(a, expect_err=1)
    rec = await ctl.send(r3_ref.CTL_DIAG, b"\x01")
    assert rec["status"] == r3_ref.ACK_EXECUTED and await bus.rd(0x00EC) == 1
    await check_freeze(bus, cal)
    # A-R3-4 (b): the ALARM judgement is in the provenance ring (CM off, both rungs, its op index)
    n_ev = await bus.rd(0x00F8)
    base = 0x0600 + 32 * ((n_ev - 1) % 16)
    w = [await bus.rd(base + 4 * i) for i in range(5)]
    s32 = lambda v: v - (1 << 32) if v >> 31 else v
    ev = {"count": n_ev, "op": w[0], "op_det": w[1] >> 31 & 1, "r1": w[1] >> 30 & 1, "blk": w[1] >> 29 & 1,
          "mq": w[1] >> 28 & 1, "both": w[1] >> 27 & 1, "cm": w[1] >> 26 & 1, "t": w[1] >> 18 & 0x3F,
          "state": w[1] >> 14 & 0xF, "d": s32(w[2]), "s": s32(w[3]), "v": w[4]}
    OUT["provenance_alarm"] = ev
    assert n_ev >= 4 and ev["both"] and ev["r1"] and not ev["cm"] and ev["t"] == 0 and 0 < ev["op"] <= await bus.rd(0x0024)         and abs(ev["d"]) > (cal.k1 * cal.mad) << 8 and ev["d"] % 256 == 0 and ev["v"] == 3 * 256,         f"provenance of the ALARM judgement {ev}"
    assert await bus.rd(0x00E0) == 1, "sticky ALARM counter"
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
    # ---- A-R3-3: DEGRADED runs the CM datapath. B0 counts only real-round windows, so with
    # constant sim rates (no skew) every CM op's B0 equals the CM-off median and DEGRADED holds.
    alarms0 = await bus.rd(0x00E0)
    cm_b0, dummies = [], 0
    for _ in range(64):                                               # 4 detector windows (W = 16)
        if await bus.state() != S["DEGRADED"]:
            break
        try:
            x2, v2 = await capture_op(bus)
        except AssertionError:                                        # per-op read refused:
            break                                                     # ALARM entry closed DIAG
        cm_b0.append(b0d(v2[0]))
        dummies += (await bus.rd(0x0020)) & 0x3F
    OUT["cm_hold"] = {"ops": len(cm_b0), "b0": sorted(set(cm_b0)), "median": cal.median,
                      "dummies_seen": dummies, "state": await bus.state(),
                      "alarm_cnt_delta": await bus.rd(0x00E0) - alarms0}
    assert len(cm_b0) == 64 and OUT["cm_hold"]["state"] == S["DEGRADED"] \
        and OUT["cm_hold"]["alarm_cnt_delta"] == 0, f"CM ops re-alarmed DEGRADED {OUT['cm_hold']}"
    assert dummies > 0, f"no dummy rounds seen: the CM check would be vacuous {OUT['cm_hold']}"
    assert set(cm_b0) == {cal.median}, f"CM-on B0 != CM-off median {OUT['cm_hold']}"
    OUT["known_pt_rederived"] = await known_pt(bus, keys["r3_aes"])   # same data key
    await bus.wr(0x0030, 1)
    rec = await ctl.send(r3_ref.CTL_VERDICT, b"\x00")                 # TRUSTED
    assert rec["status"] == r3_ref.ACK_EXECUTED
    await bus.wait_state(S["TRUSTED"])
    frames.append(await schr(bus, ctl, NONCES[2]))
    # ---- a CLEAR outside ALARM is refused (acked, no effect)
    rec = await ctl.send(r3_ref.CTL_CLEAR)
    assert rec["status"] == r3_ref.ACK_REFUSED and await bus.state() == S["TRUSTED"]
    # ---- DIAG close: per-op data refused again; the event counter survives CLEAR
    rec = await ctl.send(r3_ref.CTL_DIAG, b"\x00")
    assert rec["status"] == r3_ref.ACK_EXECUTED and await bus.rd(0x00EC) == 0
    for a in PER_OP:
        await bus.rd(a, expect_err=1)
    assert await bus.rd(0x00E0) == 1 and await bus.rd(0x00E8) == 0

    OUT["frames"] = [f.hex() for f in frames]
    OUT["acks"] = ctl.log
    OUT["nonces"] = [n.hex() for n in NONCES]
    OUT["device_id"] = DEVICE_ID
    OUT["result"] = "pass"
    json.dump(OUT, open(os.environ["R3_TB_RESULT"], "w"), indent=1)


@cocotb.test(skip=NONCE_PROD)
async def nonce_health_stuck(dut):
    """A reference ring with no jitter (constant rate): the nonce never locks."""
    await nonce_health(dut, "stuck", REF_RATE)


@cocotb.test(skip=NONCE_PROD)
async def nonce_health_dead(dut):
    """A dead reference ring (rate 0): the nonce never locks."""
    await nonce_health(dut, "dead", 0)


@cocotb.test(skip=NONCE_PROD)
async def nonce_health_glitch(dut):
    """A reference ring that jitters but gives a zero sample: the nonce never locks."""
    await nonce_health(dut, "glitch", 20, pattern=glitch_ref)


@cocotb.test(skip=not NONCE_PROD)
async def nonce_prod_eight_changes_locks(dut):
    """256 samples, exactly 8 changes (= NSMP/32), none 0: the nonce locks, and it is the host fold of the
    samples the device took (host rule and RTL agree at the production size)."""
    smp = []
    bus, _ = await boot_to_uncal(dut, ref_jitter=False, pattern=stepped_ref(8, log=smp))
    st0 = await bus.rd(0x00C4)
    got = (await bus.rd(0x00C8)) << 32 | await bus.rd(0x00CC)
    want = r3_ref.pnonce_fold(smp)
    if want == 0:
        want = 1
    res = {"samples": len(smp), "changes": sum(a != b for a, b in zip(smp, smp[1:])), "c4": st0,
           "pnonce": f"{got:016x}", "host_fold": f"{want:016x}", "host_healthy": r3_ref.pnonce_healthy(smp, 256)}
    assert len(smp) == 256 and res["changes"] == 8 and res["host_healthy"], f"bench did not drive 256 samples / 8 changes {res}"
    assert st0 >> 3 & 1 == 1, f"healthy 256-sample run did not lock {res}"
    assert got == want, f"locked nonce is not the host fold of the samples {res}"
    path = os.environ["R3_TB_RESULT"]
    out = json.load(open(path)) if os.path.exists(path) else {}
    out.setdefault("nonce_prod", {})["eight_changes"] = res
    json.dump(out, open(path, "w"), indent=1)


@cocotb.test(skip=not NONCE_PROD)
async def nonce_prod_seven_changes_never_locks(dut):
    """256 samples, 7 changes (one below NSMP/32), none 0: fail-closed, as nonce_health."""
    smp = []
    await nonce_health(dut, "prod_seven_changes", 20, pattern=stepped_ref(7, log=smp), smp=smp)
    ch = sum(a != b for a, b in zip(smp, smp[1:]))
    assert len(smp) == 256 and ch == 7 and all(smp) and not r3_ref.pnonce_healthy(smp, 256), \
        f"bench did not drive 256 samples / 7 changes ({len(smp)}, {ch})"


@cocotb.test(skip=not NONCE_PROD)
async def nonce_prod_zero_sample_never_locks(dut):
    """256 samples, >= 8 changes, but sample index 100 (0-based) is 0 (dead for one window): fail-closed."""
    smp = []
    await nonce_health(dut, "prod_zero_sample", 20, pattern=stepped_ref(9, zero_at=100, log=smp), smp=smp)
    ch = sum(a != b for a, b in zip(smp, smp[1:]))
    assert len(smp) == 256 and ch >= 8 and smp.count(0) == 1, f"bench did not drive one zero sample ({len(smp)}, {ch}, {smp.count(0)})"

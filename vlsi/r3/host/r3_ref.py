"""Bit-exact software reference of the R3 device (the RTL in vlsi/r3/rtl must match it).

Tier of anything computed HERE: SW-SYNTHETIC. It is the yardstick the silicon is
compared against (``verify_r3`` datapath check) and the device double the verifier
unit tests use. It is never evidence that the chip does something.

Contents, each mirrored by one RTL block:

* features (``core.zerotrust.schr_v2.round_features``) -- feat_r3.sv
* PUF response encoding from RO counts + public helper data -- puf_r3.sv
* key derivation (HKDF-SHA256, R2 salt, R3 labels) -- hkdf_r3.sv
* config digest -- schr_r3.sv
* SCHR v2 frame + AES-256-CMAC -- rec_r3.sv (A-R3-1; superseded on chip)
* SCHR v3 frame: AES-256-CTR feature block + AES-256-CMAC over the whole frame -- rec_r3.sv
* control frames (verifier -> device) and acks (device -> verifier) -- ctl_r3.sv
"""
from __future__ import annotations

import hashlib
import itertools
import struct
from dataclasses import dataclass, field

from cryptography.hazmat.primitives import cmac
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from core.zerotrust import key_hierarchy as kh
from core.zerotrust import schr_v2, schr_v3

#: SEAM for R10. The "second secret" mixed into the PUF response before HKDF. Until
#: R10 holds it in BBRAM it is THIS public test constant, so the derived keys are bound
#: to the PUF only, NOT to the bitstream: bitstream binding is NOT-DONE.
SECOND_SECRET_TEST = hashlib.sha256(b"ZTIOT-R3-SECOND-SECRET-TEST-CONSTANT-SEAM-R10").digest()

DOMAIN_CFG = b"ZTIOT-CFG-v1"
CTL_DOMAIN = 0xC1                         # first byte of every control-frame MAC message
ACK_DOMAIN = 0xA1                         # first byte of every ack MAC message

# control-frame types
CTL_VERDICT, CTL_CLEAR, CTL_CALIB, CTL_COUNTER_FLOOR, CTL_NONCE, CTL_DIAG = 1, 2, 3, 4, 5, 6
# verdicts carried in a VERDICT frame (device side of the trust table)
V_TRUSTED, V_DEGRADED, V_QUARANTINED, V_REVOKED = 0, 1, 2, 3
# ack status
ACK_EXECUTED, ACK_REPLAYED, ACK_BAD_MAC, ACK_OUT_OF_ORDER, ACK_REFUSED = 0, 1, 2, 3, 4

PUF_GROUPS = 4                            # 4 groups of 4 ROs, 6 comparison bits each
N_RO = 16


def aes_cmac(key: bytes, msg: bytes) -> bytes:
    c = cmac.CMAC(algorithms.AES(key))
    c.update(msg)
    return c.finalize()


def aes_block(key: bytes, block: bytes) -> bytes:
    e = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return e.update(block) + e.finalize()


# --------------------------------------------------------------------------- #
# PUF: helper data and response
# --------------------------------------------------------------------------- #
def choose_helper(freqs: list[float]) -> list[list[int]]:
    """ENROLMENT ONLY. Partition the 16 ROs into 4 groups of 4, maximising the minimum
    in-group gap between adjacent sorted frequencies (ties broken by the lexicographic
    order of the partition). Uses only the SORTED multiset of frequencies inside each
    group, so it is invariant under any relabelling inside a group: the helper data says
    nothing about the in-group ordering (= the response). Greedy on the global rank
    order: group g = ranks {g, g+4, g+8, g+12}, which maximises the min in-group rank
    distance; returned as RO indices sorted ascending inside each group."""
    order = sorted(range(N_RO), key=lambda i: (freqs[i], i))
    groups = [sorted(order[g::PUF_GROUPS]) for g in range(PUF_GROUPS)]
    return groups


PAIRS = ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))


def group_bits(values: list[int]) -> int:
    """The ordering of one group of 4 as 6 comparison bits ``v[i] > v[j]`` (i < j), MSB =
    pair (0,1). Exactly 24 of the 64 patterns occur (a strict order; a tie counts as the
    lower index being smaller), so a group carries log2(24) = 4.58 bits."""
    v = 0
    for i, j in PAIRS:
        v = (v << 1) | (1 if values[i] > values[j] else 0)
    return v


def puf_response(counts: list[int], helper: list[list[int]]) -> bytes:
    """4 groups x 6 comparison bits = 24 bits = 3 bytes, group 0 in the MSBs. Max entropy
    4 * log2(24) = 18.3 bits (<= the ~44-bit ordering bound of 16 ROs): a BINDING FACTOR."""
    v = 0
    for g in helper:
        v = (v << 6) | group_bits([counts[i] for i in g])
    return v.to_bytes(3, "big")


def helper_bytes(helper: list[list[int]]) -> bytes:
    """Public helper data: 16 nibbles, group-major, ascending RO index in a group."""
    nib = [i for g in helper for i in g]
    return bytes((nib[k] << 4) | nib[k + 1] for k in range(0, 16, 2))


def helper_from_bytes(raw: bytes) -> list[list[int]]:
    nib = [x for b in raw for x in (b >> 4, b & 0xF)]
    groups = [nib[4 * g:4 * g + 4] for g in range(PUF_GROUPS)]
    if sorted(nib) != list(range(N_RO)) or any(g != sorted(g) for g in groups):
        raise ValueError("helper data is not a partition of the 16 ROs")
    return groups


def helper_leak_check(freqs: list[float]) -> bool:
    """The leakage argument as a test: for EVERY in-group relabelling of the frequencies
    (24^4 = 331,776 orderings), the helper is identical, and the responses cover all
    24^4 values. Done on the group level (24 each, independent) for speed."""
    base = choose_helper(freqs)
    for g, grp in enumerate(base):
        seen = set()
        for perm in itertools.permutations(grp):
            f2 = list(freqs)
            for src, dst in zip(grp, perm):
                f2[dst] = freqs[src]
            if choose_helper(f2) != base:
                return False
            seen.add(group_bits([f2[i] for i in grp]))
        if len(seen) != 24:
            return False
    return True


# --------------------------------------------------------------------------- #
# keys
# --------------------------------------------------------------------------- #
def ikm(response: bytes, second_secret: bytes = SECOND_SECRET_TEST) -> bytes:
    if len(response) != 3 or len(second_secret) != 32:
        raise ValueError("response is 3 bytes, second secret 32")
    return response + second_secret


def derive(response: bytes, device_id: str, second_secret: bytes = SECOND_SECRET_TEST) -> dict:
    cfg, cfg3 = schr_v2.load_config_v2(), schr_v3.load_config_v3()
    k = ikm(response, second_secret)
    out = {lab: schr_v2.r3_key(cfg, k, lab, device_id) for lab in ("schr_v2", "r3_ctl", "r3_aes")}
    out |= {lab: schr_v3.r3_key(cfg3, k, lab, device_id) for lab in ("schr_v3_enc", "schr_v3_mac")}
    return out


class IvReuseRefused(RuntimeError):
    """The device model refuses a record whose CTR counter block (nonce prefix, counter)
    it has already used -- BEFORE any keystream is made (rec_r3.sv: NONCE frame REFUSED)."""


def fingerprint(response: bytes, device_id: str, second_secret: bytes = SECOND_SECRET_TEST) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=kh.KDF_SALT,
                info=kh.LABEL_FINGERPRINT + b"/" + device_id.encode("ascii")
                ).derive(ikm(response, second_secret))


# --------------------------------------------------------------------------- #
# calibration -> config digest
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Calib:
    median: int            # B0 median (u32)
    mad: int               # B0 MAD, >= 1 (u32)
    k1: int                # rung-1 threshold in MAD units (u8)
    w: int                 # rung-2 window (ops, u8, <= 32)
    n: int                 # rung-2 count (u8, <= w)
    q: int                 # margin-quarantine: consecutive one-rung windows (u8)
    se2_q: int = 0         # A-R3-3b sigma_e^2, Q8.8 (u16; 0 floors to 1 LSB on chip)
    sr2_q: int = 0         # A-R3-3b sigma_real^2, Q8.8 (u16; 0 floors to 1 LSB on chip)
    con_q: int = 0         # A-R3-5 CM-on centre c_on = round(256 x mean benign CM-on B0), i32; 0 = absent
    # C-08 rebuild (arg bytes 20..28; 0 keeps the pre-rebuild arg byte-identical): the device's
    # per-programming nonce (read at 0x00C8/0x00CC; a CALIB without it is REFUSED) and the
    # block-size select (block = 11 << blk_sel; must equal the device's blk_sel register)
    pnonce: int = 0
    blk_sel: int = 0

    def arg(self) -> bytes:
        block_size(self.blk_sel)
        return struct.pack(">IIBBBBHHiQB", self.median, self.mad, self.k1, self.w, self.n, self.q,
                           self.se2_q, self.sr2_q, self.con_q, self.pnonce, self.blk_sel) + b"\x00" * 3

    @classmethod
    def from_json(cls, c: dict) -> "Calib":
        return cls(**{k: int(c[k]) for k in ("median", "mad", "k1", "w", "n", "q")},
                   se2_q=int(c.get("se2_q", 0)), sr2_q=int(c.get("sr2_q", 0)), con_q=int(c.get("con_q", 0)),
                   pnonce=int(c.get("pnonce", 0)), blk_sel=int(c.get("blk_sel", 0)))


def probe_calib(pnonce: int, blk_sel: int) -> Calib:
    """L-07 correction 12: the readout CALIB. Median 0, threshold (k1 x mad) above the whole b0_diff range, no c_on, so the
    freeze ring's deviation word is b0_diff and the detector cannot alarm. Shared by the harness and the RTL-SIM testbench."""
    return Calib(median=0, mad=1 << 23, k1=255, w=16, n=4, q=3, se2_q=256, sr2_q=256, pnonce=pnonce, blk_sel=blk_sel)


def config_digest(rtl_hash: bytes, cal: Calib) -> bytes:
    """``SHA-256("ZTIOT-CFG-v1" || RTL source hash (32) || calibration arg (32))``. Binds
    the RTL that was built and the calibration loaded -- NOT the bitstream bytes (a design
    cannot contain its own hash); the bitstream SHA keys the calibration host-side."""
    return hashlib.sha256(DOMAIN_CFG + rtl_hash + cal.arg()).digest()


# --------------------------------------------------------------------------- #
# control frames and acks
# --------------------------------------------------------------------------- #
def ctl_frame(k_ctl: bytes, typ: int, seq: int, arg: bytes) -> bytes:
    """``type u8 | seq u32 | arg 32 | tag 16`` (53 bytes); tag over 0xC1 || the 37 bytes."""
    if len(arg) != 32:
        raise ValueError("arg is 32 bytes")
    body = struct.pack(">BI", typ, seq) + arg
    return body + aes_cmac(k_ctl, bytes([CTL_DOMAIN]) + body)


def ack_body(typ: int, seq: int, status: int, dev_state: int, counter: int) -> bytes:
    return struct.pack(">BIBBQ", typ, seq, status, dev_state, counter)


def ack_frame(k_ctl: bytes, typ: int, seq: int, status: int, dev_state: int, counter: int) -> bytes:
    """``type u8 | seq u32 | status u8 | state u8 | counter u64 | tag 16`` (31 bytes)."""
    body = ack_body(typ, seq, status, dev_state, counter)
    return body + aes_cmac(k_ctl, bytes([ACK_DOMAIN]) + body)


# --------------------------------------------------------------------------- #
# the device model
# --------------------------------------------------------------------------- #
@dataclass
class RefDevice:
    device_id: str
    response: bytes
    rtl_hash: bytes = b"\x00" * 32
    counter: int = 0
    keys: dict = field(default_factory=dict)

    def __post_init__(self):
        self.keys = derive(self.response, self.device_id)
        self.cfg = schr_v2.load_config_v2()
        self.cfg3 = schr_v3.load_config_v3()
        self.used_ivs: set = set()
        self.encryptions = 0                   # keystream generations (the IV-reuse test counts)

    def schr_frame_v3(self, nonce: bytes, config_digest_: bytes, vectors, *, window_seq: int,
                      detection_state=0, severity=0, controller_state=1, tamper_status=0,
                      failed_unlock_count=0, counter: int | None = None,
                      feature_digest_override: bytes | None = None, swap_keys: bool = False,
                      **over) -> bytes:
        """The v3 frame the chip emits. ``swap_keys`` encrypts with the MAC key and MACs with
        the encryption key (a negative)."""
        if counter is None:
            counter = self.counter + 1
        iv = (bytes(nonce[:schr_v3.NONCE_IV_BYTES]), counter & 0xFFFFFFFF)
        if iv in self.used_ivs:
            raise IvReuseRefused(f"counter block {iv[0].hex()}/{iv[1]} already used")
        self.used_ivs.add(iv)
        self.counter = max(self.counter, counter)
        k_enc, k_mac = self.keys["schr_v3_enc"], self.keys["schr_v3_mac"]
        if swap_keys:
            k_enc, k_mac = k_mac, k_enc
        pt = schr_v3.plaintext(self.cfg3, vectors, detection_state=detection_state, severity=severity,
                               feature_digest_override=feature_digest_override)
        self.encryptions += 1
        ks = schr_v3.aes_ecb(k_enc, schr_v3.counter_blocks(nonce, counter))
        body = schr_v3.encode_body_v3(
            self.cfg3, device_id=self.device_id, counter=counter, nonce=nonce,
            config_digest=config_digest_, window_seq=window_seq, ciphertext=schr_v3.xor(pt, ks),
            controller_state=controller_state, tamper_status=tamper_status,
            failed_unlock_count=failed_unlock_count, **over)
        return body + aes_cmac(k_mac, body)

    def schr_frame(self, nonce: bytes, config_digest_: bytes, vectors, *, window_seq: int,
                   detection_state=0, severity=0, controller_state=1, tamper_status=0,
                   failed_unlock_count=0, counter: int | None = None, **over) -> bytes:
        if counter is None:
            self.counter += 1
            counter = self.counter
        body = schr_v2.encode_body_v2(
            self.cfg, device_id=self.device_id, counter=counter, nonce=nonce,
            config_digest=config_digest_, window_seq=window_seq, vectors=vectors,
            detection_state=detection_state, severity=severity,
            controller_state=controller_state, tamper_status=tamper_status,
            failed_unlock_count=failed_unlock_count, **over)
        return body + aes_cmac(self.keys["schr_v2"], body)


def freeze_record(raw: bytes) -> dict:
    """Decode one 64-byte freeze-ring record (r3_core.sv, 'freeze buffer'; read needs diag_open)."""
    w = struct.unpack(">16I", raw)
    s32 = lambda v: v - (1 << 32) if v >> 31 else v
    return {"seq": w[0], "cyc": (w[2] >> 16) << 32 | w[1], "mask": w[2] & 0x3FFF,
            "x": [(w[3 + i // 2] >> (16 if i % 2 == 0 else 0)) & 0xFFFF for i in range(14)],
            "b0": s32(w[10]), "dev": w[11], "hist": w[12], "wpos": w[13] >> 24,
            "mwin": w[13] >> 16 & 0xFF, "state": w[13] >> 12 & 0xF, "det_state": w[13] >> 10 & 3,
            "severity": w[13] >> 8 & 3, "margin_q": w[13] >> 7 & 1, "both": w[13] >> 6 & 1,
            "nx": w[13] & 0x3F, "b1": s32(w[14]), "ops_done": w[15]}


def event_record(raw: bytes) -> dict:
    """Decode one provenance ring entry (r3_core.sv A-R3-4 b; first 5 words; read needs diag_open).
    d / S in Q.8 counts, v in Q8.8."""
    w = struct.unpack(">5I", raw[:20])
    s32 = lambda v: v - (1 << 32) if v >> 31 else v
    return {"op": w[0], "op_det": w[1] >> 31 & 1, "r1": w[1] >> 30 & 1, "blk": w[1] >> 29 & 1,
            "mq": w[1] >> 28 & 1, "both": w[1] >> 27 & 1, "cm": w[1] >> 26 & 1, "t": w[1] >> 18 & 0x3F,
            "state": w[1] >> 14 & 0xF, "d_q8": s32(w[2]), "s_q8": s32(w[3]), "v_q8": w[4],
            "source": "block" if w[1] >> 29 & 1 else ("per_op_gate" if w[1] >> 31 & 1 else "op")}


# --------------------------------------------------------------------------- #
# detector (detector_r3.sv), per op, calibrated; both modes (A-R3-3b)
# --------------------------------------------------------------------------- #
N_BLK = 11


#: C-08 (b): the detector input is B0 + REF_OFS - REF_SCALE * R0 (r3_core b0_diff)
REF_OFS, REF_SCALE = 1 << 15, 16


def b0_diff(b0: int, r0: int) -> int:
    """The differential detector input for an op with feature B0 and reference count R0."""
    return b0 + REF_OFS - REF_SCALE * r0


#: C-08 (d): r3_core's nonce LFSR starting state and its fold of one reference-ring sample
PNONCE_INIT = 0x9E37_79B9_7F4A_7C15
M64 = (1 << 64) - 1


def pnonce_fold(samples, state: int = PNONCE_INIT) -> int:
    """The nonce state after folding these reference-ring sub-window counts (r3_core, per ref_smp):
    shift left with taps 63/62/60/59 into bit 0, then XOR the 14-bit sample into the low bits."""
    for x in samples:
        fb = (state >> 63 ^ state >> 62 ^ state >> 60 ^ state >> 59) & 1
        state = (((state << 1) | fb) & M64) ^ (x & 0x3FFF)
    return state


def pnonce_healthy(samples, n_full: int) -> bool:
    """r3_core pn_hok over ONE PUF run: n_full samples, none 0, and at least max(1, n_full // 32)
    sample-to-sample changes (8 at the 256-sample production run)."""
    s = [x & 0x3FFF for x in samples]
    chg = sum(a != b for a, b in zip(s, s[1:]))
    return len(s) >= n_full and all(s) and chg >= max(1, n_full // 32)


def block_size(blk_sel: int) -> int:
    """C-08 (c): the CM block is N_BLK << blk_sel ops (11 / 22 / 44 / 88)."""
    if not 0 <= blk_sel <= 3:
        raise ValueError(f"blk_sel {blk_sel} not in 0..3")
    return N_BLK << blk_sel


#: E[m | T] in Q8.8, T = 0..63: the ROM in detector_r3.sv = round(256 * cm_model.em_table()) (exact
#: schedule enumeration; T > 42 cannot occur and maps to m = 28). tests/unit/test_r3_detector_ref.py
#: checks all three agree.
EM_Q = [512, 805, 884, 1422, 1707, 1819, 2271, 2575, 2703, 3080, 3372, 3506, 3826, 4096, 4228, 4503,
        4746, 4869, 5105, 5320, 5430, 5632, 5818, 5912, 6081, 6239, 6315, 6453, 6583, 6639, 6746, 6848,
        6886, 6962, 7034, 7055, 7101, 7141, 7149] + [7168] * 25


DQ_SAT = 0xFFFFF        # |d| saturation of the CM Q.8 deviation (4096 counts)


class DetectorRef:
    """detector_r3.sv after a CALIB has completed, one call per judged op (timing not modelled).
    ``ev_*`` keys mirror the RTL provenance outputs (A-R3-4 b)."""

    def __init__(self, cal: Calib, em: list[int] | None = None):
        self.median, self.mad = cal.median, max(cal.mad, 1)
        self.w, self.n, self.q = min(cal.w, 32), cal.n, cal.q
        self.thr = (cal.k1 * self.mad) & 0xFFFFFFFF
        self.se2, self.sr2 = cal.se2_q or 1, cal.sr2_q or 1
        self.var_off = self.sr2 + 2 * self.se2
        self.thr2 = min(self.thr, 0xFFFF) ** 2
        self.em = em or EM_Q
        self.con = cal.con_q
        self.n_blk = block_size(cal.blk_sel)
        self.win_cm = False        # the mode of the judgements in the window history (A-R3-4 e)
        self.clear()

    def clear(self):
        self.hist, self.wpos, self.mwin, self.margin_q = 0, 0, 0, False
        self.s, self.v, self.cnt = 0, 0, 0

    def _switch(self, cm: bool) -> None:
        if cm != self.win_cm:                  # a window never mixes modes
            self.hist, self.wpos, self.mwin = 0, 0, 0

    def _push(self, r1: bool) -> tuple[bool, bool, int]:
        self.win_cm = self.cur_cm
        mq0 = self.margin_q
        wm = 0xFFFFFFFF if self.w >= 32 else (1 << self.w) - 1
        nh = ((self.hist << 1) | r1) & 0xFFFFFFFF
        pc = bin(nh & wm).count("1")
        r2 = pc >= self.n and self.n != 0
        self.hist = nh
        if self.wpos + 1 >= self.w:
            self.wpos = 0
            if pc and not r2:
                self.mwin += 1
                if self.mwin >= self.q and self.q:
                    self.margin_q = True
            else:
                self.mwin = 0
        else:
            self.wpos += 1
        self.ev_mq = self.margin_q and not mq0
        return r1 and r2, r2, pc

    def op(self, b0: int, cm: bool = False, t: int = 0) -> dict:
        d = b0 - self.median
        dev = min(abs(d), 0xFFFFFFFF)
        self.cur_cm, self.ev_mq = cm, False
        self._switch(cm)
        if not cm:
            self.s = self.v = self.cnt = 0
            r1 = dev > self.thr
            both, _, _ = self._push(r1)
            sev = 0 if not r1 else 1 if dev <= self.thr << 1 else 2 if dev <= self.thr << 2 else 3
            dq = max(-0x7FFF, min(0x7FFF, d)) << 8
            return {"both": both, "op_hit": False, "det_state": 2 if both else int(r1), "severity": sev,
                    "last_dev": dev, "margin_q": self.margin_q, "block": False,
                    "ev_push": True, "ev_cm": False, "ev_r1": r1, "ev_blk": False, "ev_mq": self.ev_mq,
                    "ev_t": 0, "ev_d": dq, "ev_s": 0, "ev_v": self.var_off}
        self.win_cm = True                     # the RTL marks the window CM at the switching CM op
        dqf = (b0 << 8) - self.con             # A-R3-5: Q.8 deviation from the CM-on centre
        a = min(abs(dqf), DQ_SAT)
        sd = -a if dqf < 0 else a
        v = self.sr2 + ((self.em[t] * self.se2) >> 8)
        con_ok = self.con != 0
        hit = (a * a * self.var_off > (self.thr2 * v) << 16 or abs(dqf) > DQ_SAT or self.thr > 0xFFFF)
        self.s += sd
        self.v += v
        self.cnt += 1
        ev = {"ev_cm": True, "ev_t": t, "ev_d": sd, "ev_mq": False}
        if self.cnt < self.n_blk or not con_ok:
            blk_end = self.cnt >= self.n_blk
            s_blk, v_blk = self.s, self.v
            if blk_end:
                self.s = self.v = self.cnt = 0
            h = hit and con_ok
            return {"both": False, "op_hit": hit or not con_ok, "det_state": int(h), "severity": int(h),
                    "last_dev": dev, "margin_q": self.margin_q, "block": False,
                    **ev, "ev_push": False, "ev_r1": False, "ev_blk": False,
                    "ev_s": s_blk if blk_end else 0, "ev_v": v_blk if blk_end else v}
        rb = self.s * self.s * self.var_off > (self.thr2 * self.v) << 16
        s_blk, v_blk = self.s, self.v
        self.s = self.v = self.cnt = 0
        both, _, _ = self._push(rb)
        return {"both": both, "op_hit": hit, "det_state": 2 if both else int(rb or hit),
                "severity": 3 if both else 2 if rb else int(hit), "last_dev": dev,
                "margin_q": self.margin_q, "block": True, "block_hit": rb,
                **ev, "ev_push": True, "ev_r1": rb, "ev_blk": True, "ev_mq": self.ev_mq,
                "ev_s": s_blk, "ev_v": v_blk}

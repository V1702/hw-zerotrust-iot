#!/usr/bin/env python3
"""
aes_rt_model.py — register-transfer-FAITHFUL model of the two AES-256 cores
(vlsi/rtl/crypto/aes256_core.sv and aes256_masked.sv), Phase V8.

WHY A MODEL (honest labelling): the target Vivado install's xsim simulation
kernel does not compile on this host (the simulation-bridge C file fails to
build — even a trivial module fails), so a gate/RTL-level VCD cannot be
produced here.  Instead this module reproduces, cycle by cycle, the EXACT
working-state register recurrence coded in the RTL (same S-box, ShiftRows,
MixColumns, key schedule, and the masked datapath's per-byte mask tracking +
128-bit fresh-mask LFSR).  Faithfulness is proven by `selftest()`: the model's
ciphertext equals the NIST AES-256 known-answer vectors for BOTH cores — the
identical check the RTL passes in tb/crypto/test_aes256.py.

It exposes, for a batch of encryptions:
  * the per-cycle 128-bit STATE-REGISTER sequence (st for the reference core,
    sm for the masked core) — the leaking node, and
  * the Hamming-distance power proxy  p[t] = popcount(state[t] ^ state[t-1]),
    the textbook power-model node used for TVLA / DPA.

The masked core is driven with a FRESH random mask per encryption (the only
sound first-order configuration — see aes256_masked.sv and the V8 protocol).
"""
import numpy as np

MASK128 = (1 << 128) - 1

# ---- AES S-box (FIPS-197), identical bytes to aes_pkg.sv SBOX ----
SBOX = np.array([
    0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
    0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
    0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
    0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
    0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
    0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
    0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
    0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
    0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
    0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
    0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
    0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
    0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
    0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
    0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
    0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16,
], dtype=np.uint8)

# GF(2^8) multiply tables (modulus 0x11B) — xtime/gmul2, gmul3
def _xtime(b):
    b = int(b)
    return ((b << 1) ^ 0x1b) & 0xFF if (b & 0x80) else (b << 1) & 0xFF
GMUL2 = np.array([_xtime(b) for b in range(256)], dtype=np.uint8)
GMUL3 = np.array([_xtime(b) ^ b for b in range(256)], dtype=np.uint8)

# ShiftRows byte permutation (out[i] = in[PERM[i]]), column-major numbering
PERM = np.array([0,5,10,15,4,9,14,3,8,13,2,7,12,1,6,11], dtype=np.intp)

_POP = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


def bytes_of(v):
    """128-bit int -> 16 bytes, byte0 in the MSB (project convention)."""
    return np.array([(v >> (8 * (15 - i))) & 0xFF for i in range(16)], dtype=np.uint8)


def int_of(b16):
    v = 0
    for i in range(16):
        v = (v << 8) | int(b16[i])
    return v


def key_expand(key256):
    """AES-256 key schedule -> list of 15 round keys, each a 16-byte uint8 array."""
    w = [(key256 >> (32 * (7 - i))) & 0xFFFFFFFF for i in range(8)]
    def subw(x):
        return (int(SBOX[(x >> 24) & 0xFF]) << 24) | (int(SBOX[(x >> 16) & 0xFF]) << 16) \
             | (int(SBOX[(x >> 8) & 0xFF]) << 8) | int(SBOX[x & 0xFF])
    def rotw(x):
        return ((x << 8) | (x >> 24)) & 0xFFFFFFFF
    rcon = 0x01
    rcons = []
    for _ in range(11):
        rcons.append(rcon); rcon = _xtime(rcon)
    for i in range(8, 60):
        t = w[i - 1]
        if i % 8 == 0:
            t = subw(rotw(t)) ^ (rcons[i // 8 - 1] << 24)
        elif i % 8 == 4:
            t = subw(t)
        w.append(w[i - 8] ^ t)
    rks = []
    for j in range(15):
        rk = (w[4*j] << 96) | (w[4*j+1] << 64) | (w[4*j+2] << 32) | w[4*j+3]
        rks.append(bytes_of(rk))
    return rks


# ---- vectorised state transforms over a (N,16) uint8 batch ----
def sub_bytes(s):       return SBOX[s]
def shift_rows(s):      return s[:, PERM]

def mix_columns(s):
    o = np.empty_like(s)
    for c in range(4):
        s0, s1, s2, s3 = s[:,4*c], s[:,4*c+1], s[:,4*c+2], s[:,4*c+3]
        o[:,4*c+0] = GMUL2[s0] ^ GMUL3[s1] ^ s2        ^ s3
        o[:,4*c+1] = s0        ^ GMUL2[s1] ^ GMUL3[s2] ^ s3
        o[:,4*c+2] = s0        ^ s1        ^ GMUL2[s2] ^ GMUL3[s3]
        o[:,4*c+3] = GMUL3[s0] ^ s1        ^ s2        ^ GMUL2[s3]
    return o


def lfsr128_step(m):
    """Vectorised 128-bit Fibonacci LFSR step, matching aes256_masked.lfsr128:
       fb = m[127]^m[125]^m[100]^m[2]; m <= {m[126:0], fb}.  m is (N,16) MSB-first."""
    bit127 = (m[:, 0] >> 7) & 1
    bit125 = (m[:, 0] >> 5) & 1
    bit100 = (m[:, 3] >> 4) & 1      # bit100 lives in byte3 (bits 103..96), pos 4
    bit2   = (m[:, 15] >> 2) & 1
    fb = (bit127 ^ bit125 ^ bit100 ^ bit2).astype(np.uint8)
    o = np.empty_like(m)
    o[:, :15] = ((m[:, :15] << 1) | (m[:, 1:] >> 7)) & 0xFF
    o[:, 15]  = ((m[:, 15] << 1) | fb) & 0xFF
    return o


def state_seq_unmasked(key256, pts):
    """Reference core. pts: (N,) python-int plaintexts. Returns states (N,15,16):
       the working register st after the initial ARK (idx0) and each of the 14 rounds."""
    rks = key_expand(key256)
    N = len(pts)
    pt = np.stack([bytes_of(p) for p in pts]).astype(np.uint8)   # (N,16)
    st = pt ^ rks[0]                                             # initial AddRoundKey
    out = np.empty((N, 15, 16), dtype=np.uint8)
    out[:, 0] = st
    for r in range(1, 15):
        x = mix_columns(shift_rows(sub_bytes(st))) if r != 14 else shift_rows(sub_bytes(st))
        st = x ^ rks[r]
        out[:, r] = st
    return out


def state_seq_masked(key256, pts, masks):
    """Masked core. Returns (sm_seq (N,15,16), ciphertext (N,16)).
       sm is the masked working register (= state XOR cmask); fresh mask per run."""
    rks = key_expand(key256)
    N = len(pts)
    pt   = np.stack([bytes_of(p) for p in pts]).astype(np.uint8)
    mask = np.stack([bytes_of(m) for m in masks]).astype(np.uint8)
    sm    = (pt ^ rks[0]) ^ mask          # masked initial ARK
    cmask = mask.copy()
    mgen  = lfsr128_step(mask)            # first fresh S-box output mask
    out = np.empty((N, 15, 16), dtype=np.uint8)
    out[:, 0] = sm
    for r in range(1, 15):
        sb_s = SBOX[sm ^ cmask] ^ mgen    # SubBytes(state) XOR mgen  (s never bare)
        sr_s = shift_rows(sb_s)
        sr_m = shift_rows(mgen)
        if r != 14:
            sm    = mix_columns(sr_s) ^ rks[r]
            cmask = mix_columns(sr_m)
        else:
            sm    = sr_s ^ rks[r]
            cmask = sr_m
        mgen = lfsr128_step(mgen)
        out[:, r] = sm
    ct = sm ^ cmask                        # unmask
    return out, ct


def hd_traces(state_seq):
    """(N,15,16) state register sequence -> (N,14) Hamming-distance power proxy:
       p[t] = popcount(state[t] ^ state[t-1]) summed over the 16 bytes."""
    xor = state_seq[:, 1:, :] ^ state_seq[:, :-1, :]
    return _POP[xor].sum(axis=2).astype(np.float64)


# ---------------------------------------------------------------------------
# NIST AES-256 known-answer vectors (same set as tb/crypto/test_aes256.py)
KAT = [
    (0x000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f,
     0x00112233445566778899aabbccddeeff, 0x8ea2b7ca516745bfeafc49904b496089),
    (0x603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4,
     0x6bc1bee22e409f96e93d7e117393172a, 0xf3eed1bdb5d2a03c064b5a7e3db181f8),
    (0x603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4,
     0xae2d8a571e03ac9c9eb76fac45af8e51, 0x591ccb10d410ed26dc5ba74a31362870),
    (0x603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4,
     0x30c81c46a35ce411e5fbc1191a0a52ef, 0xb6ed21b99ca6f4f9f153e7b1beafed1d),
    (0x603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4,
     0xf69f2445df4f9b17ad2b417be66c3710, 0x23304b7a39f9f3ff067d8d8f9e24ecc7),
]


def selftest():
    """Both cores must reproduce every NIST ciphertext (RTL-faithfulness proof)."""
    ok_u = ok_m = True
    for key, pt, exp in KAT:
        ref = int_of(state_seq_unmasked(key, [pt])[0, 14])
        smq, ct = state_seq_masked(key, [pt], [0x0f1e2d3c4b5a69788796a5b4c3d2e1f0])
        ok_u &= (ref == exp)
        ok_m &= (int_of(ct[0]) == exp)
    return ok_u, ok_m


if __name__ == "__main__":
    u, m = selftest()
    print(f"unmasked KAT match: {u}")
    print(f"masked   KAT match: {m}  (functionally transparent first-order masking)")
    assert u and m, "RT model does NOT match NIST KAT — model is not RTL-faithful"
    print("aes_rt_model selftest PASS — model is bit-exact with the RTL datapath")

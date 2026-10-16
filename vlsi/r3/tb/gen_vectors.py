"""Reference vectors for the R3 cocotb benches, made on the HOST with `cryptography` and
the R3 software reference (the sim image has no `cryptography`). Run from the repo root:

    python -m vlsi.r3.tb.gen_vectors

Writes vlsi/r3/tb/vectors.json. Deterministic (fixed seeds)."""
from __future__ import annotations

import hashlib
import json
import random
import struct
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

OUT = Path(__file__).resolve().parent / "vectors.json"


def aes(key: bytes, pt: bytes) -> bytes:
    e = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return e.update(pt) + e.finalize()


def sha_compress(iv: bytes, block: bytes) -> bytes:
    """One SHA-256 compression (FIPS 180-4), returning iv + compress(iv, block)."""
    K = [int(x, 16) for x in (
        "428a2f98 71374491 b5c0fbcf e9b5dba5 3956c25b 59f111f1 923f82a4 ab1c5ed5 "
        "d807aa98 12835b01 243185be 550c7dc3 72be5d74 80deb1fe 9bdc06a7 c19bf174 "
        "e49b69c1 efbe4786 0fc19dc6 240ca1cc 2de92c6f 4a7484aa 5cb0a9dc 76f988da "
        "983e5152 a831c66d b00327c8 bf597fc7 c6e00bf3 d5a79147 06ca6351 14292967 "
        "27b70a85 2e1b2138 4d2c6dfc 53380d13 650a7354 766a0abb 81c2c92e 92722c85 "
        "a2bfe8a1 a81a664b c24b8b70 c76c51a3 d192e819 d6990624 f40e3585 106aa070 "
        "19a4c116 1e376c08 2748774c 34b0bcb5 391c0cb3 4ed8aa4a 5b9cca4f 682e6ff3 "
        "748f82ee 78a5636f 84c87814 8cc70208 90befffa a4506ceb bef9a3f7 c67178f2").split()]
    M = 0xFFFFFFFF
    r = lambda x, n: ((x >> n) | (x << (32 - n))) & M
    w = list(struct.unpack(">16I", block))
    for t in range(16, 64):
        s0 = r(w[t - 15], 7) ^ r(w[t - 15], 18) ^ (w[t - 15] >> 3)
        s1 = r(w[t - 2], 17) ^ r(w[t - 2], 19) ^ (w[t - 2] >> 10)
        w.append((w[t - 16] + s0 + w[t - 7] + s1) & M)
    H = list(struct.unpack(">8I", iv))
    a, b, c, d, e, f, g, h = H
    for t in range(64):
        t1 = (h + (r(e, 6) ^ r(e, 11) ^ r(e, 25)) + ((e & f) ^ (~e & g)) + K[t] + w[t]) & M
        t2 = ((r(a, 2) ^ r(a, 13) ^ r(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) & M
        h, g, f, e, d, c, b, a = g, f, e, (d + t1) & M, c, b, a, (t1 + t2) & M
    return struct.pack(">8I", *[(x + y) & M for x, y in zip(H, (a, b, c, d, e, f, g, h))])


H0 = bytes.fromhex("6a09e667bb67ae853c6ef372a54ff53a510e527f9b05688c1f83d9ab5be0cd19")


def main() -> None:
    rng = random.Random(0x5233)
    v: dict = {}
    # FIPS-197 C.3 first, then random
    aes_v = [{"key": "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f",
              "pt": "00112233445566778899aabbccddeeff",
              "ct": "8ea2b7ca516745bfeafc49904b496089"}]
    for _ in range(64):
        k, p = rng.randbytes(32), rng.randbytes(16)
        aes_v.append({"key": k.hex(), "pt": p.hex(), "ct": aes(k, p).hex()})
    v["aes"] = aes_v
    # SHA: "abc" single block, then random chained blocks
    abc = b"abc" + b"\x80" + b"\x00" * 52 + struct.pack(">Q", 24)
    assert sha_compress(H0, abc) == hashlib.sha256(b"abc").digest()
    sha_v = [{"iv": H0.hex(), "block": abc.hex(), "hash": hashlib.sha256(b"abc").hexdigest()}]
    for _ in range(32):
        iv, blk = rng.randbytes(32), rng.randbytes(64)
        sha_v.append({"iv": iv.hex(), "block": blk.hex(), "hash": sha_compress(iv, blk).hex()})
    v["sha"] = sha_v
    OUT.write_text(json.dumps(v, indent=1), encoding="utf-8")
    print(f"wrote {OUT} ({len(aes_v)} aes, {len(sha_v)} sha)")


if __name__ == "__main__":
    main()

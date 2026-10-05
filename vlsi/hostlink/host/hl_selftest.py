"""Host-link loopback / stress / benchmark.

    python hl_selftest.py --port auto            # the board (MEASURED-HW)
    python hl_selftest.py --fake --p-flip 1e-4   # behavioural board (SIM-HOST)

1. identity: REG_ID must read 0x484C0100.
2. stress: N random (addr, data) pairs in the RAM window, each written and read back
   (pipelined, `window` requests in flight), checked against a shadow model. Every
   pair is checked; a mismatch is a DATA ERROR. Link faults that the driver repaired
   by retry are counted separately and reported, never folded into "0 errors".
3. latency: sequential single read_reg() calls, perf_counter per access -> mean/p50/p99.
4. throughput: read_block() of `block_words` words, repeated.
"""
from __future__ import annotations

import argparse
import json
import platform
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hl_driver import HLError, HostLink, find_port, ftdi_latency_timer_ms  # noqa: E402
from hl_proto import ID_VALUE, OP_READ, OP_WRITE, REG_ID, REG_SCRATCH  # noqa: E402


def run(hl: HostLink, n: int, lat_n: int, block_words: int, block_reps: int,
        ram_words: int, seed: int, log=print) -> dict:
    rng = random.Random(seed)
    res: dict = {}

    ident = hl.read_reg(REG_ID)
    res["id"] = f"0x{ident:08x}"
    res["id_ok"] = ident == ID_VALUE
    if not res["id_ok"]:
        log(f"ID mismatch: got {res['id']}")
        return res

    # ---- stress: write+read N pairs ------------------------------------------------
    shadow: dict[int, int] = {}
    mismatches, done, t0 = 0, 0, time.perf_counter()
    half = hl.window // 2
    first_bad = []
    while done < n:
        k = min(half, n - done)
        pairs = [(4 * rng.randrange(ram_words), rng.getrandbits(32)) for _ in range(k)]
        reqs = [(OP_WRITE, a, d) for a, d in pairs] + [(OP_READ, a, 0) for a, _ in pairs]
        for a, d in pairs:
            shadow[a] = d
        frames = hl.transact_many(reqs)
        for (a, _), f in zip(pairs, frames[k:]):
            if f.data != shadow[a]:
                mismatches += 1
                if len(first_bad) < 10:
                    first_bad.append({"addr": f"0x{a:08x}", "want": f"0x{shadow[a]:08x}",
                                      "got": f"0x{f.data:08x}"})
        done += k
        if done % 10000 < k:
            log(f"  {done}/{n} pairs, {mismatches} mismatches, retries {hl.stats['retries']}")
    stress_s = time.perf_counter() - t0
    res["stress"] = {"pairs": n, "round_trips": n, "data_mismatches": mismatches,
                     "first_mismatches": first_bad, "seconds": round(stress_s, 3),
                     "pairs_per_s": round(n / stress_s, 1)}

    # ---- latency: sequential single accesses -------------------------------------
    hl.write_reg(REG_SCRATCH, 0x5A5A_1234)
    lat = []
    for _ in range(lat_n):
        t = time.perf_counter()
        v = hl.read_reg(REG_SCRATCH)
        lat.append((time.perf_counter() - t) * 1e3)
        if v != 0x5A5A_1234:
            mismatches += 1
    lat.sort()
    res["latency_ms"] = {"n": lat_n, "mean": round(statistics.fmean(lat), 4),
                         "p50": round(lat[len(lat) // 2], 4),
                         "p99": round(lat[min(len(lat) - 1, int(0.99 * len(lat)))], 4),
                         "max": round(lat[-1], 4)}

    # ---- throughput: block reads ---------------------------------------------------
    words = 0
    t0 = time.perf_counter()
    for _ in range(block_reps):
        words += len(hl.read_block(0, block_words))
    tp_s = time.perf_counter() - t0
    res["block_read"] = {"block_words": block_words, "reps": block_reps,
                         "words_per_s": round(words / tp_s, 1),
                         "payload_kB_per_s": round(4 * words / tp_s / 1e3, 2),
                         "wire_kB_per_s": round(12 * words / tp_s / 1e3, 2)}

    res["link_stats"] = dict(hl.stats)
    res["data_errors_total"] = mismatches
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="auto")
    ap.add_argument("--baud", type=int, default=12_000_000)
    ap.add_argument("--fake", action="store_true", help="behavioural board, no hardware")
    ap.add_argument("--p-flip", type=float, default=0.0, help="fake only: per-byte bit-flip prob")
    ap.add_argument("-n", type=int, default=100_000)
    ap.add_argument("--lat-n", type=int, default=10_000)
    ap.add_argument("--block-words", type=int, default=4096)
    ap.add_argument("--block-reps", type=int, default=20)
    ap.add_argument("--ram-words", type=int, default=4096)
    ap.add_argument("--window", type=int, default=16)
    ap.add_argument("--seed", type=int, default=20261005)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()

    meta = {"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "host": platform.node(),
            "baud": a.baud, "window": a.window, "seed": a.seed}
    if a.fake:
        from hl_fake import FakeBridge
        fb = FakeBridge(ram_words=a.ram_words, p_flip=a.p_flip, seed=a.seed)
        hl = HostLink("fake", baud=a.baud, window=a.window, ser=fb)
        meta.update(label="SIM-HOST", p_flip=a.p_flip)
    else:
        port = find_port() if a.port == "auto" else a.port
        if port is None:
            print("NOT-DONE: no FT2232 channel-B COM port (board not attached)")
            return 2
        lt = ftdi_latency_timer_ms(port)
        meta.update(label="MEASURED-HW", port=port, ftdi_latency_timer_ms=lt)
        if lt is not None and lt > 2:
            print(f"WARNING: FTDI latency timer on {port} is {lt} ms; set it to 1 ms "
                  "or single-access latency is floored near that value")
        hl = HostLink(port, baud=a.baud, window=a.window)

    try:
        with hl:
            res = run(hl, a.n, a.lat_n, a.block_words, a.block_reps, a.ram_words, a.seed)
    except HLError as e:
        res = {"fatal": str(e), "link_stats": dict(hl.stats)}
    if a.fake:
        res["injected_bit_flips"] = fb.flips
    out = {"meta": meta, **res}
    txt = json.dumps(out, indent=2)
    print(txt)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(txt + "\n", encoding="utf-8")
    ok = res.get("id_ok") and res.get("data_errors_total") == 0 and "fatal" not in res
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

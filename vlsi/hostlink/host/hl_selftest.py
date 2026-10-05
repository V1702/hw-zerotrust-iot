"""Host-link loopback / stress / benchmark.

    python hl_selftest.py --port auto                 # the board (MEASURED-HW)
    python hl_selftest.py --fake --p-flip 1e-4        # behavioural board (SIM-HOST)

1. identity: REG_ID must read 0x484C0200; REG_BUILD says which bitstream (quiet / emi).
   On the EMI build, EXT0 (AES encryptions done) must advance: the aggressor is running.
2. stress: N (addr, data) pairs in the RAM window, each written and read back (pipelined,
   `window` requests in flight). The data is a KNOWN pattern, pattern(seed, i), and every
   read is checked against it: a difference is a DATA MISMATCH. A transaction the retry
   budget could not deliver is an UNRECOVERED error; the run continues and counts it.
3. exactly-once: `dedup_n` DOORBELL writes, each sent, its acknowledgement deliberately
   discarded, then re-sent with the SAME SEQ until acknowledged. DOORBELL must advance by
   exactly dedup_n. REG_DUP_HITS (replays served) is reported alongside.
4. stream: stream_in() on the free-running CYCLES counter; every word must be strictly
   increasing and stats["stream_lost"] must be 0. Lost responses are recovered with
   RESEND from the bridge's stream buffer; the first-pass stream FER (with a 95 % upper
   bound) and the RESEND count are reported.
5. latency: sequential single read_reg() calls -> mean/p50/p95/p99/max.
6. throughput: read_block() of `block_words` words over RAM filled with a known pattern,
   every word checked.
Raw link quality is reported separately from the delivered result: the bridge's own
CRC/frame/overflow counters (read before and after), the host's corrupt/missing
response counts, the retries, and the raw frame error rate with a 95 % upper bound.
"""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hl_driver import (STAT_KEYS, HLBusError, HLError, HostLink, find_port,  # noqa: E402
                       ftdi_latency_timer_ms)
from hl_proto import (BUILD_NAMES, ID_VALUE, OP_READ, OP_WRITE, REG_BUILD,  # noqa: E402
                      REG_CRC_ERR, REG_CYCLES, REG_DOORBELL, REG_DUP_HITS, REG_EXT0,
                      REG_FIFO_OVF, REG_FRAME_ERR, REG_ID, REG_SCRATCH,
                      binom_upper95)


def pattern(seed: int, i: int) -> int:
    """Known 32-bit test word for index i (splitmix-style, reproducible from seed)."""
    z = (seed * 0x9E3779B97F4A7C15 + i * 0xBF58476D1CE4E5B9) & (2**64 - 1)
    z = ((z ^ (z >> 30)) * 0x94D049BB133111EB) & (2**64 - 1)
    return (z ^ (z >> 31)) & 0xFFFF_FFFF


def bridge_counters(hl: HostLink) -> dict:
    return {"crc_err": hl.read_reg(REG_CRC_ERR), "frame_err": hl.read_reg(REG_FRAME_ERR),
            "fifo_ovf": hl.read_reg(REG_FIFO_OVF)}


def run(hl: HostLink, n: int, lat_n: int, block_words: int, block_reps: int, ram_words: int,
        seed: int, dedup_n: int, stream_words: int, log=print) -> dict:
    res: dict = {}
    ident = hl.read_reg(REG_ID)
    res["id"] = f"0x{ident:08x}"
    res["id_ok"] = ident == ID_VALUE
    if not res["id_ok"]:
        log(f"ID mismatch: got {res['id']} (want 0x{ID_VALUE:08x}: wrong bitstream?)")
        return res
    build = hl.read_reg(REG_BUILD)
    res["build"] = BUILD_NAMES.get(build, f"unknown {build}")
    if build == 1:
        # v84 pacing: one encryption per UART frame at 115200 baud. v84's FSM drops 3 of
        # its 7 frame bytes (ENG_NOTES, the uart_tx busy race), so only 4 go on the wire:
        # 347.52 us per encryption -> 2877.5/s, DERIVED from the committed v84 RTL and
        # board-validated by an ILA fill-rate fit of 2850.7/s (ratio 0.991), e2a810b, 2026-08-06,
        # vlsi/reports/campaign_cadence.json + timed_runs_validation.json.
        # (The 7-byte figure, ~1645/s, is what the header comment claims, not what runs.)
        e0, t0 = hl.read_reg(REG_EXT0), time.perf_counter()
        time.sleep(1.0)
        e1, t1 = hl.read_reg(REG_EXT0), time.perf_counter()
        rate = ((e1 - e0) & 0xFFFF_FFFF) / (t1 - t0)
        res["aggressor"] = {"aes_encryptions_per_s": round(rate, 1), "running": e1 != e0,
                            "v84_expected_per_s": 2877.5,
                            "v84_pacing_ok": abs(rate / 2877.5 - 1) <= 0.03}
    before = bridge_counters(hl)
    tx0 = hl.stats["frames_tx"]

    # ---- 2. stress: write+read N pairs of a known pattern -------------------------
    mismatches, unrecovered, done, t0 = 0, 0, 0, time.perf_counter()
    half = hl.window // 2
    first_bad: list[dict] = []
    while done < n:
        k = min(half, n - done)
        # distinct addresses inside a group, so each read has one defined expected value
        base = (done * 7919) % ram_words
        pairs = [(4 * ((base + j * 257) % ram_words), pattern(seed, done + j)) for j in range(k)]
        reqs = [(OP_WRITE, a, d) for a, d in pairs] + [(OP_READ, a, 0) for a, _ in pairs]
        try:
            frames = hl.transact_many(reqs)
        except HLBusError:
            raise
        except HLError as e:
            unrecovered += k
            if len(first_bad) < 10:
                first_bad.append({"unrecovered_at_pair": done, "error": str(e)})
            done += k
            continue
        for (a, d), f in zip(pairs, frames[k:]):
            if f.data != d:
                mismatches += 1
                if len(first_bad) < 10:
                    first_bad.append({"addr": f"0x{a:08x}", "want": f"0x{d:08x}",
                                      "got": f"0x{f.data:08x}"})
        done += k
        if done % 10000 < k:
            log(f"  {done}/{n} pairs, {mismatches} mismatches, {unrecovered} unrecovered, "
                f"retries {hl.stats['retries']}")
    stress_s = time.perf_counter() - t0
    res["stress"] = {"pairs": n, "round_trips": 2 * n, "data_mismatches": mismatches,
                     "unrecovered_pairs": unrecovered, "first_failures": first_bad,
                     "seconds": round(stress_s, 3), "pairs_per_s": round(n / stress_s, 1)}

    # ---- 3. exactly-once: drop the ack, resend the same SEQ --------------------------
    db0, dh0 = hl.read_reg(REG_DOORBELL), hl.read_reg(REG_DUP_HITS)
    replay_ok = 0
    for _ in range(dedup_n):
        s = hl.next_seq()
        hl.send_raw([(s, OP_WRITE, REG_DOORBELL, 1)])
        hl.collect(1, hl.timeout, want=lambda f: f.seq == s)      # the "lost" ack
        for _ in range(hl.retries + 1):                            # host retries, SAME SEQ
            hl.send_raw([(s, OP_WRITE, REG_DOORBELL, 1)])
            got = hl.collect(1, hl.timeout, want=lambda f: f.seq == s)
            if any(f.seq == s and f.status == (OP_WRITE | 0x80) for f in got):
                replay_ok += 1
                break
            hl.flush()
        else:
            hl.sync()                                              # abandoned: resync SEQ
    db1, dh1 = hl.read_reg(REG_DOORBELL), hl.read_reg(REG_DUP_HITS)
    res["exactly_once"] = {"writes": dedup_n, "doorbell_delta": (db1 - db0) & 0xFFFF_FFFF,
                           "dup_hits_delta": (dh1 - dh0) & 0xFFFF_FFFF,
                           "replayed_acks_received": replay_ok}
    # The gate is the side effect: exactly one increment per logical write, however many
    # times it was sent. DUP_HITS equals `writes` on a clean link; fewer means some first
    # sends were themselves corrupted (never executed), which the raw counters show.
    res["exactly_once"]["ok"] = (res["exactly_once"]["doorbell_delta"] == dedup_n
                                 and replay_ok == dedup_n)

    # ---- 4. stream: CYCLES must be strictly increasing, nothing lost ----------------
    seen: list[int] = []
    s0 = {k: hl.stats[k] for k in ("stream_lost", "stream_frames_expected",
                                     "stream_missing_first_pass", "stream_resend_requests")}
    t0 = time.perf_counter()
    hl.stream_in(seen.extend, addr=REG_CYCLES, max_words=stream_words)
    st_s = time.perf_counter() - t0
    nonmono = sum(1 for x, y in zip(seen, seen[1:]) if ((y - x) & 0xFFFF_FFFF) == 0
                  or ((y - x) & 0xFFFF_FFFF) > 0x8000_0000)
    sd = {k: hl.stats[k] - v for k, v in s0.items()}
    res["stream"] = {"words_target": stream_words, "words_delivered": len(seen),
                     "stream_lost": sd["stream_lost"], "non_monotonic": nonmono,
                     "words_per_s": round(len(seen) / st_s, 1),
                     "frames_expected": sd["stream_frames_expected"],
                     "frames_missing_first_pass": sd["stream_missing_first_pass"],
                     "resend_requests": sd["stream_resend_requests"],
                     "stream_fer": (sd["stream_missing_first_pass"] / sd["stream_frames_expected"]
                                    if sd["stream_frames_expected"] else None),
                     "stream_fer_upper95": binom_upper95(sd["stream_missing_first_pass"],
                                                         sd["stream_frames_expected"])}

    # ---- 5. latency ------------------------------------------------------------------
    hl.write_reg(REG_SCRATCH, 0x5A5A_1234)
    lat, lat_bad = [], 0
    for _ in range(lat_n):
        t = time.perf_counter()
        v = hl.read_reg(REG_SCRATCH)
        lat.append((time.perf_counter() - t) * 1e3)
        lat_bad += v != 0x5A5A_1234
    lat.sort()
    q = lambda f: round(lat[min(len(lat) - 1, int(f * len(lat)))], 4)   # noqa: E731
    res["latency_ms"] = {"n": lat_n, "mean": round(statistics.fmean(lat), 4),
                         "p50": q(0.50), "p95": q(0.95), "p99": q(0.99),
                         "max": round(lat[-1], 4), "data_mismatches": lat_bad}

    # ---- 6. throughput over a known pattern ------------------------------------------
    words = min(block_words, ram_words)
    fill = [pattern(seed ^ 0xB10C, i) for i in range(words)]
    hl.transact_many([(OP_WRITE, 4 * i, fill[i]) for i in range(words)])
    got_words, blk_bad = 0, 0
    t0 = time.perf_counter()
    for _ in range(block_reps):
        blk = hl.read_block(0, words)
        got_words += len(blk)
        blk_bad += sum(1 for x, y in zip(blk, fill) if x != y) + abs(len(blk) - words)
    tp_s = time.perf_counter() - t0
    res["block_read"] = {"block_words": words, "reps": block_reps, "data_mismatches": blk_bad,
                         "words_per_s": round(got_words / tp_s, 1),
                         "payload_kB_per_s": round(4 * got_words / tp_s / 1e3, 2),
                         "wire_kB_per_s": round(13 * got_words / tp_s / 1e3, 2)}

    # ---- raw link quality (never folded into the delivered result) --------------------
    after = bridge_counters(hl)
    st = dict(hl.stats)
    d_bridge = {k: (after[k] - before[k]) & 0xFFFF_FFFF for k in before}
    req_frames = st["frames_tx"] - tx0
    resp_frames = st["frames_rx"]
    raw_fail = (d_bridge["crc_err"] + d_bridge["frame_err"] + st["resp_corrupt"]
                + st["resp_missing"])
    total = req_frames + resp_frames
    res["raw_link"] = {
        "request_frames": req_frames, "response_frames_good": resp_frames,
        "bridge_crc_err": d_bridge["crc_err"], "bridge_frame_err": d_bridge["frame_err"],
        "bridge_fifo_ovf": d_bridge["fifo_ovf"],
        "host_resp_corrupt": st["resp_corrupt"], "host_resp_missing": st["resp_missing"],
        "retries": st["retries"], "raw_frame_failures": raw_fail,
        "raw_frame_error_rate": raw_fail / total if total else None,
        "raw_frame_error_rate_upper95": binom_upper95(raw_fail, total),
        "note": "failures = bridge CRC + bridge frame + host corrupt + host missing responses, "
                "over all frames both directions; upper95 is one-sided Clopper-Pearson"}
    res["link_stats"] = st
    res["link_stats_legend"] = STAT_KEYS
    res["unrecovered_errors_total"] = unrecovered + st["unrecovered"]
    res["data_errors_total"] = mismatches + lat_bad + blk_bad
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="auto")
    ap.add_argument("--baud", type=int, default=12_000_000)
    ap.add_argument("--fake", action="store_true", help="behavioural board, no hardware")
    ap.add_argument("--fake-build", type=int, default=0, help="fake only: 0 quiet, 1 emi")
    ap.add_argument("--p-flip", type=float, default=0.0, help="fake only: per-byte bit-flip prob")
    ap.add_argument("--p-drop", type=float, default=0.0, help="fake only: response drop prob")
    ap.add_argument("-n", type=int, default=100_000)
    ap.add_argument("--lat-n", type=int, default=10_000)
    ap.add_argument("--block-words", type=int, default=4096)
    ap.add_argument("--block-reps", type=int, default=20)
    ap.add_argument("--ram-words", type=int, default=4096)
    ap.add_argument("--dedup-n", type=int, default=1000)
    ap.add_argument("--stream-words", type=int, default=100_000)
    ap.add_argument("--window", type=int, default=16)
    ap.add_argument("--seed", type=int, default=20261005)
    ap.add_argument("--bitstream", help="recorded in meta only")
    ap.add_argument("--bitstream-sha256", help="recorded in meta only")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()

    meta = {"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "host": platform.node(),
            "baud": a.baud, "window": a.window, "seed": a.seed, "bitstream": a.bitstream,
            "bitstream_sha256": a.bitstream_sha256}
    if a.fake:
        from hl_fake import FakeBridge
        fb = FakeBridge(ram_words=a.ram_words, p_flip=a.p_flip, p_drop=a.p_drop, seed=a.seed,
                        build_id=a.fake_build)
        hl = HostLink("fake", baud=a.baud, window=a.window, ser=fb)
        meta.update(label="SIM-HOST", p_flip=a.p_flip, p_drop=a.p_drop, port=None,
                    ftdi_latency_timer_ms=None)
    else:
        port = find_port() if a.port == "auto" else a.port
        if port is None:
            print("NOT-DONE: no FT2232 channel-B COM port (board not attached)")
            return 2
        lt = ftdi_latency_timer_ms(port)
        meta.update(label="MEASURED-HW", port=port, ftdi_latency_timer_ms=lt,
                    ftdi_latency_timer_source=r"registry HKLM\SYSTEM\CurrentControlSet\Enum\FTDIBUS\<dev>\0000\Device Parameters\LatencyTimer")
        if lt != 1:
            print(f"WARNING: FTDI latency timer on {port} reads {lt} ms (must be 1 ms); "
                  "the latency gate will FAIL")
        hl = HostLink(port, baud=a.baud, window=a.window)

    try:
        with hl:
            res = run(hl, a.n, a.lat_n, a.block_words, a.block_reps, a.ram_words, a.seed,
                      a.dedup_n, a.stream_words)
    except HLError as e:
        res = {"fatal": str(e), "link_stats": dict(hl.stats)}
    if not a.fake:      # re-read after the run: the value must not have changed under us
        meta["ftdi_latency_timer_ms_after"] = ftdi_latency_timer_ms(meta["port"])
    if a.fake:
        res["injected_bit_flips"] = fb.flips
        res["injected_response_drops"] = fb.drops
    out = {"meta": meta, **res}
    txt = json.dumps(out, indent=2)
    print(txt)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(txt + "\n", encoding="utf-8")
    ok = (res.get("id_ok") and "fatal" not in res and res.get("data_errors_total") == 0
          and res.get("unrecovered_errors_total") == 0
          and res.get("exactly_once", {}).get("ok")
          and res.get("stream", {}).get("stream_lost") == 0)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

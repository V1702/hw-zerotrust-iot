"""Fresh benign v84 campaigns over the UART host link (build/hl_cap_top.bit).

    python vlsi/hostlink/host/hl_capture.py --n 36 --out vlsi/reports/r1_fresh_benign

Each capture = one whole v84 campaign (2 x 1024 encryptions), one row per
dbg_strobe event, written in the v84 ILA CSV layout so every existing consumer
(`admissibility`, `windows_from_capture`) reads it unchanged. Per capture the
sidecar `runNN.json` records the wall-clock timestamps the host observed
(arm, campaign start seen, done seen), the bitstream SHA-256 and link stats.

The board must already carry hl_cap_top.bit (syn/program_hl.tcl); BUILD must
read 2 or nothing is captured. A capture failing its own structural check
(2048 valid words, phase/group pattern) goes to `<out>/rejected/`, never next
to the admissible ones.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hl_driver import HostLink  # noqa: E402

CSR = 0x0001_0000
REG_ID, REG_BUILD, REG_EXT0 = CSR + 0x00, CSR + 0x2C, CSR + 0x30
REG_CAP_CTRL, REG_CAP_ENC0 = CSR + 0x38, CSR + 0x3C
N_WORDS = 2048
HEADER = ["Sample in Buffer", "Sample in Window", "TRIGGER", "dbg_sample[15:0]",
          "dbg_phase", "dbg_group", "dbg_ctxor[7:0]", "dbg_strobe"]


def utc(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds")


def decode(words: list[int]) -> tuple[list[dict], list[str]]:
    rows, faults = [], []
    for i, w in enumerate(words):
        valid, group, phase = (w >> 31) & 1, (w >> 25) & 1, (w >> 24) & 1
        ctx, samp = (w >> 16) & 0xFF, w & 0xFFFF
        if not valid:
            faults.append(f"word {i}: valid=0")
        if phase != i >> 10:
            faults.append(f"word {i}: phase {phase} != {i >> 10}")
        if group != int((i & 1023) >= 512):
            faults.append(f"word {i}: group {group}")
        rows.append({"phase": phase, "group": group, "ctxor": ctx, "sample": samp,
                     "valid": valid})
    return rows, faults


def write_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        w.writerow(["Radix - UNSIGNED"] + ["UNSIGNED"] * (len(HEADER) - 1))
        for i, r in enumerate(rows):
            w.writerow([i, i, int(i == 0), r["sample"], r["phase"], r["group"],
                        r["ctxor"], r["valid"]])


def capture_one(hl: HostLink, poll_s: float, timeout_s: float) -> dict:
    seq0 = hl.read_reg(REG_CAP_CTRL) & 0xFFFF
    t_arm = time.time()
    hl.write_reg(REG_CAP_CTRL, 1)
    t_start_seen = None
    while True:
        st = hl.read_reg(REG_CAP_CTRL)
        now = time.time()
        if (st >> 29) & 1 and t_start_seen is None:
            t_start_seen = now
        if (st >> 31) & 1 and (st & 0xFFFF) != seq0:
            break
        if now - t_arm > timeout_s:
            raise TimeoutError(f"no completed campaign {timeout_s}s after arm (status {st:#x})")
        time.sleep(poll_s)
    t_done = time.time()
    words = hl.read_block(0, N_WORDS)
    return {"words": words, "t_arm": t_arm, "t_start_seen": t_start_seen,
            "t_done_seen": t_done, "seq": st & 0xFFFF,
            "enc_count_at_start": hl.read_reg(REG_CAP_ENC0)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=36)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--bit", type=Path,
                    default=Path(__file__).resolve().parents[1] / "build" / "hl_cap_top.bit")
    ap.add_argument("--poll", type=float, default=0.05)
    args = ap.parse_args()

    out = args.out
    if out.exists() and any(out.glob("run*.csv")):
        print(f"{out} already holds captures; use a FRESH directory", file=sys.stderr)
        return 2
    (out / "rejected").mkdir(parents=True, exist_ok=True)
    bit_sha = hashlib.sha256(args.bit.read_bytes()).hexdigest()

    hl = HostLink.auto()
    build = hl.read_reg(REG_BUILD)
    if build != 2:
        print(f"BUILD reads {build}, not 2: the board is not running hl_cap_top", file=sys.stderr)
        return 2
    session = {"started_utc": utc(time.time()), "port": hl.ser.port,
               "id": f"{hl.read_reg(REG_ID):#010x}", "build": build,
               "bitstream": str(args.bit.name), "bitstream_sha256": bit_sha, "captures": []}
    good = 0
    k = 0
    while good < args.n and k < 3 * args.n:
        k += 1
        c = capture_one(hl, args.poll, timeout_s=5.0)
        rows, faults = decode(c["words"])
        name = f"run{good + 1:02d}" if not faults else f"reject{k:02d}"
        dest = out / name if not faults else out / "rejected" / name
        write_csv(dest.with_suffix(".csv"), rows)
        meta = {"capture": dest.with_suffix(".csv").name, "admissible_structure": not faults,
                "faults": faults[:10], "n_faults": len(faults),
                "arm_utc": utc(c["t_arm"]),
                "campaign_start_seen_utc": utc(c["t_start_seen"]) if c["t_start_seen"] else None,
                "campaign_start_unix": c["t_start_seen"] or c["t_arm"],
                "done_seen_utc": utc(c["t_done_seen"]), "done_seen_unix": c["t_done_seen"],
                "campaign_seq": c["seq"], "enc_count_at_start": c["enc_count_at_start"],
                "bitstream_sha256": bit_sha, "link_stats": dict(hl.stats)}
        dest.with_suffix(".json").write_text(json.dumps(meta, indent=2))
        session["captures"].append(meta)
        if not faults:
            good += 1
        print(f"{name}: faults={len(faults)} start={meta['campaign_start_seen_utc']}", flush=True)
    session["finished_utc"] = utc(time.time())
    session["n_admissible_structure"] = good
    (out / "session.json").write_text(json.dumps(session, indent=2))
    return 0 if good >= args.n else 1


if __name__ == "__main__":
    sys.exit(main())

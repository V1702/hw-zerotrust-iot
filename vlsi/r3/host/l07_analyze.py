"""L-07 (#8) B1 verdicts from a committed raw (C-40). Calls the merged judges (reverify_l07) unchanged.

    python -m vlsi.r3.host.l07_analyze RAW      # writes results/r3/<sha>_<utc>_l07_b1.json
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sys
import time
from pathlib import Path

from vlsi.r3.host import l07_session as L
from vlsi.r3.host import r3_session as S
from vlsi.r3.host import reverify_l07 as J


def final_records(raw: Path) -> list[dict]:
    """The records of checkpointed attempts only. Refuses a smoke raw and a raw that differs from its manifest."""
    last = S.read_records(L.hashlog(raw))[-1]
    if last["bytes"] != raw.stat().st_size or S.sha_prefix(raw, last["bytes"]) != last["sha256"]:
        raise ValueError("raw differs from its manifest")
    recs = S.read_records(raw)
    if any(r.get("label") for r in recs):
        raise ValueError(f"{L.SMOKE_LABEL}: a smoke raw is never judged")
    done = {r["block"]: r["attempt"] for r in recs if r["kind"] == "checkpoint"}
    return [r for r in recs if r.get("block") is not None and done.get(r["block"]) == r.get("attempt")]


def judge(recs: list[dict]) -> dict:
    """A check with no record is a FAIL: the segment stopped before it."""
    by = {c: [r["rec"] for r in recs if r["kind"] == "record" and r["check"] == c] for c in L.FIELDS}
    out = {c: {"verdict": "FAIL", "reason": "no record"} for c in L.FIELDS}
    cfg = J.load_config()
    if by["ring_lock"]:
        J.require_bitstream(cfg, next(r for r in recs if r["kind"] == "ring_export")["bitstream_sha256"])
        out["ring_lock"] = J.judge_ring_lock(by["ring_lock"][0]["lock"], by["ring_lock"][0]["routed"])
    if by["puf_enrol"]:
        out["puf_enrol"] = J.judge_puf_enrol(by["puf_enrol"][0])
    out["puf_reliability"] = J.judge_puf(by["puf_reliability"], cfg["puf_reliability"]["n_boots"])
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    raw = Path(argv[0]).resolve()
    checks = judge(final_records(raw))
    head = S.V._git("rev-parse", "HEAD")
    res = {"check": "r3_l07_B1", "git_sha": head, "batch_nonce": secrets.token_hex(8), "tier": "MEASURED-HW",
           "raw": raw.relative_to(L.REPO).as_posix(), "raw_sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
           "run_git_sha": S.read_records(raw)[0]["git_sha"], "run_batch_nonce": S.read_records(raw)[0]["batch_nonce"],
           "checks": checks}
    p = L.REPO / "results" / "r3" / f"{head[:7]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_l07_b1.json"
    p.write_text(json.dumps(res, indent=1, default=str) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({c: v["verdict"] for c, v in checks.items()}), p.relative_to(L.REPO))
    return 0 if all(v["verdict"] == "PASS" for v in checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

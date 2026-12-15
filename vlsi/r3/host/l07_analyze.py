"""L-07 (#8) B1 and B2 verdicts from a committed raw (C-40, C-41). Calls the merged judges (reverify_l07) unchanged.

    python -m vlsi.r3.host.l07_analyze RAW      # writes results/r3/<sha>_<utc>_l07_<segment>.json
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


def judge(recs: list[dict], segment: str = "B1") -> dict:
    """The checks of one segment. A check with no record is a FAIL: the segment stopped before it."""
    cfg = J.load_config()
    by = {c: [r for r in recs if r["kind"] == "record" and r["check"] == c] for c in L.SEGMENT_RECORDS[segment]}
    return (judge_b1 if segment == "B1" else judge_b2)(recs, {c: [r["rec"] for r in v] for c, v in by.items()}, by, cfg)


def judge_b1(recs: list[dict], by: dict, _full: dict, cfg: dict) -> dict:
    out = {c: {"verdict": "FAIL", "reason": "no record"} for c in L.SEGMENT_RECORDS["B1"]}
    if by["ring_lock"]:
        J.require_bitstream(cfg, next(r for r in recs if r["kind"] == "ring_export")["bitstream_sha256"])
        out["ring_lock"] = J.judge_ring_lock(by["ring_lock"][0]["lock"], by["ring_lock"][0]["routed"])
    if by["puf_enrol"]:
        out["puf_enrol"] = J.judge_puf_enrol(by["puf_enrol"][0])
    out["puf_reliability"] = J.judge_puf(by["puf_reliability"], cfg["puf_reliability"]["n_boots"])
    return out


def judge_calibration(full: list[dict], cfg: dict) -> dict:
    """Every registered block size must carry one calibration record, and each is judged on its own."""
    import numpy as np
    want = [str(k) for k in cfg["calibration"]["blk_sel"]]
    got: dict = {}
    for r in full:
        J.require_bitstream(cfg, r["bitstream_sha256"])
        got.setdefault(str(r["blk_sel"]), []).append(J.judge_calibration(np.array(r["rec"]["ops"]), r["rec"]["centre"], cfg["calibration"]))
    per = {k: v[0] for k, v in got.items() if len(v) == 1}
    missing = [int(k) for k in want if k not in got]
    extra = sorted(k for k in got if k not in want or len(got[k]) > 1)
    ok = not missing and not extra and all(v["verdict"] == "PASS" for v in per.values())
    return {"verdict": "PASS" if ok else "FAIL", "per_blk": per, "missing": missing, "unregistered_or_repeated": extra}


def judge_b2(_recs: list[dict], by: dict, full: dict, cfg: dict) -> dict:
    out = {"calibration": judge_calibration(full["calibration"], cfg)}
    out["fail_closed"] = J.judge_fail_closed(by["fail_closed"])
    out["recal_programming"] = J.judge_recal(by["programming"], cfg["recal_programming"]["n_programmings"])
    out["nonce_distinct"] = J.judge_nonce(by["programming"], cfg["nonce_distinct"]["n_programmings"])
    if full["xadc_vs_sysmon"]:
        J.require_bitstream(cfg, full["xadc_vs_sysmon"][0]["bitstream_sha256"])
        out["xadc_vs_sysmon"] = J.judge_xadc(by["xadc_vs_sysmon"][0]["pairs"], cfg)
    else:
        out["xadc_vs_sysmon"] = {"verdict": "FAIL", "reason": "no record"}
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    raw = Path(argv[0]).resolve()
    segment = S.read_records(raw)[0]["segment"]
    checks = judge(final_records(raw), segment)
    head = S.V._git("rev-parse", "HEAD")
    res = {"check": f"r3_l07_{segment}", "git_sha": head, "batch_nonce": secrets.token_hex(8), "tier": "MEASURED-HW",
           "raw": raw.relative_to(L.REPO).as_posix(), "raw_sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
           "run_git_sha": S.read_records(raw)[0]["git_sha"], "run_batch_nonce": S.read_records(raw)[0]["batch_nonce"],
           "checks": checks}
    p = L.REPO / "results" / "r3" / f"{head[:7]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_l07_{segment.lower()}.json"
    p.write_text(json.dumps(res, indent=1, default=str) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({c: v["verdict"] for c, v in checks.items()}), p.relative_to(L.REPO))
    return 0 if all(v["verdict"] == "PASS" for v in checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

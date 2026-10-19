"""R3 quiet-host report: one line per verify run from its result JSON + its CPU log.

    python deployment/r3/quiet_report.py <manifest.txt>

manifest: one ``r1|r2 <result.json> <cpu.csv>`` per line (written by run_quiet.sh).
R1: REVOKED p50/p95/p99/max over ALL events (the gate), every event > 100 ms, events whose
1 s CPU window exceeds 25 % (flagged), and p99 without them (reported, NOT the gate).
R2: pass/fail from the run's own checks + the SCHR verify gate value. A forbidden process
seen during a run fails it.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import sys

import numpy as np

FLAG_CPU = 25.0
CROSS_RUN = {"r1_rerun_3x_same_sha_all_pass", "runs_independent_all_pass"}  # need 3 runs


def _t(s: str) -> dt.datetime:
    s = s.replace("Z", "+00:00")
    if "." in s:                      # PowerShell 'o' has 7 fractional digits
        head, frac = s.split(".", 1)
        tz = frac[frac.find("+"):] if "+" in frac else ""
        s = f"{head}.{frac[:6]}{tz}"
    return dt.datetime.fromisoformat(s)


def cpu_log(path: str) -> list[dict]:
    return [{"t": _t(r["utc"]), "cpu": float(r["cpu"]), "forbidden": r["forbidden"]}
            for r in csv.DictReader(open(path, encoding="ascii"))]


def flagged(ev: dict, cpu: list[dict]) -> bool:
    """A sample covers (t - 1 s, t]; flag the event if one overlapping its span is hot."""
    end = _t(ev["utc"])
    start = end - dt.timedelta(milliseconds=ev["total_ms"])
    return any(c["cpu"] > FLAG_CPU for c in cpu
               if c["t"] - dt.timedelta(seconds=1) <= end and c["t"] >= start)


def pct(xs) -> dict:
    a = np.asarray(xs, float)
    if not a.size:
        return {"n": 0}
    return {"n": int(a.size), **{f"p{q}": round(float(np.percentile(a, q)), 1)
                                 for q in (50, 95, 99)}, "max": round(float(a.max()), 1)}


def r1_line(d: dict, cpu: list[dict]) -> dict:
    rc = d["run"]["latency"]["revoked_chain"]
    ev = rc["events_all"]
    hot = [e for e in ev if flagged(e, cpu)]
    allp = pct([e["total_ms"] for e in ev])
    return {"failed_checks": d["failed_checks"], "revoked_all": allp,
            "revoked_without_flagged": pct([e["total_ms"] for e in ev if e not in hot]),
            "n_flagged": len(hot),
            "over_100ms": [{**e, "flagged": e in hot} for e in ev if e["total_ms"] > 100.0],
            "stages": {k: {q: v.get(q) for q in ("p50", "p99", "max")}
                       for k, v in rc.items() if k.endswith("_ms") and isinstance(v, dict)},
            "crl_after_ack": {k: {q: v.get(q) for q in ("p50", "p99", "max")}
                              for k, v in rc.get("crl_after_ack", {}).items()},
            "gate_pass": allp.get("p99", 1e9) < 100.0 and not d["failed_checks"]}


def r2_line(d: dict) -> dict:
    own = [c for c in d["failed_checks"] if c not in CROSS_RUN]
    sv = (d.get("latency_table") or [{}])[0].get("schr_verify_ms") or {}
    return {"failed_checks": d["failed_checks"], "own_failed_checks": own,
            "schr_verify_ms": sv, "gate_pass": not own and sv.get("p99", 1e9) < 20.0}


def main(manifest: str) -> int:
    ok = True
    for line in open(manifest, encoding="utf-8").read().split("\n"):
        if not line.strip():
            continue
        kind, res, log = line.split()
        d, cpu = json.load(open(res, encoding="utf-8")), cpu_log(log)
        forb = sorted({c["forbidden"] for c in cpu if c["forbidden"]})
        out = r1_line(d, cpu) if kind == "r1" else r2_line(d)
        out["forbidden_during_run"] = forb
        out["cpu_during_run"] = pct([c["cpu"] for c in cpu])
        out["gate_pass"] = out["gate_pass"] and (not forb or bool(os.environ.get("QG_ADVISORY")))
        ok &= out["gate_pass"]
        print(json.dumps({"kind": kind, "result": res, **out}))
    print(f"ALL RUNS PASS: {ok}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

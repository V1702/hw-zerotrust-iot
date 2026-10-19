"""R3 controlled-load A/B report: one line per verify_r1 result, then the
pre-registered decision (config/r1_gate_plan.json).

    python deployment/r3/ab_report.py <result.json>...           # per-run lines
    python deployment/r3/ab_report.py --decide <result.json>...   # + A/B decision
"""
from __future__ import annotations

import json
import sys

import numpy as np

GATE_MS = 100.0


def summarise(path: str) -> dict:
    d = json.load(open(path, encoding="utf-8"))
    raw = d.get("run") or d
    lat = (raw.get("latency") or {})
    r = lat.get("revoked_chain") or {}
    tot = np.array([e["total_ms"] for e in r.get("events_all", [])], dtype=float)
    out = {"file": path, "crl_defer": (raw.get("meta") or {}).get("crl_defer"),
           "n": int(tot.size), "failures": len(lat.get("failures", []))}
    if tot.size:
        rng = np.random.default_rng(0)
        boot = [np.percentile(rng.choice(tot, tot.size), 99) for _ in range(2000)]
        out.update({k: round(float(np.percentile(tot, q)), 2)
                    for k, q in (("p50", 50), ("p95", 95), ("p99", 99))})
        out["p99_ci95"] = [round(float(np.percentile(boot, 2.5)), 2),
                           round(float(np.percentile(boot, 97.5)), 2)]
        out["max"] = round(float(tot.max()), 2)
        out["pass"] = out["p99"] <= GATE_MS and not out["failures"]
    out["events_over_100ms"] = r.get("events_over_100ms", [])
    for k in ("keys_zeroized->probe_start_ms", "probe_start->broker_refuses_old_cert_ms",
              "crl_start_minus_refusal_ms", "refusing_probe_ms"):
        v = r.get(k) or {}
        out[k] = {"p50": v.get("p50"), "p99": v.get("p99")}
    out["refusal_reasons"] = r.get("refusal_reasons")
    return out


def decide(rows: list[dict]) -> str:
    on = [x for x in rows if x["crl_defer"] == "on"]
    off = [x for x in rows if x["crl_defer"] == "off"]
    if len(on) != 3 or len(off) != 3:
        return f"INVALID: need 3 ON + 3 OFF, have {len(on)} + {len(off)}"
    if not all(x.get("pass") for x in on):
        return "ON FAILS >= 1 -> overlap is not the (only) cause"
    n_off_fail = sum(not x.get("pass") for x in off)
    if n_off_fail >= 2:
        return f"OVERLAP CONFIRMED: ON 3/3 pass, OFF fails {n_off_fail}/3 -> the fix holds"
    return f"INCONCLUSIVE: ON 3/3 pass but OFF fails only {n_off_fail}/3"


if __name__ == "__main__":
    args = sys.argv[1:]
    want = args and args[0] == "--decide"
    rows = [summarise(p) for p in args[1 if want else 0:]]
    for x in rows:
        print(json.dumps(x))
    if want:
        print(json.dumps({"decision": decide(rows)}))

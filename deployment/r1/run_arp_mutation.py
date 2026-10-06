"""R2 item 1 (host): run the ARP mutation control and record it.

    python -m deployment.r1.run_arp_mutation [--cycles 50]

Brings up the R1 lab broker (the gateway's netns need a real TCP peer), runs
``deployment.r1.arp_mutation`` in the gateway container, and writes
``results/r1/arp_mutation_<sha>.json`` (never overwritten). Verdict:

* fix ON  must fail 0 of N cycles;
* fix OFF must fail >= 1, or the result says the root cause is NOT demonstrated.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "deployment" / "r1" / "docker-compose.r1.yml"
RAW = REPO / "deployment" / "r1" / "out" / "arp_mutation_raw.json"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=50)
    args = ap.parse_args()
    sys.path.insert(0, str(REPO))
    from core.result_store import head_sha, require_committed_tree
    tree = require_committed_tree("run_arp_mutation.py")
    sha = head_sha()
    c = ["docker", "compose", "-f", str(COMPOSE)]
    run = lambda *a, **kw: subprocess.run([*c, *a], capture_output=True, text=True,  # noqa: E731
                                          encoding="utf-8", errors="replace", **kw)
    if RAW.exists():
        RAW.unlink()
    run("down", "-v", "--remove-orphans")
    t0 = time.time()
    try:
        for step in (("run", "--rm", "pki"), ("up", "-d", "broker")):
            p = run(*step, timeout=600)
            if p.returncode != 0:
                print(p.stdout[-3000:], p.stderr[-3000:])
                return 2
        p = run("run", "--rm", "--no-deps", "gateway", "python", "-m",
                "deployment.r1.arp_mutation", "--cycles", str(args.cycles), timeout=3600)
        print(p.stdout[-4000:])
        if p.returncode != 0 or not RAW.exists():
            print(p.stderr[-4000:])
            return 2
    finally:
        run("down", "-v", "--remove-orphans")
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    off, on = raw["off"], raw["on"]
    verdict = {
        "on_zero_failures": on["failed"] == 0,
        "off_fails": off["failed"] > 0,
        "root_cause": ("demonstrated: fix OFF fails, fix ON does not"
                       if off["failed"] > 0 and on["failed"] == 0 else
                       "NOT demonstrated: fix OFF did not fail" if off["failed"] == 0
                       else "fix ON FAILED"),
    }
    result = {"what": "ARP mutation control for the br0 MAC pin (1a715f8)",
              "git_sha": sha, "tree": tree, "elapsed_s": round(time.time() - t0, 1),
              "counts": {k: {x: raw[k][x] for x in ("cycles", "failed", "stale_neighbour",
                                                    "connect_failed", "br0_moved",
                                                    "precondition_failed")}
                         for k in ("off", "on")},
              "verdict": verdict, "raw": raw}
    out = REPO / "results" / "r1" / f"arp_mutation_{sha}.json"
    with open(out, "x", encoding="utf-8") as f:       # never overwrite evidence
        f.write(json.dumps(result, indent=1) + "\n")
    print(json.dumps({"file": str(out.relative_to(REPO)), **result["counts"],
                      **verdict}, indent=1))
    return 0 if verdict["on_zero_failures"] and verdict["off_fails"] else 1


if __name__ == "__main__":
    sys.exit(main())

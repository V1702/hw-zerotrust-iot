"""R2 verification (first commits, before the schema freeze).

    python verify_r2_pretasks.py            # Docker: revocation e2e + ARP mutation control
    python verify_r2_pretasks.py --no-arp   # skip the ~10 min mutation control

Checks, each recorded in results/r2/<sha>_<utc>.json (append-only):

  revocation_default_broker  -- R2 item 2. REVOKED driven by the real
      ResponseEngine on the DEFAULT mosquitto.conf: the revoked cert refused at
      TLS, the bystander accepted, the broker copy staged by the publisher.
      Latency REVOKED verdict -> refusal recorded.
  arp_mutation_control       -- R2 item 1. 50 port churn cycles with the br0
      MAC pin OFF and 50 ON: ON must fail 0/50; OFF must fail, or the root
      cause is not demonstrated.

Refuses to run if any tracked file other than .gitignore / current_state.md
is modified (core.result_store.require_committed_tree).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-arp", action="store_true")
    args = ap.parse_args()
    from core.result_store import TREE_STATE, head_sha, write_result
    from deployment.r2 import run_revocation_e2e
    sha = head_sha()
    result: dict = {"phase": "R2 first commits", "started": time.time(),
                    "tree": TREE_STATE, "checks": {}}
    rev = run_revocation_e2e.run(sha=sha)
    raw = rev.get("raw") or {}
    result["revocation_default_broker"] = {k: v for k, v in rev.items() if k != "raw"}
    result["revocation_default_broker"]["raw"] = raw
    result["checks"]["revocation_default_broker"] = {
        "pass": bool(raw.get("checks")) and all(raw["checks"].values())
                and "harness_error" not in raw,
        "tier": "SW-MEASURED", "checks": raw.get("checks"),
        "latency_ms": raw.get("latency_ms"), "error": raw.get("harness_error")}
    if not args.no_arp:
        p = subprocess.run([sys.executable, "-m", "deployment.r1.run_arp_mutation",
                            "--cycles", "50"], cwd=REPO, capture_output=True, text=True)
        out = REPO / "results" / "r1" / f"arp_mutation_{sha}.json"
        arp = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
        result["checks"]["arp_mutation_control"] = {
            "pass": p.returncode == 0 and arp is not None,
            "tier": "SW-MEASURED", "file": str(out.relative_to(REPO)),
            "counts": arp and arp["counts"], "verdict": arp and arp["verdict"],
            "stdout_tail": p.stdout[-2000:]}
    failed = sorted(k for k, v in result["checks"].items() if not v["pass"])
    result["failed_checks"] = failed
    result["overall"] = "FAIL" if failed else "PASS"
    result["finished"] = time.time()
    run_file = write_result("r2", result, sha=sha)
    for k, v in result["checks"].items():
        print(f"  [{'PASS' if v['pass'] else 'FAIL'}] {k}")
    print(f"result: {run_file.relative_to(REPO)}\nOVERALL: {result['overall']}")
    return 0 if not failed else 1


if __name__ == "__main__":
    from core.result_store import require_committed_tree  # R2 item 5
    require_committed_tree(__file__)
    sys.exit(main())

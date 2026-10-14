"""R2 follow-up 1 (host): bring up the default-broker lab and run the SIGKILL campaign.

    python -m deployment.r2.run_crash_e2e

Returns the raw in-container result plus the broker's log.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "deployment" / "r2" / "docker-compose.crash.yml"
RAW = REPO / "deployment" / "r1" / "out" / os.environ.get("ZT_CRASH_OUT", "crash_e2e_raw.json")


def run(sha: str | None = None, timeout_s: int = 1800) -> dict:
    # the SHA comes from the caller or ZT_R1_GIT_SHA; never a silent "unknown"
    # (c0c81a8 batch: a default sha="unknown" overrode the exported variable)
    sha = sha or os.environ.get("ZT_R1_GIT_SHA")
    if not sha:
        raise SystemExit("run_crash_e2e: no git SHA (set ZT_R1_GIT_SHA)")
    c = ["docker", "compose", "-f", str(COMPOSE)]
    env = {**os.environ, "ZT_R1_GIT_SHA": sha}

    def dc(*a, **kw):
        return subprocess.run([*c, *a], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=env, **kw)

    if RAW.exists():
        RAW.unlink()
    dc("down", "-v", "--remove-orphans")
    t0 = time.time()
    try:
        pk = dc("run", "--rm", "pki", timeout=timeout_s)
        if pk.returncode != 0:
            return {"error": "pki init failed", "log": (pk.stdout + pk.stderr)[-4000:]}
        up = dc("up", "--no-deps", "--abort-on-container-exit", "--exit-code-from",
                "gateway", "broker", "gateway", timeout=timeout_s)
        broker_log = dc("logs", "--no-color", "broker").stdout
    finally:
        dc("down", "-v", "--remove-orphans")
    out = {"exit_code": up.returncode, "elapsed_s": round(time.time() - t0, 1),
           "broker_log_tail": broker_log[-6000:],
           "compose_tail": (up.stdout + up.stderr)[-6000:]}
    if RAW.exists():
        out["raw"] = json.loads(RAW.read_text(encoding="utf-8"))
    return out


if __name__ == "__main__":
    r = run()
    print(json.dumps({"exit_code": r.get("exit_code"),
                      "summary": (r.get("raw") or {}).get("summary"),
                      "error": r.get("error") or (r.get("raw") or {}).get("harness_error")},
                     indent=1))
    sys.exit(0 if r.get("exit_code") == 0 else 1)

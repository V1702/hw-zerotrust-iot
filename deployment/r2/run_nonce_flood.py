"""R2 follow-up 2 (host): bring up the flood lab and run one scenario.

    ZT_FLOOD_MUTATE=none|auth|rate python -m deployment.r2.run_nonce_flood
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "deployment" / "r2" / "docker-compose.flood.yml"
OUTDIR = REPO / "deployment" / "r1" / "out"


def run(sha: str = "unknown", timeout_s: int = 900) -> dict:
    name = os.environ.get("ZT_FLOOD_OUT", "nonce_flood_raw.json")
    c = ["docker", "compose", "-f", str(COMPOSE)]
    env = {**os.environ, "ZT_R1_GIT_SHA": sha}

    def dc(*a, **kw):
        return subprocess.run([*c, *a], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=env, **kw)

    for f in (OUTDIR / name, OUTDIR / "nonce_flood_attacker_valid.json",
              OUTDIR / "nonce_flood_attacker_anon.json"):
        if f.exists():
            f.unlink()
    dc("down", "-v", "--remove-orphans")
    t0 = time.time()
    try:
        pk = dc("run", "--rm", "pki", timeout=timeout_s)
        if pk.returncode != 0:
            return {"error": "pki init failed", "log": (pk.stdout + pk.stderr)[-4000:]}
        # detached: the attackers finish BEFORE the gateway, and --abort-on-container-exit
        # would take the gateway down with them
        dc("up", "-d", "--no-deps", "broker", "gateway", "attacker_valid", "attacker_anon",
           timeout=timeout_s)
        cid = dc("ps", "-a", "-q", "gateway").stdout.strip()
        w = subprocess.run(["docker", "wait", cid], capture_output=True, text=True,
                           timeout=timeout_s)
        logs = dc("logs", "--no-color", "gateway", "attacker_valid", "attacker_anon")
        up = subprocess.CompletedProcess([], int((w.stdout or "1").strip() or 1),
                                         logs.stdout, logs.stderr)
    finally:
        dc("down", "-v", "--remove-orphans")
    out = {"exit_code": up.returncode, "elapsed_s": round(time.time() - t0, 1),
           "compose_tail": (up.stdout + up.stderr)[-3000:]}
    if (OUTDIR / name).exists():
        out["raw"] = json.loads((OUTDIR / name).read_text(encoding="utf-8"))
    return out


if __name__ == "__main__":
    r = run(os.environ.get("ZT_R1_GIT_SHA", "unknown"))
    raw = r.get("raw") or {}
    print(json.dumps({"exit_code": r.get("exit_code"), "pass": raw.get("pass"),
                      "checks": raw.get("checks"), "error": r.get("error") or raw.get("harness_error")},
                     indent=1))
    sys.exit(0 if r.get("exit_code") == 0 else 1)

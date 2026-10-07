"""Host-side driver for the R2 lab (used by ``verify_r2.py``; usable by hand).

    python -m deployment.r2.run_r2 main 1        # one full harness run (run id 1)
    python -m deployment.r2.run_r2 restart       # the two-process restart check

Each run gets its OWN compose project and its OWN volumes (PostgreSQL data,
SoftHSM tokens, PKI), created fresh and removed afterwards, so the runs are
independent: no state, no key, no counter carries from one to the next.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "deployment" / "r2" / "docker-compose.r2.yml"
OUT = REPO / "deployment" / "r1" / "out"


def _dc(project: str, env: dict, *args: str, timeout: int = 3600):
    return subprocess.run(["docker", "compose", "-p", project, "-f", str(COMPOSE), *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=env, timeout=timeout)


def run_main(run_id: int, sha: str = "unknown", timeout_s: int = 3600,
             extra_env: dict | None = None, command: list[str] | None = None) -> dict:
    project = f"ztiot-r2-main{run_id}"
    env = {**os.environ, "ZT_R1_GIT_SHA": sha, "ZT_R2_RUN_ID": str(run_id),
           "ZT_R2_PHASE": "main", **(extra_env or {})}
    raw = OUT / f"verify_r2_raw_{run_id}.json"
    OUT.mkdir(parents=True, exist_ok=True)
    if raw.exists():
        raw.unlink()
    _dc(project, env, "down", "-v", "--remove-orphans")
    t0 = time.time()
    try:
        pk = _dc(project, env, "run", "--rm", "pki", timeout=timeout_s)
        if pk.returncode != 0:
            return {"error": "pki init failed", "log": (pk.stdout + pk.stderr)[-4000:]}
        up = _dc(project, env, "up", "-d", "--wait", "postgres", timeout=timeout_s)
        if up.returncode != 0:
            return {"error": "postgres did not become healthy", "log": (up.stdout + up.stderr)[-3000:]}
        # --no-deps: a dependency would be STARTED AGAIN, and pki would re-run and
        # replace the CA under a token that already holds the old key
        p = _dc(project, env, "run", "--rm", "--no-deps", "gateway", *(command or []),
                timeout=timeout_s)
        pg_log = _dc(project, env, "logs", "--no-color", "postgres").stdout
    finally:
        _dc(project, env, "down", "-v", "--remove-orphans")
    out = {"exit_code": p.returncode, "elapsed_s": round(time.time() - t0, 1),
           "log_tail": (p.stdout + p.stderr)[-8000:], "postgres_log_tail": pg_log[-2000:]}
    (OUT / f"r2_run_{run_id}.log").write_text(p.stdout + "\n--- stderr ---\n" + p.stderr,
                                              encoding="utf-8")
    if raw.exists():
        out["raw"] = json.loads(raw.read_text(encoding="utf-8"))
    return out


def run_restart(sha: str = "unknown", timeout_s: int = 1800) -> dict:
    """Two separate gateway PROCESSES (two ``compose run``s) on the same PostgreSQL
    and SoftHSM token volumes."""
    project = "ztiot-r2-restart"
    env = {**os.environ, "ZT_R1_GIT_SHA": sha, "ZT_R2_RUN_ID": "restart"}
    res = {}
    for f in ("restart_a.json", "restart_b.json", "restart_state.json"):
        (OUT / f).unlink(missing_ok=True)
    _dc(project, env, "down", "-v", "--remove-orphans")
    try:
        pk = _dc(project, env, "run", "--rm", "pki", timeout=timeout_s)
        if pk.returncode != 0:
            return {"error": "pki init failed", "log": (pk.stdout + pk.stderr)[-4000:]}
        up = _dc(project, env, "up", "-d", "--wait", "postgres", timeout=timeout_s)
        if up.returncode != 0:
            return {"error": "postgres did not become healthy", "log": (up.stdout + up.stderr)[-3000:]}
        for phase in ("restart_a", "restart_b"):
            e = {**env, "ZT_R2_PHASE": phase}
            p = _dc(project, e, "run", "--rm", "--no-deps", "gateway", timeout=timeout_s)
            res[phase] = {"exit_code": p.returncode, "tail": (p.stdout + p.stderr)[-3000:]}
            f = OUT / f"{phase}.json"
            if f.exists():
                res[phase]["result"] = json.loads(f.read_text(encoding="utf-8"))
    finally:
        _dc(project, env, "down", "-v", "--remove-orphans")
    return res


if __name__ == "__main__":
    if sys.argv[1:2] == ["restart"]:
        r = run_restart()
        print(json.dumps({k: {"exit_code": v.get("exit_code"),
                              "result": v.get("result")} for k, v in r.items()},
                         indent=1, default=str))
        sys.exit(0 if all(v.get("exit_code") == 0 for v in r.values()) else 1)
    rid = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    r = run_main(rid)
    raw = r.get("raw") or {}
    print(json.dumps({"exit_code": r.get("exit_code"), "elapsed_s": r.get("elapsed_s"),
                      "failed": [k for k, v in raw.get("checks", {}).items() if not v["pass"]],
                      "n_checks": len(raw.get("checks", {})),
                      "harness_error": raw.get("harness_error")}, indent=1))
    sys.exit(0 if r.get("exit_code") == 0 else 1)

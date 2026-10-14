"""R2 FU1 (host): the emulated power-loss campaign. TIER: SW-MEASURED.

    python -m deployment.r2.run_powerloss_e2e count            (offset 0: list the ops)
    python -m deployment.r2.run_powerloss_e2e campaign [--no-recovery] [--seed N] [--n 24]

One crash point = one fresh lab: pki -> broker -> drive (shim armed, crash at the
N-th monitored op after the REVOKED path starts, then restore = the power loss)
-> broker power-cycled -> verify in a new container (production start-up incl.
recover_revocations). The op indices come from the count run, so every crash
point is a real op on the path, named in the result.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "deployment" / "r2" / "docker-compose.powerloss.yml"
OUTDIR = REPO / "deployment" / "r1" / "out" / "powerloss"


def dc(env: dict, *a: str, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", "-f", str(COMPOSE), *a], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=env,
                          timeout=timeout)


# The docker CLI itself failing (Docker Desktop restarting / swapping its plugins) is not
# a durability result: exit EX_TEMPFAIL so the batch aborts WITHOUT marking the stage done.
INFRA_RC = 75


def docker_cli_down(p: subprocess.CompletedProcess) -> bool:
    out = p.stdout + p.stderr
    return (p.returncode in (125, 127) and ("unknown shorthand flag" in out
            or "is not a docker command" in out or "Cannot connect to the Docker daemon" in out
            or "error during connect" in out))


def one(spec: dict, env: dict) -> dict:
    for kind in ("drive", "verify"):
        (OUTDIR / f"{kind}_{spec['tag']}.json").unlink(missing_ok=True)
    dc(env, "down", "-v", "--remove-orphans")
    try:
        pk = dc(env, "run", "--rm", "pki")
        if pk.returncode != 0:
            if docker_cli_down(pk):
                sys.exit(INFRA_RC)
            return {"spec": spec, "error": "pki", "log": (pk.stdout + pk.stderr)[-2000:],
                    "drive": {}, "verify": {}}
        dc(env, "up", "-d", "broker")
        time.sleep(1.5)
        dr = dc(env, "run", "--rm", "--no-deps", "gateway", "drive", json.dumps(spec))
        rb = dc(env, "restart", "-t", "0", "broker")          # the broker lost power too
        time.sleep(1.5)
        vf = dc(env, "run", "--rm", "--no-deps", "gateway", "verify", json.dumps(spec))
        blog = dc(env, "logs", "--no-color", "broker").stdout
    finally:
        dc(env, "down", "-v", "--remove-orphans")
    for p in (dr, rb, vf):
        if docker_cli_down(p):
            sys.exit(INFRA_RC)
    row = {"spec": spec, "drive_rc": dr.returncode, "restart_rc": rb.returncode,
           "verify_rc": vf.returncode, "broker_log_tail": blog[-1500:]}
    for kind, p in (("drive", dr), ("verify", vf)):
        f = OUTDIR / f"{kind}_{spec['tag']}.json"
        row[kind] = (json.loads(f.read_text()) if f.exists()
                     else {"missing": True, "tail": (p.stdout + p.stderr)[-3000:]})
    return row


def path_ops(drive: dict) -> list[dict]:
    """The monitored ops between the start of the REVOKED path and 'durable'."""
    ev = {e["event"]: e for e in drive["events"]}
    lo, hi = ev["start"]["ops"], ev["durable"]["ops"]
    ack = ev["ack"]["ops"]
    ops = []
    for ln in drive["oplog"]:
        if ln.startswith("-"):
            continue
        n, _pid, op, path = ln.split(" ", 3)
        n = int(n)
        if lo < n <= hi:
            ops.append({"n": n, "offset": n - lo, "op": op, "path": path,
                        "phase": "before_ack" if n <= ack else "after_ack"})
    return ops


def cp_upper(lost: int, n: int, conf: float = 0.95) -> float | None:
    """One-sided exact (Clopper-Pearson) upper bound on a loss rate."""
    if n == 0:
        return None
    if lost >= n:
        return 1.0
    lo, hi = lost / n, 1.0
    from math import comb

    def tail(p: float) -> float:                       # P[X <= lost | n, p]
        return sum(comb(n, k) * p ** k * (1 - p) ** (n - k) for k in range(lost + 1))
    for _ in range(200):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if tail(mid) > 1 - conf else (lo, mid)
    return round(hi, 4)


def acked_summary(rs: list[dict]) -> dict:
    """rs: per-run {crashed, acked, pass, acked_revocations, acked_revocations_lost}."""
    atc = [r for r in rs if r.get("crashed") and r.get("acked")]
    lost_pts = sum(1 for r in atc if r.get("acked_revocations_lost"))
    n_rev = sum(r.get("acked_revocations", 0) for r in atc)
    lost_rev = sum(r.get("acked_revocations_lost", 0) for r in atc)
    return {"crash_points": sum(1 for r in rs if r.get("phase") != "after_durable"),
            "crashed": sum(1 for r in rs if r.get("crashed")),
            "acked": sum(1 for r in rs if r.get("acked")),
            "acked_then_crash_points": len(atc),
            "acked_then_crash_points_lost": lost_pts,
            "acked_lost": lost_pts,
            "loss_rate_upper95_per_point": cp_upper(lost_pts, len(atc)),
            "acked_revocations_at_risk": n_rev,
            "acked_revocations_lost": lost_rev,
            "loss_rate_upper95_per_revocation": cp_upper(lost_rev, n_rev),
            "fail": sum(1 for r in rs if not r.get("pass")),
            "all_pass": all(r.get("pass") for r in rs)}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["count", "campaign"])
    ap.add_argument("--no-recovery", action="store_true")
    ap.add_argument("--seed", type=int, default=20261007)
    ap.add_argument("--n", type=int, default=40, help="crash points BEFORE the first ack")
    ap.add_argument("--n-post", type=int, default=34, help="crash points AFTER the first ack")
    ap.add_argument("--post-only", action="store_true", help="only the post-ack points")
    ap.add_argument("--label", default="")
    ap.add_argument("--sha", default=os.environ.get("ZT_R1_GIT_SHA", "unknown"))
    a = ap.parse_args(argv)
    env = {**os.environ, "ZT_R1_GIT_SHA": a.sha,
           "ZT_CRASH_NO_RECOVERY": "1" if a.no_recovery else "0"}
    OUTDIR.mkdir(parents=True, exist_ok=True)
    label = a.label or ("mut_norecovery" if a.no_recovery else "recovery_on")
    if a.mode == "count":
        row = one({"tag": f"count{('_' + a.label) if a.label else ''}", "offset": 0}, env)
        ops = path_ops(row["drive"]) if "events" in row["drive"] else None
        res = {"row": row, "path_ops": ops}
        (OUTDIR / f"count{('_' + a.label) if a.label else ''}.json").write_text(
            json.dumps(res, indent=1))
        print(json.dumps({"n_path_ops": len(ops) if ops is not None else None,
                          "ops": [f"{o['offset']:3d} {o['phase']:10s} {o['op']:10s} {o['path']}"
                                  for o in (ops or [])],
                          "verify_pass": row["verify"].get("pass"),
                          "drive_err": row["drive"].get("harness_error") or row["drive"].get("tail"),
                          "verify_err": row["verify"].get("harness_error") or row["verify"].get("tail")},
                         indent=1))
        return 0
    count = json.loads((OUTDIR / f"count{('_' + a.label) if a.label else ''}.json").read_text())
    ops = count["path_ops"]
    rng = random.Random(a.seed)
    # EVERY op on the ledger / CRL / broker-copy / token path, plus a seeded sample
    # of the sqlite (PUF registry) ops, which are 70+ near-identical journal writes
    # Before the first ack: every ledger/CRL/broker-copy/token op + a seeded sample of
    # the sqlite ops. After it (TARGET's async tail + the follow-on revocations): every
    # core op + a seeded sample of sqlite ops up to --n-post (acked-then-crash points).
    chosen = []
    for phase, n in (("before_ack", 0 if a.post_only else a.n), ("after_ack", a.n_post)):
        ph = [o for o in ops if o["phase"] == phase]
        core = [o for o in ph if not o["path"].startswith("/state/r2.db")]
        sq = [o for o in ph if o["path"].startswith("/state/r2.db")]
        if n:
            core = core[:n] if len(core) > n else core
            chosen += core + rng.sample(sq, min(len(sq), max(0, n - len(core))))
    chosen.sort(key=lambda o: o["offset"])
    specs = [{"tag": f"{label}_{o['offset']:03d}", "offset": o["offset"], "op": o} for o in chosen]
    specs.append({"tag": f"{label}_control_after_durable", "offset": 0,
                  "op": {"phase": "after_durable", "op": "none"}})
    R = {"tier": "SW-MEASURED (emulated power loss)", "seed": a.seed, "label": label,
         "no_recovery_mutation": a.no_recovery, "git_sha": a.sha,
         "n_path_ops_in_count_run": len(ops), "runs": []}
    for s in specs:
        t0 = time.time()
        row = one(s, env)
        row["elapsed_s"] = round(time.time() - t0, 1)
        v, d = row["verify"], row["drive"]
        row["summary"] = {"offset": s["offset"], "op": s["op"].get("op"),
                          "path": s["op"].get("path"), "phase": s["op"].get("phase"),
                          "crashed": d.get("crashed"), "acked": v.get("acked"),
                          "ledger_after": v.get("d_ledger_has_it_after_start"),
                          "broker_refuses": (v.get("verify") or {}).get("a_broker_refuses"),
                          "expect_revoked": v.get("expect_revoked"), "pass": v.get("pass")}
        R["runs"].append(row)
        print(json.dumps(row["summary"]), flush=True)
    rs = [r["summary"] for r in R["runs"]]
    for r, row in zip(rs, R["runs"]):
        ts = row["verify"].get("targets") or []
        r["acked_revocations"] = sum(1 for t in ts if t.get("acked"))
        r["acked_revocations_lost"] = sum(1 for t in ts if t.get("acked")
                                          and not t.get("acked_not_lost"))
    R["summary"] = acked_summary(rs)
    (OUTDIR / f"campaign_{label}.json").write_text(json.dumps(R, indent=1, default=str))
    print(json.dumps(R["summary"], indent=1))
    return 0 if R["summary"]["all_pass"] else 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

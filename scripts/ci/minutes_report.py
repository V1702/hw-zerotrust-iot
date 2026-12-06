"""Billed Actions minutes per workflow|event, the way GitHub bills: each job rounds up to whole minutes.

usage: python scripts/ci/minutes_report.py --since 2026-12-04 [--until ISO] [--branch B] [--json out.json]
Needs `gh` logged in. Measures only; changes nothing.
"""
import argparse
import json
import math
import subprocess
from datetime import datetime

REPO = "V1702/hw-zerotrust-iot"


def _t(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def job_minutes(run):
    total = 0
    for j in run["jobs"]:
        if j.get("started_at") and j.get("completed_at"):
            total += max(1, math.ceil((_t(j["completed_at"]) - _t(j["started_at"])).total_seconds() / 60))
    return total


def summarize(runs):
    out = {}
    for r in runs:
        s = out.setdefault(f"{r['workflowName']}|{r['event']}", {"runs": 0, "job_min": 0, "cancelled_job_min": 0})
        mins = job_minutes(r)
        s["runs"] += 1
        s["job_min"] += mins
        if r.get("conclusion") == "cancelled":
            s["cancelled_job_min"] += mins
    return out


def _gh(*args):
    return json.loads(subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout)


def fetch(since, until=None, branch=None, repo=REPO):
    created = f">={since}" if not until else f"{since}..{until}"
    cmd = ["run", "list", "-R", repo, "-L", "1000", "--created", created, "--json", "databaseId,workflowName,event,conclusion,headBranch,createdAt"]
    if branch:
        cmd += ["--branch", branch]
    runs = _gh(*cmd)
    for r in runs:
        r["jobs"] = _gh("api", f"repos/{repo}/actions/runs/{r['databaseId']}/jobs?per_page=100")["jobs"]
    return runs


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True)
    ap.add_argument("--until")
    ap.add_argument("--branch")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    runs = fetch(a.since, a.until, a.branch)
    s = summarize(runs)
    rounds = {}
    for r in runs:
        if r["event"] == "pull_request":
            rounds.setdefault((r["headBranch"], r["workflowName"]), 0)
            rounds[(r["headBranch"], r["workflowName"])] += 1
    rep = {"since": a.since, "total_job_min": sum(v["job_min"] for v in s.values()), "by_workflow_event": s,
           "pr_rounds": {f"{b}|{w}": n for (b, w), n in sorted(rounds.items(), key=lambda i: -i[1])}}
    print(json.dumps(rep, indent=1))
    if a.json:
        with open(a.json, "w", newline="\n") as f:
            json.dump(rep, f, indent=1)
            f.write("\n")


if __name__ == "__main__":
    main()

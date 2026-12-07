"""Reuse an earlier green CI result when a check's inputs are byte-identical (docs/CI.md, "Reuse").

A green run uploads the artifact `proof-<check>-<inputs hash>` as its LAST step, so a failed or cancelled
run never leaves one. A later run with the same hash finds it through the Actions API and skips the
heavy steps; the job still runs and shows green. Any API trouble means "no proof": the real check runs.

    python scripts/ci/proof.py lookup <check>              prints key=/hit=/run_id= for $GITHUB_OUTPUT
    python scripts/ci/proof.py record <check> --run-id N   writes .ci-proof/<check>.json (call only after success)
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import inputs_hash  # noqa: E402


def key(check, h):
    return f"proof-{check}-{h}"


def _gh_fetch(repo, name):
    return subprocess.run(["gh", "api", f"repos/{repo}/actions/artifacts?name={name}&per_page=100"], capture_output=True, text=True, check=True, timeout=60).stdout


def _gh_run(repo, run_id):
    return subprocess.run(["gh", "api", f"repos/{repo}/actions/runs/{run_id}"], capture_output=True, text=True, check=True, timeout=60).stdout


def lookup(repo, name, fetch=_gh_fetch, run_fetch=_gh_run):
    """A proof counts only if its producing run finished green and ran in this repo (not a fork), so a branch
    cannot mint one by uploading an artifact from a failed or unrelated run."""
    try:
        arts = json.loads(fetch(repo, name))["artifacts"]
    except Exception as e:  # fail open: no proof -> the real check runs
        return {"hit": False, "error": f"{type(e).__name__}: {e}"}
    for a in arts:
        if a.get("name") != name or a.get("expired"):
            continue
        wr = a.get("workflow_run") or {}
        try:
            run = json.loads(run_fetch(repo, wr["id"]))
            if run.get("conclusion") == "success" and wr.get("repository_id") == wr.get("head_repository_id") is not None:
                return {"hit": True, "run_id": wr["id"]}
        except Exception:  # unreadable producer = unproven
            continue
    return {"hit": False}


def write_proof(check, h, run_id, status, outdir=".ci-proof"):
    if status != "success":
        raise ValueError(f"refusing to record a proof for status {status!r}")
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    p = out / f"{check}.json"
    p.write_text(json.dumps({"check": check, "inputs_hash": h, "run_id": run_id, "scheme": inputs_hash.SCHEME}, indent=1) + "\n", newline="\n")
    return p


def summary_text(check, hit, h, run_id=None):
    if hit:
        return f"### {check}: reused green run {run_id}\nInputs are byte-identical (hash `{h[:12]}`), so the heavy steps were not repeated."
    return f"### {check}: ran the real check\nNo earlier green run for inputs hash `{h[:12]}`."


def _summary(text):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", newline="\n") as f:
            f.write(text + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    lk = sub.add_parser("lookup")
    lk.add_argument("check")
    lk.add_argument("--label", help="artifact label when one check has several proofs (e.g. suite-2)")
    rc = sub.add_parser("record")
    rc.add_argument("check")
    rc.add_argument("--label")
    rc.add_argument("--run-id", required=True, type=int)
    a = ap.parse_args(argv)
    h = inputs_hash.inputs_hash(a.check)
    if a.cmd == "lookup":
        r = lookup(os.environ["GITHUB_REPOSITORY"], key(a.label or a.check, h))
        if r.get("error"):
            print(f"::warning::proof lookup failed, running the real check: {r['error']}", file=sys.stderr)
        _summary(summary_text(a.label or a.check, r["hit"], h, r.get("run_id")))
        print(f"key={key(a.label or a.check, h)}\nhit={'true' if r['hit'] else 'false'}\nrun_id={r.get('run_id', '')}")
    else:
        print(write_proof(a.label or a.check, h, a.run_id, "success"))


if __name__ == "__main__":
    main()

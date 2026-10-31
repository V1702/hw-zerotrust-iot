"""Stamp validator: every output of a batch carries git_sha == HEAD and one batch_nonce.

    python -m vlsi.r3.host.validate_stamps [--data-commits-ok] FILE...

A .json file is stamped at its top level; a .jsonl file on its first record, and any record carrying a
batch_nonce must carry the batch's. Strict by default. --data-commits-ok also accepts a stamp older than HEAD
when every commit since it touched only data paths (a result cannot contain the SHA of the commit adding it).
Exit 0 only if all PASS.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DATA_PATHS = ("results/", "vlsi/reports/")


def _git(*a: str) -> str:
    return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True).stdout.strip()


def stamp_of(path: Path) -> tuple[str | None, str | None, list[str]]:
    """(git_sha, batch_nonce, problems)"""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        recs = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
        if not recs:
            return None, None, ["empty"]
        head = recs[0]
        other = {r["batch_nonce"] for r in recs if "batch_nonce" in r} - {head.get("batch_nonce")}
        return head.get("git_sha"), head.get("batch_nonce"), [f"records of another batch {sorted(other)}"] if other else []
    head = json.loads(text)
    return head.get("git_sha"), head.get("batch_nonce"), []


def check(paths: list[Path], data_commits_ok: bool = False) -> list[dict]:
    head, out, nonces = _git("rev-parse", "HEAD"), [], {}
    for p in paths:
        sha, nonce, why = stamp_of(p)
        why = list(why)
        if not sha:
            why.append("no git_sha")
        elif sha != head:
            changed = _git("diff", "--name-only", sha, "HEAD").splitlines()
            code = [c for c in changed if not c.startswith(DATA_PATHS)]
            if not data_commits_ok:
                why.append(f"git_sha {sha[:10]} != HEAD {head[:10]}")
            elif code or not changed:
                why.append(f"git_sha {sha[:10]} is stale: {len(code)} non-data paths changed since")
        if not nonce:
            why.append("no batch_nonce")
        else:
            nonces.setdefault(nonce, []).append(p)
        out.append({"file": str(p), "git_sha": sha, "batch_nonce": nonce, "problems": why})
    if len(nonces) > 1:
        for r in out:
            r["problems"].append(f"{len(nonces)} batch_nonces in one batch")
    return out


def main(argv: list[str]) -> int:
    ok_data = "--data-commits-ok" in argv
    res = check([Path(a) for a in argv if a != "--data-commits-ok"], ok_data)
    for r in res:
        print(("FAIL" if r["problems"] else "PASS"), r["file"], (r["git_sha"] or "-")[:10], r["batch_nonce"] or "-", "; ".join(r["problems"]))
    good = bool(res) and not any(r["problems"] for r in res)
    print("VALIDATOR", "PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

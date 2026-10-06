"""Append-only verify-result store (R1 close-out 2, item B4).

A verify script never overwrites evidence. Each run is written to
``results/<phase>/<sha>_<utc>.json``; ``verify_<phase>_result.json`` at the
repo root is only a COPY of the latest run, kept for existing readers.
An existing run file is never replaced: a name collision raises.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RESULTS = REPO / "results"


def head_sha(short: bool = True) -> str:
    args = ["git", "rev-parse"] + (["--short"] if short else []) + ["HEAD"]
    try:
        return subprocess.run(args, cwd=REPO, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "nogit"


def write_result(phase: str, result: dict, sha: str | None = None,
                 latest_name: str | None = None) -> Path:
    """Write *result* as a new run file and refresh the latest-copy. Returns the run file."""
    utc = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run = RESULTS / phase / f"{sha or head_sha()}_{utc}.json"
    if TREE_STATE is not None:
        result.setdefault("tree", TREE_STATE)
    run.parent.mkdir(parents=True, exist_ok=True)
    with open(run, "x", encoding="utf-8") as f:      # "x": never overwrite a run
        f.write(json.dumps(result, indent=1, default=str) + "\n")
    shutil.copyfile(run, REPO / (latest_name or f"verify_{phase}_result.json"))
    return run


#: Tracked files a verify run may find modified (R2 item 5). Their diff is not
#: code under test, but it is still recorded: the result carries its sha256.
DIRTY_ALLOWLIST = (".gitignore", "current_state.md")

#: Set by :func:`require_committed_tree`; :func:`write_result` records it.
TREE_STATE: dict | None = None


def _git(*args: str, repo: Path = REPO) -> str:
    p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {p.stderr.strip()}")
    return p.stdout


def require_committed_tree(script: str, repo: Path = REPO,
                           allow: tuple[str, ...] = DIRTY_ALLOWLIST) -> dict:
    """Refuse to run if ANY tracked file is modified (staged or not), except
    the *allow* list (R2 item 5). Prints the offending paths and exits 3.

    Returns (and stores in :data:`TREE_STATE`) the tree provenance: HEAD,
    ``git describe --always --dirty``, and for each allowlisted file that IS
    modified the sha256 of ``git diff HEAD -- <file>``.
    """
    global TREE_STATE
    name = Path(script).name
    lines = [l for l in _git("status", "--porcelain", "--untracked-files=no",
                             repo=repo).splitlines() if l.strip()]
    paths = {l[3:].split(" -> ")[-1].strip('"'): l for l in lines}
    bad = [l for p, l in paths.items() if p not in allow]
    if bad:
        print(f"{name}: REFUSED - tracked files modified (commit or stash first; "
              f"allowlisted: {', '.join(allow)}):")
        for l in bad:
            print("   ", l)
        raise SystemExit(3)
    import hashlib
    TREE_STATE = {
        "head": _git("rev-parse", "HEAD", repo=repo).strip(),
        "describe": _git("describe", "--always", "--dirty", repo=repo).strip(),
        "allowlist": list(allow),
        "allowlisted_diffs": {
            p: hashlib.sha256(_git("diff", "HEAD", "--", p, repo=repo).encode()).hexdigest()
            for p in sorted(paths)},
    }
    return TREE_STATE


def require_clean_tree(paths: list[str], script: str, repo: Path = REPO) -> None:
    """Refuse to run on a dirty tree (R2 pre-task 2).

    A verify result is evidence about a commit; if any of *paths* has
    uncommitted or untracked changes, the result would describe code that no
    commit holds. Prints the dirty paths and exits with status 3.
    """
    p = subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=repo,
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"{script}: REFUSED - git status failed: {p.stderr.strip()}")
    dirty = [l for l in p.stdout.splitlines() if l.strip()]
    if dirty:
        print(f"{script}: REFUSED - dirty tree (commit or stash first):")
        for l in dirty:
            print("   ", l)
        raise SystemExit(3)

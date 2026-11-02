"""Append-only verify-result store (R1 close-out 2, item B4).

A verify script never overwrites evidence. Each run is written to
``results/<phase>/<sha>_<utc>.json`` and NOWHERE ELSE (R2 FU-E: the old
``verify_<phase>_result.json`` copy at the repo root was a tracked file every run
modified, so a verify run dirtied the tree it was verifying). An existing run file
is never replaced: a name collision raises. The latest run is the newest file in
``results/<phase>/`` (:func:`latest`).
"""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RESULTS = REPO / "results"


def head_sha(short: bool = True) -> str:
    """HEAD, or raise (RC-R3-8: a failed git call must never name a result file)."""
    s = _head(REPO)
    return s[:7] if short else s


def write_result(phase: str, result: dict, sha: str | None = None) -> Path:
    """Write *result* as a new run file under ``results/<phase>/``. Returns it.
    Writes no other file."""
    utc = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run = RESULTS / phase / f"{sha or head_sha()}_{utc}.json"
    if TREE_STATE is not None:
        result.setdefault("tree", TREE_STATE)
    run.parent.mkdir(parents=True, exist_ok=True)
    with open(run, "x", encoding="utf-8") as f:      # "x": never overwrite a run
        f.write(json.dumps(result, indent=1, default=str) + "\n")
    return run


def latest(phase: str) -> Path | None:
    """The newest run file of *phase* (by its UTC stamp), or None."""
    runs = sorted((RESULTS / phase).glob("*_*.json"),
                  key=lambda p: p.stem.rsplit("_", 1)[-1])
    return runs[-1] if runs else None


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


def _head(repo: Path) -> str:
    """HEAD as 40 hex digits, or exit (RC-R3-8: a stamp is never empty or malformed)."""
    s = _git("rev-parse", "HEAD", repo=repo).strip()
    if len(s) != 40 or any(c not in "0123456789abcdef" for c in s):
        raise SystemExit(f"git HEAD {s!r} is not a 40-hex SHA")
    return s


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
        "head": _head(repo),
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

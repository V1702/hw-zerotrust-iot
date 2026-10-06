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
    run.parent.mkdir(parents=True, exist_ok=True)
    with open(run, "x", encoding="utf-8") as f:      # "x": never overwrite a run
        f.write(json.dumps(result, indent=1, default=str) + "\n")
    shutil.copyfile(run, REPO / (latest_name or f"verify_{phase}_result.json"))
    return run

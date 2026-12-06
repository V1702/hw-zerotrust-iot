"""nightly-formal.sh runs FORMAL_JOBS mutants at a time and keeps every per-mutant output (parallel formal, owner request 2026-12-06)."""
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

STUB = """#!/bin/bash
# stand-in docker: `run` sleeps and prints a verdict JSON on stderr; cp creates the logs file; rm is a no-op
case "$1" in
  run) m=$(printf '%s\n' "$@" | grep -o 'run_r3_formal.sh /tmp/wd [a-z0-9_]*' | awk '{print $3}')
       echo "start $m $(date +%s%N)" >> "$STUBLOG"; sleep 1.5; echo "{\\"mutation\\": \\"$m\\"}" >&2; echo "end $m $(date +%s%N)" >> "$STUBLOG" ;;
  cp) : > "${3}" ;;
  rm) : ;;
esac
"""


def run_script(tmp_path, jobs, muts):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "docker").write_text(STUB, newline="\n")
    (bindir / "docker").chmod(0o755)
    log = tmp_path / "stub.log"
    env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "STUBLOG": str(log)}
    if jobs is not None:
        env["FORMAL_JOBS"] = str(jobs)
    out = tmp_path / "out"
    t0 = time.time()
    subprocess.run([BASH, str(ROOT / "scripts/ci/nightly-formal.sh"), str(out), *muts], env=env, check=True, capture_output=True, cwd=ROOT)
    return out, log, time.time() - t0


def max_concurrency(log):
    ev = sorted((int(t), 1 if k == "start" else -1) for k, _, t in (l.split() for l in log.read_text().splitlines()))
    cur = peak = 0
    for _, d in sorted(ev, key=lambda e: (e[0], e[1])):
        cur += d
        peak = max(peak, cur)
    return peak


MUTS = ["none", "m1", "m2", "m3"]


def test_default_is_sequential(tmp_path):
    out, log, _ = run_script(tmp_path, None, MUTS)
    assert max_concurrency(log) == 1 and sorted(p.stem for p in out.glob("*.secs")) == sorted(MUTS)


def test_two_jobs_overlap_but_never_exceed_two(tmp_path):
    out, log, secs = run_script(tmp_path, 2, MUTS)
    assert max_concurrency(log) == 2
    assert secs < 5.0  # 4 x 1.5 s sequential would be 6 s plus overhead


def test_every_mutant_keeps_its_own_verdict_file(tmp_path):
    out, _, _ = run_script(tmp_path, 2, MUTS)
    for m in MUTS:
        assert f'"mutation": "{m}"' in (out / f"{m}.json").read_text()
        assert (out / f"{m}.secs").read_text().strip().isdigit()

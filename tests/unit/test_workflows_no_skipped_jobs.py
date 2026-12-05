"""Owner rule 2026-12-06: no workflow job may show as "skipped" on a PR.

A job-level `if:` is the only way a job is skipped, so none is allowed. Failures show as red checks
(and GitHub's own email), not through extra alarm jobs. Step-level `if:` (deeper indent) is fine.
"""
import re
from pathlib import Path

WORKFLOWS = sorted((Path(__file__).resolve().parents[2] / ".github/workflows").glob("*.yml"))


def test_workflows_exist():
    assert WORKFLOWS


def test_no_job_level_if():
    bad = [f"{wf.name}:{n}" for wf in WORKFLOWS
           for n, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1)
           if re.match(r"^    if:", line)]
    assert not bad, f"job-level `if:` makes a job show as skipped: {bad}"

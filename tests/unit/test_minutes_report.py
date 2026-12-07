"""Billed-minute accounting used to prove the CI minutes reduction (plan Task 1)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "ci"))
import minutes_report as m  # noqa: E402


def job(start, end, conclusion="success"):
    return {"started_at": start, "completed_at": end, "conclusion": conclusion}


def run(workflow, event, conclusion, jobs):
    return {"workflowName": workflow, "event": event, "conclusion": conclusion, "jobs": jobs}


def test_each_job_rounds_up_to_whole_minute():
    assert m.job_minutes(run("ci", "pull_request", "success", [job("2026-12-06T00:00:00Z", "2026-12-06T00:01:01Z")])) == 2


def test_run_sums_per_job_rounded_minutes():
    jobs = [job("2026-12-06T00:00:00Z", "2026-12-06T00:00:30Z"), job("2026-12-06T00:00:00Z", "2026-12-06T00:05:00Z"), job("2026-12-06T00:00:00Z", "2026-12-06T00:02:10Z")]
    assert m.job_minutes(run("ci", "pull_request", "success", jobs)) == 1 + 5 + 3


def test_skipped_job_without_timestamps_costs_nothing():
    assert m.job_minutes(run("ci", "pull_request", "success", [{"started_at": None, "completed_at": None, "conclusion": "skipped"}])) == 0


def test_summarize_groups_and_counts_cancelled_separately():
    runs = [
        run("ci", "pull_request", "success", [job("2026-12-06T00:00:00Z", "2026-12-06T00:03:00Z")]),
        run("ci", "pull_request", "cancelled", [job("2026-12-06T00:00:00Z", "2026-12-06T00:02:00Z", "cancelled")]),
    ]
    s = m.summarize(runs)
    assert s["ci|pull_request"] == {"runs": 2, "job_min": 5, "cancelled_job_min": 2}


def test_summarize_empty():
    assert m.summarize([]) == {}

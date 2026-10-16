"""R3 quiet-host report: an event is flagged iff a > 25 % CPU second overlaps its span."""
from deployment.r3.quiet_report import _t, flagged, r2_line

CPU = [{"t": _t("2026-10-17T10:00:01.0000000Z"), "cpu": 3.0, "forbidden": ""},
       {"t": _t("2026-10-17T10:00:02.0000000Z"), "cpu": 40.0, "forbidden": ""},   # (1 s, 2 s]
       {"t": _t("2026-10-17T10:00:03.0000000Z"), "cpu": 4.0, "forbidden": ""}]


def test_event_in_the_hot_second_is_flagged_and_a_cold_one_is_not():
    assert flagged({"utc": "2026-10-17T10:00:01.500000+00:00", "total_ms": 50}, CPU)
    assert not flagged({"utc": "2026-10-17T10:00:02.900000+00:00", "total_ms": 50}, CPU)
    # a long event that starts in the hot second is flagged too
    assert flagged({"utc": "2026-10-17T10:00:02.300000+00:00", "total_ms": 600}, CPU)


def test_r2_cross_run_checks_do_not_fail_a_single_run_but_the_schr_gate_does():
    d = {"failed_checks": ["runs_independent_all_pass"],
         "latency_table": [{"schr_verify_ms": {"p99": 6.8}}]}
    assert r2_line(d)["gate_pass"]
    d["latency_table"][0]["schr_verify_ms"]["p99"] = 25.0
    assert not r2_line(d)["gate_pass"]

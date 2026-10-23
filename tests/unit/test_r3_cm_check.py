"""A-R3-3: the CM-on acceptance is pre-registered (config/r3_cm_check.json). Its numbers are the
user's (2026-10-23) and must not drift; the hold criterion is wired into the hw alarm stage."""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CFG = json.loads((REPO / "config" / "r3_cm_check.json").read_text())


def test_acceptance_numbers_are_the_pre_registered_ones():
    acc = CFG["acceptance"]
    assert acc["median_shift_max_counts"] == 3
    assert acc["mad_ratio_max"] == 2.0
    assert CFG["procedure"]["ops_per_mode_min"] == 10000
    assert CFG["degraded_hold"]["hold_ops"] == 1_000_000
    assert "do NOT tune" in acc["on_fail"]


def test_rule_v2_is_not_changed_by_the_check():
    assert "UNCHANGED" in CFG["rule"]


def test_hold_is_used_by_the_hw_alarm_stage():
    src = (REPO / "vlsi" / "r3" / "host" / "hw_stages.py").read_text()
    assert "r3_cm_check.json" in src and "hold_ops" in src

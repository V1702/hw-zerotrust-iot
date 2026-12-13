"""benign_24h: the L-09 24 h benign gate (checkpointed 1 h segments, false-ALARM minutes) and its OC (C-09, #30).
Both sides of every bound, each refusal with its guard off, and the OC decided on the worse of binomial and bootstrap."""
import json
from pathlib import Path

import numpy as np
import pytest

from vlsi.r3.host import benign_24h as B
from vlsi.r3.host import oc_common as O

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture()
def cfg():
    return B.load_config()


def _segs(cfg, alarms=(), covered=None, resumed=True, n_seg=None):
    """24 segments of 60 minutes. alarms: global minute indices carrying an ALARM. covered: minutes kept per segment."""
    n_seg = cfg["segments"] if n_seg is None else n_seg
    sm = cfg["segment_min"]
    out = []
    for s in range(n_seg):
        keep = sm if covered is None else covered
        out.append({"segment": s, "resumed_from_checkpoint": True if s else resumed,
                    "minutes": [1 if s * sm + m in alarms else 0 for m in range(keep)]})
    return out


def test_k7_pass_k8_fail_at_1440(cfg):                                              # Review Focus 5
    assert B.judge_benign(_segs(cfg, alarms=set(range(7))), cfg)["verdict"] == "PASS"
    out = B.judge_benign(_segs(cfg, alarms=set(range(8))), cfg)
    assert out["verdict"] == "FAIL" and out["k"] == 8 and out["n"] == 1440 and out["k_max"] == 7


def test_zero_alarms_passes_and_reports_bound(cfg):
    out = B.judge_benign(_segs(cfg), cfg)
    assert out["verdict"] == "PASS" and out["k"] == 0 and out["cp95_upper"] < 0.01


def test_n_below_368_cannot_pass(cfg):
    out = B.judge_benign(_segs(cfg, n_seg=5), cfg)                                  # 300 clean minutes
    assert out["verdict"] == "FAIL" and out["k_max"] == -1


def test_fewer_segments_than_registered_fails_even_if_clean(cfg):                    # Review Focus 1
    out = B.judge_benign(_segs(cfg, n_seg=12), cfg)                                 # 720 clean minutes would pass the bound alone
    assert out["verdict"] == "FAIL" and "segments" in out["reason"]


def test_low_coverage_segment_inconclusive(cfg):
    segs = _segs(cfg)
    segs[3]["minutes"] = segs[3]["minutes"][:53]                                    # 53 of 60 minutes = 0.883 < 0.9
    out = B.judge_benign(segs, cfg)
    assert out["verdict"] == "INCONCLUSIVE" and out["low_coverage_segments"] == [3]
    segs[3]["minutes"] = segs[3]["minutes"] + [0] * 1                               # 54 of 60 = 0.9, the bar is inclusive
    assert B.judge_benign(segs, cfg)["verdict"] == "PASS"


def test_restart_from_zero_fails(cfg):
    segs = _segs(cfg)
    segs[9]["resumed_from_checkpoint"] = False
    out = B.judge_benign(segs, cfg)
    assert out["verdict"] == "FAIL" and out["restarted_segments"] == [9]


def test_malformed_minute_is_a_failure_not_a_skip(cfg):
    segs = _segs(cfg)
    segs[0]["minutes"][5] = None
    assert B.judge_benign(segs, cfg)["verdict"] == "FAIL"
    segs = _segs(cfg)
    segs[0]["minutes"][5] = 2
    assert B.judge_benign(segs, cfg)["verdict"] == "FAIL"


def test_every_event_listed(cfg):
    out = B.judge_benign(_segs(cfg, alarms={70, 71, 500}), cfg)
    assert len(out["events"]) == 3
    assert [(e["segment"], e["minute"]) for e in out["events"]] == [(1, 10), (1, 11), (8, 20)]
    assert out["events"][0]["global_minute"] == 70


def test_flags_and_events_from_segments(cfg):
    flags, events = B.minutes_from_segments(_segs(cfg, alarms={3}), cfg)
    assert flags.sum() == 1 and flags.size == 1440 and events[0]["global_minute"] == 3


@pytest.mark.parametrize("guard,mutate,expect", [
    ("_restart_ok", lambda s: s[9].__setitem__("resumed_from_checkpoint", False), "FAIL"),
    ("_complete_ok", lambda s: s.pop(), "FAIL"),
])
def test_protocol_guards_off_mutation(monkeypatch, cfg, guard, mutate, expect):
    segs = _segs(cfg)
    mutate(segs)
    assert B.judge_benign(segs, cfg)["verdict"] == expect
    monkeypatch.setattr(B, guard, lambda *a, **k: True)                             # only this guard is off
    assert B.judge_benign(segs, cfg)["verdict"] == "PASS"


def test_coverage_guard_off_mutation(monkeypatch, cfg):
    segs = _segs(cfg)
    segs[3]["minutes"] = segs[3]["minutes"][:40]
    assert B.judge_benign(segs, cfg)["verdict"] == "INCONCLUSIVE"
    monkeypatch.setattr(B, "_coverage_ok", lambda *a, **k: True)
    assert B.judge_benign(segs, cfg)["verdict"] == "PASS"


def test_bound_guard_off_mutation(monkeypatch, cfg):
    segs = _segs(cfg, alarms=set(range(14)))                                         # 14/1440 = 0.0097 raw, CP95 upper 0.0163
    assert B.judge_benign(segs, cfg)["verdict"] == "FAIL"
    monkeypatch.setattr(B, "cp", lambda x, n: (x / n, x / n))
    assert B.judge_benign(segs, cfg)["verdict"] == "PASS"                            # the exact bound is what refuses it


def test_load_config_refuses_pending_and_wrong_version(tmp_path, cfg):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(dict(cfg, bitstream_sha256="PENDING-L-06")), encoding="utf-8")
    with pytest.raises(B.BenignConfigError):
        B.load_config(p)
    p.write_text(json.dumps({k: v for k, v in cfg.items() if k != "p_bar"}), encoding="utf-8")
    with pytest.raises(B.BenignConfigError):
        B.load_config(p)


def test_committed_config_is_draft_and_pinned(cfg):
    assert cfg["status"] == "DRAFT" and cfg["segments"] * cfg["segment_min"] == 1440
    assert cfg["bitstream_sha256"] == "90aae4d388bdf94a74f020ad53a829c7c29cbd5316b004e05a4c6d5c1fe59c4a"


def test_benign_oc_values(cfg):
    o = B.benign_oc(cfg, cluster_len=1, rng=np.random.default_rng(20261207), n_sim=4000)
    b = o["binomial"]
    assert b["n"] == 1440 and b["k_max"] == 7
    assert b["p_pass_min"] >= 0.99 and b["p_pass_null"] <= 0.05
    assert o["bootstrap"]["p_pass_min"] >= 0.90 and o["bootstrap"]["p_pass_null"] <= 0.06 and o["runnable"] is True


def test_runnable_uses_worse_of_binomial_and_bootstrap(cfg):                         # Review Focus 4
    o = B.benign_oc(cfg, cluster_len=10, rng=np.random.default_rng(20261207), n_sim=4000)
    assert O.runnable(o["binomial"]["p_pass_min"], o["binomial"]["p_pass_null"])    # the independent-minute figure alone would say yes
    assert o["bootstrap"]["p_pass_null"] > o["binomial"]["p_pass_null"]
    assert o["runnable"] is False
    assert o["decided_on"] == {"p_pass_min": min(o["binomial"]["p_pass_min"], o["bootstrap"]["p_pass_min"]),
                               "p_pass_null": max(o["binomial"]["p_pass_null"], o["bootstrap"]["p_pass_null"])}


# ------------------------------------------------------------------ review of PR 106
def test_duplicated_segment_zero_is_not_24_hours(cfg):
    segs = [dict(_segs(cfg)[0]) for _ in range(cfg["segments"])]
    out = B.judge_benign(segs, cfg)
    assert out["verdict"] == "FAIL" and "distinct" in out["reason"]
    assert B.judge_benign(_segs(cfg), cfg)["verdict"] == "PASS"                                  # accepts-good


def test_segments_must_be_ordered_and_numbered(cfg):
    segs = _segs(cfg)
    assert B.judge_benign(list(reversed(segs)), cfg)["verdict"] == "FAIL"                        # out of order
    anon = [{k: v for k, v in s.items() if k != "segment"} for s in segs]
    assert B.judge_benign(anon, cfg)["verdict"] == "FAIL"                                        # no segment id
    skipped = [dict(s, segment=s["segment"] + (s["segment"] > 5)) for s in segs]
    assert B.judge_benign(skipped, cfg)["verdict"] == "FAIL"                                     # a gap in the ids


def test_malformed_segment_id_with_an_alarm_fails_cleanly(cfg):
    segs = _segs(cfg, alarms={70})
    segs[1]["segment"] = "1"                                                  # an alarm in a segment whose id is a string
    out = B.judge_benign(segs, cfg)
    assert out["verdict"] == "FAIL" and "segment" in out["reason"]
    for bad in (None, True, 1.0):
        segs = _segs(cfg, alarms={70})
        segs[1]["segment"] = bad
        assert B.judge_benign(segs, cfg)["verdict"] == "FAIL"

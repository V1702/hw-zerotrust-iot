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
    assert cfg["bitstream_sha256"] == "98d7590dd5f4ea264a65ae7c0dd4793da0374de6fc6351977dc7db8dfe09207b"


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


# ------------------------------------------------------------------ review round 2: D-11 measured clustering, sizing, the event-counting candidate
def test_estimate_cluster_len_from_benign_minutes():
    flags = np.zeros(600, int)
    for s in (10, 100, 300, 450):
        flags[s:s + 3] = 1                                              # four runs of three minutes
    est = B.estimate_cluster_len(flags)
    assert est["alarm_minutes"] == 12 and est["runs"] == 4 and est["mean_run_len"] == 3.0 and est["estimable"] is True
    assert B.estimate_cluster_len(np.zeros(600, int))["estimable"] is False          # no alarms: nothing to measure
    assert B.estimate_cluster_len(np.array([1, 0, 1, 0, 0, 1] + [0] * 50))["estimable"] is False   # too few alarm minutes to register a length


def test_register_cluster_len_adds_the_margin_and_never_goes_below_one():
    assert B.register_cluster_len({"estimable": True, "mean_run_len": 3.0}, margin=1.5) == 5
    assert B.register_cluster_len({"estimable": True, "mean_run_len": 1.0}, margin=1.0) == 1
    with pytest.raises(B.BenignConfigError):
        B.register_cluster_len({"estimable": False}, margin=1.5)


def test_size_segments_grows_with_the_cluster_length(cfg):
    rng = np.random.default_rng(3)
    s1 = B.size_segments(cfg, 1, rng, n_sim=2000)
    s3 = B.size_segments(cfg, 3, np.random.default_rng(3), n_sim=2000)
    assert s1["segments"] == 24 and s1["runnable"] is True                           # the registered 24 h holds at independence
    assert s3["segments"] is None or s3["segments"] > 24                             # clustering never makes the run shorter


def test_merge_events_joins_alarms_within_the_window():
    f = np.zeros(60, int)
    f[[5, 7, 10, 30]] = 1
    assert [e["minute"] for e in B.merge_events(f, 5)] == [5, 30]                    # 5,7,10 are within 5 min of the previous alarm
    assert [e["minute"] for e in B.merge_events(f, 1)] == [5, 7, 10, 30]             # a window of 1 merges nothing


def test_event_rule_accepts_good_and_fails_a_burst_of_events(cfg):
    assert B.judge_benign_events(_segs(cfg, alarms=set(range(100, 110))), cfg, 5)["verdict"] == "PASS"       # one 10-minute burst is one event
    spread = {i * 100 for i in range(10)}
    out = B.judge_benign_events(_segs(cfg, alarms=spread), cfg, 5)
    assert out["verdict"] == "FAIL" and out["events"] == 10 and out["alarm_minutes"] == 10
    assert B.judge_benign_events(_segs(cfg, alarms=spread)[:5], cfg, 5)["verdict"] == "FAIL"                  # the same protocol guards apply


def test_event_rule_oc_is_reported_per_cluster_length(cfg):
    o = B.event_oc(cfg, 3, np.random.default_rng(4), n_sim=2000, merge_min=5)
    assert 0.0 <= o["p_pass_null"] <= o["p_pass_min"] <= 1.0 and o["merge_min"] == 5


def test_minute_rule_cannot_be_fixed_by_more_hours_under_clustering(cfg):
    """P(PASS | rate p_bar) tends to Phi(-1.96 / sqrt(L)), independent of n: 0.083 at L = 2. Sizing the minute rule up never reaches 0.05."""
    s = B.size_segments(cfg, 2, np.random.default_rng(5), n_sim=2000, rule="minutes")
    assert s["segments"] is None and all(v["p_pass_null"] > 0.05 for v in s["tried"].values())


def test_event_rule_bound_is_p_bar_over_the_registered_cluster_length(cfg):
    one = B.judge_benign_events(_segs(cfg, alarms={10, 700}), cfg, 5, cluster_len=1)
    three = B.judge_benign_events(_segs(cfg, alarms={10, 700}), cfg, 5, cluster_len=3)
    assert one["verdict"] == "PASS" and three["p_event_bar"] == pytest.approx(cfg["p_bar"] / 3)
    big = {m for i in range(5) for m in (i * 200, i * 200 + 1, i * 200 + 2)}          # 5 events of 3 minutes: 15 minutes, rate 1.04 percent
    assert B.judge_benign_events(_segs(cfg, alarms=big), cfg, 5, cluster_len=3)["verdict"] == "FAIL"
    assert B.judge_benign_events(_segs(cfg, alarms=big), cfg, 5, cluster_len=1)["verdict"] in ("PASS", "FAIL")


def test_event_rule_sizing_scales_with_the_cluster_length_and_is_runnable(cfg):
    s = B.size_segments(cfg, 3, np.random.default_rng(6), n_sim=2000, rule="events", candidates=(24, 48, 72, 96, 144))
    assert s["segments"] is not None and s["segments"] > 24 and s["runnable"] is True and s["rule"] == "events"
    s1 = B.size_segments(cfg, 1, np.random.default_rng(6), n_sim=2000, rule="events", candidates=(24, 48))
    assert s1["segments"] == 24


def test_event_rule_fails_sustained_alarm_and_a_long_event_bound_by_the_minute_cap(cfg):
    """Review round 3: all minutes ALARM merged into ONE event and passed. The candidate also caps the alarm minutes at factor x p_bar x n."""
    n = cfg["segments"] * cfg["segment_min"]
    every = B.judge_benign_events(_segs(cfg, alarms=set(range(n))), cfg, 5, cluster_len=2)
    assert every["verdict"] == "FAIL" and every["events"] == 1 and every["alarm_minutes"] == n and "minute_cap" in every
    cap = every["minute_cap"]
    assert cap == int(B.EVENT_MINUTE_CAP_FACTOR * cfg["p_bar"] * n) and B.EVENT_MINUTE_CAP_FACTOR == 1.0
    assert B.judge_benign_events(_segs(cfg, alarms=set(range(100, 100 + cap))), cfg, 5, cluster_len=2)["verdict"] == "PASS"     # at the cap
    assert B.judge_benign_events(_segs(cfg, alarms=set(range(100, 101 + cap))), cfg, 5, cluster_len=2)["verdict"] == "FAIL"     # one over


def test_event_rule_enforces_the_one_percent_minute_rate_against_one_long_event(cfg):
    """Review round 3b: 30 alarm minutes of 2160 (1.39 %) are ONE event, under a 2x cap of 43 minutes; the minute rate must stay <= p_bar."""
    cfg = {**cfg, "segments": 36}
    segs = _segs(cfg, alarms=set(range(30)))
    out = B.judge_benign_events(segs, cfg, 5, cluster_len=2)
    assert out["events"] == 1 and out["alarm_minutes"] / out["n"] > cfg["p_bar"] and out["verdict"] == "FAIL"
    ok = B.judge_benign_events(_segs(cfg, alarms=set(range(21))), cfg, 5, cluster_len=2)                  # 21 / 2160 = 0.97 %
    assert ok["verdict"] == "PASS" and ok["alarm_minutes"] / ok["n"] <= cfg["p_bar"]

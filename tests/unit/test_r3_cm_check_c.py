"""cm_check_c: the harness never loses collected data (injected timeout, dry run), the margin-run
counter, and the power simulator's two directions (accept-good / refuse-bad)."""
import json

import numpy as np
import pytest

from vlsi.r3.host import cm_check_c as C


class FakeBoard:
    """A dry-run board: counters advance per poll; wait_state times out on block `fail_at`."""

    def __init__(self, fail_at: int):
        self.fail_at, self.blocks, self.state, self.ops = fail_at, 0, "TRUSTED", 0
        self.wl = False

    def ctl(self, typ, arg=b""):
        self.state = "DEGRADED" if arg[:1] == b"\x01" else "TRUSTED"
        return {"status": 0, "ack_mac_ok": True}

    def wait_state(self, name, timeout_s=2.0):
        if self.blocks == self.fail_at:
            raise TimeoutError(f"injected: {name} not reached")
        self.blocks += 1
        return self.status()

    def status(self):
        if self.wl:
            self.ops += 1000
        s = self.state
        return type("St", (), {"state": s, "cm": s == "DEGRADED", "raw": 0})()

    def set_workload(self, on, stim=False):
        self.wl = on

    def rd(self, a):
        return {0x24: self.ops, 0xE4: 0, 0xE0: 0, 0x28: self.ops, 0x2C: 0, 0x08: 0x4, 0xEC: 1, 0xF8: 0}.get(a, 0)

    def events(self, seen):
        return 0, []


def test_injected_timeout_keeps_every_block_and_saves_state(tmp_path):
    rec = C.Recorder(tmp_path / "run.jsonl")
    b = FakeBoard(fail_at=2)
    with pytest.raises(TimeoutError):
        C.run_blocks(b, rec, {"blocks_per_mode": 20, "block_s": 0.01})
    r = rec.records()
    assert [x["kind"] for x in r] == ["block", "block", "abort"]
    assert [x["block"] for x in r[:2]] == [0, 1] and r[0]["ops"] > 0 and r[1]["cm"] is True
    ab = r[2]
    assert "injected" in ab["error"] and ab["after_blocks"] == 2
    assert {"ops", "released", "alarm_cnt", "margin_cnt", "status", "ev_cnt", "events"} <= ab["snapshot"].keys()
    # every line is a complete JSON record on disk (appended + fsynced as it went)
    assert all(json.loads(l) for l in (tmp_path / "run.jsonl").read_text().splitlines())


def test_a_clean_dry_run_completes_and_evaluates(tmp_path):
    rec = C.Recorder(tmp_path / "ok.jsonl")
    blocks = C.run_blocks(FakeBoard(fail_at=-1), rec, {"blocks_per_mode": 2, "block_s": 0.01})
    assert len(blocks) == 4 and [x["kind"] for x in rec.records()] == ["block"] * 4
    ev = C.evaluate_benign(blocks, {"off": 0, "on": 0}, {"blocks_per_mode": 2, "ops_per_mode_min": 1})
    assert ev["pass"] and ev["margin"] == {"off": 0, "on": 0}
    bad = [dict(x) for x in blocks]
    bad[2]["landed"] = "DEGRADED"                     # a VERDICT TRUSTED that did not land
    assert not C.evaluate_benign(bad, {"off": 0, "on": 0}, {"blocks_per_mode": 2, "ops_per_mode_min": 1})["pass"]


def test_margin_runs_count_q_consecutive_and_respect_resets():
    assert C._runs_q(np.array([3, 4, 5]), None) == 1
    assert C._runs_q(np.array([3, 4, 6, 7]), None) == 0
    assert C._runs_q(np.array([1, 2, 3, 4, 9, 10, 11]), None) == 2
    assert C._runs_q(np.array([3, 4, 5]), np.array([5])) == 0     # a mode switch between 4 and 5


def test_power_simulator_accepts_good_and_refuses_bad():
    good = {"p_margin_window": 1e-4, "p_alarm_window": 0.0, "k_max": 0}
    bad = {"p_margin_window": 0.5, "p_alarm_window": 0.05, "k_max": 0}
    nw = {"off": 20000, "on": 2000}
    assert C.simulate({"off": good, "on": good}, nw, 20, 200, 1)["p_pass"] >= 0.95
    assert C.simulate({"off": good, "on": bad}, nw, 20, 200, 2)["p_pass"] <= 0.05
    assert C.k_max(1e-11, 10**6) == 0 and C.k_max(1e-3, 10**4) >= 10


def _ops(shift: float, n: int, sd: float = 6.0, seed: int = 5):
    r = np.random.default_rng(seed)
    return 4630.0 + shift + r.normal(0, sd, n), list(r.integers(3, 41, n))


def test_direct_estimation_accepts_centred_and_refuses_shift_or_wide_ci():
    b0, ts = _ops(0.1, 40000)
    good = C.direct_decide(b0, ts, 4630.0)
    assert good["pass"] and good["half_width"] <= 0.15 and len(good["residual_by_t_bin_reported"]) == 5
    b0, ts = _ops(0.8, 40000)
    assert not C.direct_decide(b0, ts, 4630.0)["residual_ok"]          # residual over 0.5 counts
    b0, ts = _ops(0.0, 2000)
    few = C.direct_decide(b0, ts, 4630.0)
    assert not few["half_width_ok"] and not few["pass"]               # too few ops: never a wider bound


def test_power_check_requires_substitute_evidence_for_non_discriminable_variants():
    cfg = json.loads(C.CFG_PATH.read_text())
    cal = cfg["power_check"]["stand_in_calibration"]
    pc = C.power_check(cal, cfg, n_runs=200)
    assert pc["discriminable"]["old_rule"] and not pc["discriminable"]["no_c_on"]
    assert pc["met"]                                                   # substitutes are named in the config
    cfg["power_check"]["substitute_evidence"] = {}
    assert not C.power_check(cal, cfg, n_runs=200)["met"]

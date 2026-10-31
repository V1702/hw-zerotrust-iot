"""cm_check_d: T from the ring's cycle stamps + its mutation controls, the direct-estimation gates, the
power check's two directions, the paused benign block (no read while ops run), and the saved-on-failure path."""
import json
import random
from pathlib import Path

import numpy as np
import pytest

from vlsi.r3.host import cm_check_c as C
from vlsi.r3.host import cm_check_d as D
from vlsi.r3.host import r3_ref

REPO = Path(__file__).resolve().parents[2]
CFG = json.loads((REPO / "config" / "r3_cm_check_d.json").read_text())
G = 9


def window(rng, cm=True, cyc0=1000, n=64, b0=4620, g=G):
    ts = [rng.randrange(0, 43) if cm else 0 for _ in range(n)]
    cyc, c = [], cyc0
    for t in ts:
        c += (14 + t) * 8 + 6 + g + rng.choice((-1, 0, 1))
        cyc.append(c)
    return {"seq0": 0, "cyc": cyc, "b0": [b0] * n, "dev": [0] * n, "t_last": ts[-1], "ok": [True] * n,
            "both": 0, "margin_q": 0}, ts


def test_t_recovered_from_cycle_stamps_with_jitter():
    rng = random.Random(1)
    pairs = [window(rng) for _ in range(30)]
    r = D.ops_of([p[0] for p in pairs], True, 2)
    assert r["g"] in range(G - 1, G + 2) and r["anchor_match"] == 1.0 and r["t_bad"] == 0
    assert len(r["ops"]) == 30 * 61                 # record 0 + the last 2 dropped
    want = [t for _, ts in pairs for t in ts[1:62]]
    assert [o["t"] for o in r["ops"]] == want


def test_mutation_wrong_anchor_is_caught():
    """A window whose R_FUC is unrelated to its last op fails the anchor; g absorbs nothing of that."""
    rng = random.Random(2)
    w = [window(rng)[0] for _ in range(30)]
    good = D.ops_of(w, True, 2)["anchor_match"]
    bad = D.ops_of([x | {"t_last": (x["t_last"] + rng.randrange(1, 40)) % 43} for x in w], True, 2)["anchor_match"]
    assert good >= D.ANCHOR_MIN and bad < D.ANCHOR_MIN


def test_mutation_period_per_round_breaks_the_anchor():
    """The derivation's 8 clks per round is checked by the anchor: real rounds of 7 clks fail it."""
    rng = random.Random(3)
    w = []
    for _ in range(30):
        x, ts = window(rng)
        x["cyc"] = np.cumsum([1000] + [(14 + t) * 7 + 6 + G for t in ts[1:]]).tolist()
        w.append(x)
    assert D.ops_of(w, True, 2)["anchor_match"] < D.ANCHOR_MIN


def test_bad_ops_are_excluded_and_counted():
    rng = random.Random(4)
    w, _ = window(rng)
    w["ok"][5] = False
    r = D.ops_of([w], True, 2)
    assert r["bad"] == 1 and len(r["ops"]) == 60


def test_cm_off_has_t_zero_and_no_anchor():
    w, _ = window(random.Random(5), cm=False)
    r = D.ops_of([w], False, 2)
    assert {o["t"] for o in r["ops"]} == {0} and r["anchor_match"] is None


def _d(resid, half):
    return {"residual": resid, "ci": [resid - half, resid + half], "half_width": half,
            "residual_ok": abs(resid) <= D.RESID_MAX, "half_width_ok": half <= D.HALF_MAX}


@pytest.mark.parametrize("resid,half,ok", [
    (0.1, 0.1, True), (-0.45, 0.14, True),
    (0.51, 0.05, False),                     # the residual gate alone
    (0.2, 0.16, False),                      # the half-width gate alone
    (0.49, 0.14, False),                     # the upper-bound gate alone: this closes the check C caveat
    (-0.49, 0.14, False)])
def test_direct_gates(resid, half, ok):
    assert D.direct_final(_d(resid, half))["pass"] is ok


def test_check_c_direct_result_would_fail_the_new_bound():
    """Check C's direct estimate: residual +0.485, CI [+0.340, +0.626], half-width 0.143."""
    d = D.direct_final({"residual": 0.485, "ci": [0.340, 0.626], "half_width": 0.143,
                        "residual_ok": True, "half_width_ok": True})
    assert not d["pass"] and d["ci_upper_abs"] == 0.626


def test_power_needs_pooling_and_refuses_the_single_op_design():
    pc = D.power_check(CFG["power_check"]["stand_in_calibration"], CFG)
    assert pc["met"] and pc["p_correct_passes"] >= 0.95
    assert pc["direct"]["single_boot_each_side"]["p_pass"] < 0.6   # why the capture is multi-boot
    assert pc["old_rule"]["p_pass"] <= 0.05
    assert all(v["p_pass"] <= 0.05 for v in pc["single_op_c_on"].values())
    assert pc["not_discriminable_substitutes"].keys() == {"no_c_on", "carry_over"}
    assert all(pc["not_discriminable_substitutes"].values())


def test_power_mutation_a_larger_boot_sd_is_not_met():
    cfg = json.loads(json.dumps(CFG))
    cfg["power_check"]["direct_estimation"]["boot_sd_counts"] = 2.0
    assert not D.power_check(cfg["power_check"]["stand_in_calibration"], cfg)["met"]


def test_config_boot_sd_reproduces_from_the_phase_a_record():
    p = REPO / "vlsi/reports/r3_regime_char_6698a72d47d453be_20261029T073112Z.jsonl"
    means = [np.mean(r["b0"]) for r in map(json.loads, p.read_text().splitlines())
             if r["kind"] == "block" and r.get("cell") == "Dp" and isinstance(r["round"], int)]
    assert len(means) == 12
    assert np.std(means, ddof=1) == pytest.approx(CFG["power_check"]["direct_estimation"]["boot_sd_counts"], abs=1e-3)


def test_hits_predicted_is_bit_exact_and_sees_a_shift():
    cal = r3_ref.Calib(4622, 1, 12, 16, 4, 3, 325, 584, round(4620.0 * 256))
    rng = np.random.default_rng(1)
    centred = [[{"b0": int(v), "t": 21} for v in rng.normal(4620, 5.8, 61).round()] for _ in range(100)]
    shifted = [[{"b0": int(v), "t": 21} for v in rng.normal(4629.5, 5.8, 61).round()] for _ in range(100)]
    a, b = D.hits_predicted(centred, cal), D.hits_predicted(shifted, cal)
    assert a["block_hits"] == 0 and b["block_hit_rate"] > 0.3
    assert a["blocks"] > 4000


def test_drift_slope_and_mutation():
    refs = [{"t_s": i * 600.0, "mean": 4620 + 0.5 * i * 600 / 3600, "boot": i} for i in range(12)]
    d = D.drift_fit(refs)
    assert d["per_hour"] == pytest.approx(0.5) and d["ci95_per_hour"][0] <= 0.5 <= d["ci95_per_hour"][1]
    flat = D.drift_fit([r | {"mean": 4620.0} for r in refs])
    assert flat["per_hour"] == pytest.approx(0.0, abs=1e-9)


class Board:
    """Dry run: a read while the workload is on is a test failure (reads paused is the procedure)."""

    def __init__(self, fail_at=-1):
        self.state, self.wl, self.ops, self.fail_at, self.n = "TRUSTED", False, 0, fail_at, 0
        self.hl = self

    def _no_read(self):
        assert not self.wl, "a host read while the workload is on"

    def ctl(self, typ, arg=b""):
        self.state = "DEGRADED" if arg[:1] == b"\x01" else "TRUSTED"
        return {"status": 0, "ack_mac_ok": True}

    def wait_state(self, name, t=2.0):
        if self.n == self.fail_at:
            raise TimeoutError(f"injected: {name}")
        self.n += 1
        return self.status()

    def status(self):
        self._no_read()
        s = self.state
        return type("St", (), {"state": s, "cm": s == "DEGRADED", "raw": 0})()

    def set_workload(self, on, stim=False):
        self.wl = on
        if not on:
            self.ops += 100000

    def rd(self, a):
        self._no_read()
        return {0x24: self.ops, 0x28: self.ops, 0x98: 0, 0x9C: 100}.get(a, 0)

    def read_block(self, a, n):
        self._no_read()
        return [0] * n

    def events(self, seen):
        self._no_read()
        return 0, []

    def diag(self, o):
        pass

    def schr(self, nonce):
        return {"status": 0}, b"\x03frame"


class V:
    def issue(self):
        return b"n" * 16

    def verify(self, f):
        rec = type("R", (), {"counter": 1, "window_seq": 10 ** 9, "detection_state": 0, "severity": 0, "controller_state": 1})()
        return type("Rs", (), {"accepted": True, "reason": "accepted", "record": rec})()


def test_benign_blocks_read_nothing_while_ops_run_and_evaluate(tmp_path, monkeypatch):
    from vlsi.r3.host import freeze_runs
    recs = [{"seq": i, "cyc": 300 * i, "x": [1] * 14, "b0": 14, "dev": 0, "nx": 14, "mask": 0x3FFF, "both": 0, "margin_q": 0}
            for i in range(64)]
    monkeypatch.setattr(freeze_runs, "frozen_window", lambda b: {"frozen": False, "window": recs})
    rec, b, ev, blocks = C.Recorder(tmp_path / "r.jsonl"), Board(), 0, []
    for i in range(4):
        x, ev = D.benign_block(b, rec, i, bool(i % 2), 0.001, ev, V(), {})
        blocks.append(x)
    r = C.evaluate_benign(blocks, {"off": 0, "on": 0}, {"blocks_per_mode": 2, "ops_per_mode_min": 1})
    assert r["pass"] and D.schr_ok(blocks)
    assert not D.schr_ok([blocks[0] | {"schr": {"accepted": False}}])                     # mutation: a rejected frame
    assert not D.schr_ok([blocks[0] | {"events": [{"op": 10 ** 10}]}])                    # event after the frame's seq
    assert [x["kind"] for x in rec.records()] == ["block"] * 4


def test_reads_during_ops_would_be_caught():
    b = Board()
    b.set_workload(True)
    with pytest.raises(AssertionError):
        b.status()

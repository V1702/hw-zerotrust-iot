"""Phase A analysis (vlsi/r3/host/regime_char.py): every pre-registered outcome is reachable and
decided by the registered rule, on synthetic blocks with known shifts (SYNTHETIC data)."""
import json

import numpy as np
import pytest

from vlsi.r3.host import regime_char as RC

CFG = json.loads(RC.CFG_PATH.read_text())
ROUNDS = CFG["order"]["rounds"]
T_SUPPORT = np.arange(2, 41)                 # mean 21, like the dummy-round schedule
GAP = 10.0


def blocks(shift: dict, n=256, temp_slope=0.0, t_slope=0.0, size_biased=False, seed=1, rounds=ROUNDS, bad=0):
    """C and D ops carry T; B0 = 4620 + shift + t_slope (T - 21). size_biased: D draws T with P ~ op length."""
    rng = np.random.default_rng(seed)
    w = RC.op_len(T_SUPPORT, GAP)
    out = []
    for r in range(rounds):
        temp = 40 + r
        for c in RC.CELLS:
            base = 4620 + shift.get(c, 0.0) + temp_slope * (temp - 40)
            blk = {"cell": c, "round": r, "temp": temp, "vcc": 1.0 + 0.001 * r, "bad": bad,
                   "op_rate": 500.0 if c in "AC" else 90000.0}
            if RC.CELLS[c][0]:
                t = rng.choice(T_SUPPORT, n, p=w / w.sum() if (size_biased and c == "D") else None)
                blk["b0"] = list(base + t_slope * (t - 21) + rng.normal(0, 3, n))
                if c == "C":
                    blk["t"] = list(t)
                if c == "D":
                    blk["cycles_per_op"] = float(RC.op_len(21.0, GAP))
            else:
                blk["b0"] = list(rng.normal(base, 3, n))
            out.append(blk)
    return out


def pc(shift=20.0):
    return {"stim_b0": [4640 + shift] * 10, "d_b0": [4640] * 10}


@pytest.mark.parametrize("shift,want", [
    ({"B": 9.5, "D": 9.5, "Dp": 9.5}, "COMMON"),
    ({"D": 9.5, "Dp": 9.5}, "CM_SPECIFIC"),
    ({}, "NOT_REPRODUCED"),
])
def test_outcomes(shift, want):
    r = RC.analyze(blocks(shift), CFG, pc(), True)
    assert r["verdict"] == want, r["contrasts"]
    assert r["positive_control"]["pass"] and not r["readout_control"]["perturbed"] and r["complete"]


def test_void_when_positive_control_does_not_move():
    r = RC.analyze(blocks({"D": 9.5, "Dp": 9.5}), CFG, pc(shift=1.0), True)
    assert r["verdict"] == "VOID" and not r["positive_control"]["pass"]


def test_void_on_a_guard_failure_or_an_incomplete_run():
    assert RC.analyze(blocks({}), CFG, pc(), False)["verdict"] == "VOID"
    short = [b for b in blocks({}) if b["round"] < ROUNDS - 1]
    assert RC.analyze(short, CFG, pc(), True)["verdict"] == "VOID"


def test_readout_perturbation_that_changes_the_outcome_is_inconclusive():
    # reads-on D shifted, reads-paused Dp not: the outcome depends on the readout
    r = RC.analyze(blocks({"D": 9.5}), CFG, pc(), True)
    assert r["readout_control"]["perturbed"] and r["verdict"].startswith("INCONCLUSIVE")


def test_bad_samples_above_the_bound_are_inconclusive():
    assert RC.analyze(blocks({}, bad=5), CFG, pc(), True)["verdict"].startswith("INCONCLUSIVE (bad")


def test_size_biased_capture_is_corrected_from_C():
    # B0 grows with T and D's capture over-samples long ops: uncorrected it looks like a CM-on shift
    r = RC.analyze(blocks({}, t_slope=2.0, size_biased=True), CFG, pc(), True)
    assert r["contrasts_uncorrected_D"]["D_on"] > 3.0
    assert abs(r["contrasts"]["D_on"]["value"]) < 1.0 and r["verdict"] == "NOT_REPRODUCED"


def test_temperature_tracking_is_detected_and_adjusted_out():
    r = RC.analyze(blocks({}, temp_slope=2.0), CFG, pc(), True)
    m1 = r["regressions"]["model_1"]
    assert m1["tracks_temperature"] and abs(m1["coef"]["temp_c"]["value"] - 2.0) < 0.3


def test_regression_uses_blocks_with_covariates_only():
    bl = blocks({})
    for b in bl[:5]:
        b["temp"] = None
    m1 = RC.analyze(bl, CFG, pc(), True)["regressions"]["model_1"]
    assert m1["n_blocks"] == m1["of_blocks"] - sum(b["cell"] != "Dp" for b in bl[:5])


def test_ab_disturbance_rule():
    s = lambda mu, rate, err=0: {"b0": list(np.random.default_rng(3).normal(mu, 3, 4096)), "rate_hz": rate, "errors": err}
    assert not RC.ab_disturbs([s(4620, 100), s(4620, 100)], [s(4620, 100), s(4620, 100)])["disturbs"]
    assert RC.ab_disturbs([s(4620, 70), s(4620, 70)], [s(4620, 100), s(4620, 100)])["disturbs"]
    assert RC.ab_disturbs([s(4620, 100, 1), s(4620, 100)], [s(4620, 100), s(4620, 100)])["disturbs"]
    assert RC.ab_disturbs([s(4622, 100), s(4622, 100)], [s(4620, 100), s(4620, 100)])["disturbs"]


def test_finish_refuses_records_of_another_run(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text(json.dumps({"kind": "start", "batch_nonce": "a", "git_sha": "x"}) + "\n"
                 + json.dumps({"kind": "end", "batch_nonce": "b"}) + "\n")
    with pytest.raises(AssertionError, match="another run"):
        RC.finish(p)

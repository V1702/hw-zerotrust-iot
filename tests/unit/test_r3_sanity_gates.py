"""R3 RO-counter sanity gates (vlsi/r3/host/hw_stages.py): no count is trusted unless it is physical
and wrap-free. The positive control is REAL board data: the revoked 9cf4e1c4 calibration, measured
with torn running reads (every B0 = 4621 + k*16384), must fail."""
import json
import os

from vlsi.r3.host import hw_stages

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TORN = os.path.join(REPO, "vlsi", "reports", "r3_calibration_9cf4e1c4e0c92f95.json")


def test_clean_ops_pass():
    s = hw_stages.ops_sanity([[330] * 14] * 200, [4621 + (i % 3) for i in range(200)])
    assert s["pass"], s


def test_real_torn_calibration_fails():
    b0 = json.load(open(TORN))["b0"]
    s = hw_stages.ops_sanity([[330] * 14] * len(b0), b0)
    assert not s["pass"] and s["b0_wrap_off_median"] > 0, s


def test_one_wrapped_window_fails():
    xs = [[330] * 14] * 10
    xs[3] = [330] * 13 + [330 + (1 << 14)]
    assert not hw_stages.ops_sanity(xs, [4621] * 10)["pass"]


def test_puf_totals_physical_and_wrap_free():
    ok = [[676_000 + 37 * i for i in range(16)]] * 10
    assert hw_stages.puf_sanity(ok)["pass"]
    wrapped = [list(r) for r in ok]
    wrapped[4][7] += 1 << 14                                 # one boot, one ring: a tear
    assert not hw_stages.puf_sanity(wrapped)["pass"]
    torn_scale = [[18_000_000] * 16] * 10                    # the pre-fix totals (3-36x too large)
    assert not hw_stages.puf_sanity(torn_scale)["pass"]

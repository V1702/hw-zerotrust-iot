"""cm_model: the registered E[m|T] table reproduces from the RTL schedule, and the pre-registered
evaluation PASSes data simulated under the end-point model and FAILs a control whose extra CM-on
variance does not depend on m (synthetic data, SW only)."""
import json
import random

import numpy as np

from vlsi.r3.host import cm_model

CFG = json.loads(cm_model.CFG_PATH.read_text())


def test_registered_table_reproduces():
    t = cm_model.em_table()
    assert t == {k: CFG["derivation"][k] for k in t}
    assert abs(t["e_m"] - 21.5) < 0.01 and abs(t["p_boundary_unsplit"] - 0.25) < 0.001
    assert cm_model.schedule(0)[1] == 0xACE1 & 3              # zero seed -> 0xACE1


def _sim(n, cm, rng, se=1.2, sr=1.0, flat_extra=0.0):
    ops = []
    for _ in range(n):
        d = cm_model.schedule(int(rng.integers(0, 1 << 18))) if cm else [0] * 14
        real = rng.normal(0, sr / np.sqrt(14), 14)
        e, x = rng.normal(0, se), []
        for r in range(14):                       # a split pair gets a fresh start error
            if r and d[r] > 0:
                e = rng.normal(0, se)
            e2 = rng.normal(0, se)
            x.append(330 + real[r] + e2 - e + rng.normal(0, flat_extra))
            e = e2
        ops.append({"x": x, "b0": sum(x), "t": sum(d)})
    return ops


def _eval(flat_extra):
    rng = np.random.default_rng(1)
    cfg = json.loads(json.dumps(CFG))
    cfg["acceptance"]["B_bootstrap_n"] = 50
    off = _sim(4096, False, rng)
    on = _sim(8192, True, rng, flat_extra=flat_extra)
    return cm_model.evaluate(off, on, cfg)


def test_model_data_pass_and_flat_control_fails():
    ok = _eval(0.0)
    assert ok["verdict"] == "PASS", ok
    bad = _eval(1.25)                             # extra variance independent of m
    assert bad["verdict"] == "FAIL" and not bad["B"]["pass"], bad["B"]


def test_bins_whole_t_values():
    ts = [random.Random(2).randint(10, 30) for _ in range(1000)]
    bins = cm_model.bins_by_t(ts, 5)
    assert sum(map(len, bins)) == 1000
    ranges = [{ts[i] for i in b} for b in bins]
    assert all(not (a & b) for i, a in enumerate(ranges) for b in ranges[i + 1:])

"""tools/r3_payload_compare.py (RC-R3-8): only git_sha and batch_nonce are excluded from a payload."""
from __future__ import annotations

import json

import pytest

from tools import r3_payload_compare as P

H = "a" * 40
NEW = sorted(P.NEW_CASES)


def batch(tmp_path, nonce="n1", sha=H, extra=None):
    joint = {"git_sha": sha, "batch_nonce": nonce, "oc_sha256": "oc", "decision": {"runnable": True}, "x": 1}
    spread = {"git_sha": sha, "batch_nonce": nonce, "cases": {"a": {"ok": True}}}
    muts = {"git_sha": sha, "batch_nonce": nonce, "all_ok": True, "cases": {c: {"ok": True, "n": 1} for c in NEW}}
    for name, d in (("joint_oc", joint), ("spread_query", spread), ("mutations", muts)):
        d.update((extra or {}).get(name, {}))
        (tmp_path / f"{sha[:7]}_20261103T0000{len(name):02d}Z_drift_{name}.json").write_text(json.dumps(d))
    want = {"joint_oc": P.payload(joint), "spread_query": P.payload(spread), "oc_sha256": "oc"}
    return want


def run(tmp_path, want, nonce="n1"):
    return P.check(tmp_path, H[:7], nonce, want=want, n_cases=len(NEW))[0]


def test_only_stamp_fields_differ_passes(tmp_path):
    (tmp_path / "ref").mkdir()
    (tmp_path / "new").mkdir()
    want = batch(tmp_path / "ref", nonce="old", sha="b" * 40)              # the result of record
    batch(tmp_path / "new", nonce="n1")                                     # same payload, new stamp
    assert P.check(tmp_path / "new", H[:7], "n1", want=want, n_cases=len(NEW))[0]


@pytest.mark.parametrize("step,field", [("joint_oc", "x"), ("spread_query", "cases"), ("joint_oc", "oc_sha256")])
def test_one_non_stamp_field_differing_fails(tmp_path, step, field):
    want = batch(tmp_path)
    assert run(tmp_path, want)                                              # control
    f = next(tmp_path.glob(f"*_drift_{step}.json"))
    d = json.loads(f.read_text())
    d[field] = "changed"
    f.write_text(json.dumps(d))
    assert not run(tmp_path, want)


def test_mutations_must_all_pass_and_repeat_identically(tmp_path):
    want = batch(tmp_path)
    f = next(tmp_path.glob("*_drift_mutations.json"))
    d = json.loads(f.read_text())
    (tmp_path / f"{H[:7]}_20261103T999999Z_drift_mutations.json").write_text(json.dumps(d))
    assert run(tmp_path, want)                                              # control: two identical runs
    d["cases"][NEW[0]]["n"] = 2
    (tmp_path / f"{H[:7]}_20261103T999999Z_drift_mutations.json").write_text(json.dumps(d))
    assert not run(tmp_path, want)                                          # second run differs
    d["cases"][NEW[0]] = {"ok": False, "n": 1}
    for g in tmp_path.glob("*_drift_mutations.json"):                       # both runs identical, one case not ok
        g.write_text(json.dumps(d))
    assert not run(tmp_path, want)


def test_an_empty_git_sha_raises(tmp_path):
    batch(tmp_path, sha=H)
    f = next(tmp_path.glob("*_drift_joint_oc.json"))
    d = json.loads(f.read_text())
    d["git_sha"] = H[:7]
    f.write_text(json.dumps(d))
    with pytest.raises(ValueError, match="40-hex"):
        run(tmp_path, {})

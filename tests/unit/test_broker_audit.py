"""R2 follow-ups Round 4 (B): the retroactive broker audit can find a could-not-fail result.

A refusal claim with no same-run accept-good (a broker that refuses EVERYTHING passes it)
must be classified COULD-NOT-FAIL; the same claim paired with an accepted good device on
the same run is can-fail; a paired control that itself failed does not rescue it.
"""
from __future__ import annotations

import json

from deployment.r2 import broker_audit as A


def _row(tmp_path, monkeypatch, d):
    monkeypatch.setattr(A, "REPO", tmp_path)
    (tmp_path / "results").mkdir(exist_ok=True)
    (tmp_path / "results" / "x.json").write_text(json.dumps(d))
    return A.audit_file("results/x.json")


def test_refusal_without_accept_good_is_could_not_fail(tmp_path, monkeypatch):
    r = _row(tmp_path, monkeypatch, {"checks": {"broker_refuses_revoked": True}})
    assert r["verdict"] == "COULD-NOT-FAIL"


def test_refusal_with_same_run_accept_good_can_fail(tmp_path, monkeypatch):
    r = _row(tmp_path, monkeypatch, {"checks": {"broker_refuses_revoked": True,
                                                "broker_accepts_good": True}})
    assert r["verdict"] == "can-fail"


def test_a_failed_accept_good_control_does_not_count(tmp_path, monkeypatch):
    r = _row(tmp_path, monkeypatch, {"refused": {"refused": True},
                                     "bystander_after": {"accepted": False, "layer": "mqtt"}})
    assert r["verdict"] == "COULD-NOT-FAIL"


def test_no_broker_claim_is_not_listed(tmp_path, monkeypatch):
    assert _row(tmp_path, monkeypatch, {"overall": "PASS"}) is None

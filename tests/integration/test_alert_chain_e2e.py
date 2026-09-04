"""P3 — the alert chain end to end: decision path -> channel -> human surfaces.

The unit tests pin the channel. This pins the two things a channel test cannot:

1. an alert raised by ``MonitoringPipeline`` on the gateway's **shared** alerter
   is visible on the **operator route** an authenticated human actually reads
   (``GET /api/v1/monitoring/alerts``), and
2. the same alert leaves the process over HTTP to a **separate** receiving
   endpoint, and is receipted 2xx there.

Why both: a channel that is configured, unit-tested in isolation and never fed
by the live decision path would pass every test written against the channel
alone. That is this project's signature defect (§4.8's ``enqueue()`` with no
caller), and the proof obligation for P3 is explicitly end to end.

The delivery proof is **transport-level** — a receiver process standing in for
the human's endpoint. Pointing it at a chat or e-mail relay is a P4 config
choice, and nothing in the chain changes.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi.testclient import TestClient

from gateway.api.dependencies import get_alerter, get_identity_manager
from gateway.api.main import app
from tools.alert_receiver import AlertReceiver


@pytest.fixture
def bearer():
    identity = get_identity_manager()
    device_id = "dev_p3_alert_chain"
    cert_pem, _ = identity.issue_device_cert(device_id)
    with TestClient(app) as c:
        r = c.post("/api/v1/auth/device", json={
            "device_id": device_id, "cert_pem": cert_pem.decode(),
            "puf_response": "01" * 32})
        assert r.status_code == 200, r.text
        token = r.json()["access_token"]
    # Carried, not re-minted: a second manager inside one process is still a
    # second root (LIVE_GAPS_CLOSURE_RESULT.md G1).
    return {"Authorization": f"Bearer {token}", "X-Device-ID": device_id}


def _pipeline(channels):
    """A pipeline on the gateway's SHARED alerter, as startup.py wires it."""
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline

    engine, fe = MagicMock(), MagicMock()
    fe.extract.return_value = np.zeros(88, dtype=np.float32)
    engine.predict.return_value = {
        "class_name": "FAULT", "class_id": 7, "confidence": 0.97,
        "risk_level": "CRITICAL", "is_attack": True, "timestamp": 1.0,
        "inference_time_ms": 1.8, "margin": 0.9, "decision": "block",
        "window_alert": False}
    engine.enable_sliding_window = None
    return MonitoringPipeline(engine, fe, alerter=get_alerter(),
                              alert_channels=channels,
                              alert_policy="any")  # P4.8 (a): pinned, not inherited


def test_a_detection_reaches_a_human_on_both_surfaces(monkeypatch, bearer):
    """One trace in; one page out over HTTP; one row on the operator route."""
    with AlertReceiver() as rx:
        monkeypatch.setenv("ZT_ALERT_WEBHOOK_URL", rx.url)
        # The shared singleton is memoised, so its URL is set for this test
        # rather than re-resolved -- exactly what the gateway would do at
        # startup with the flag armed.
        alerter = get_alerter()
        monkeypatch.setattr(alerter, "_webhook_url", rx.url)

        pipe = _pipeline(["webhook"])
        alert = pipe.process_trace(
            type("T", (), {"device_id": "dev_p3_alert_chain"})())

        assert alert is not None, "the decision path raised no alert at all"
        # HOP 5: received. Counted at the RECEIVER, not only by the sender.
        assert [r["alert_id"] for r in rx.received] == [alert.alert_id]
        assert alert.receipts == {"webhook": 200}

    with TestClient(app) as c:
        r = c.get("/api/v1/monitoring/alerts", headers=bearer)
    assert r.status_code == 200
    ids = [a["alert_id"] for a in r.json()["alerts"]]
    assert alert.alert_id in ids, (
        "the alert was delivered over the wire but is invisible to an operator "
        "reading the gateway")

    alerter.acknowledge_alert(alert.alert_id)      # leave no state behind


def test_the_operator_route_still_requires_a_token():
    """The control for the assertion above: the surface is not open."""
    with TestClient(app) as c:
        assert c.get("/api/v1/monitoring/alerts").status_code == 401


def test_with_the_flag_OFF_the_same_trace_reaches_nobody(monkeypatch):
    """The zero that makes the test above interpretable.

    Identical trace, identical decision path, no destination armed: the alert is
    created and dispatched and NOTHING crosses the socket. This is the live
    run's shape (5 -> 5 -> 3 -> 0), reproduced deliberately.
    """
    monkeypatch.delenv("ZT_ALERT_WEBHOOK_URL", raising=False)
    with AlertReceiver() as rx:
        alerter = get_alerter()
        monkeypatch.setattr(alerter, "_webhook_url", None)
        pipe = _pipeline(["websocket"])
        alert = pipe.process_trace(
            type("T", (), {"device_id": "dev_p3_off"})())
        assert alert is not None
        assert rx.received == []
        assert alert.delivered == []
        st = pipe.get_device_stats("dev_p3_off")
        assert st["alerts"] == 1 and st["alerts_delivered"] == 0
    alerter.acknowledge_alert(alert.alert_id)


# --------------------------------------------------------------------------- #
# DELIVERY UNDER THE DEPLOYED POLICY (P4.8, finding F17)
#
# Every test above runs with alert_policy PINNED to "any" -- correctly, since
# they were written when "any" was the deployed policy and their fixtures build
# predictions with window_alert False. But P4.8 promoted
# ZT_ALERT_POLICY=consensus, and under consensus those very detections would
# never dispatch at all.
#
# So without this test, THE CHAIN THAT PROVES "A DETECTION REACHES A HUMAN"
# WOULD BE PROVEN ONLY UNDER A POLICY THAT IS NO LONGER LIVE. That is not a
# relaxation -- the coverage never existed -- it is a hole the promotion
# OPENED, and closing it here is part of promoting the flag honestly.
# --------------------------------------------------------------------------- #
def _consensus_pipeline(channels, *, window_alert):
    """The DEPLOYED shape: consensus policy over the promoted 10:3 rung."""
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline

    engine, fe = MagicMock(), MagicMock()
    fe.extract.return_value = np.zeros(88, dtype=np.float32)
    engine.predict.return_value = {
        "class_name": "FAULT", "class_id": 7, "confidence": 0.97,
        "risk_level": "CRITICAL", "is_attack": True, "timestamp": 1.0,
        "inference_time_ms": 1.8, "margin": 0.9, "decision": "block",
        "window_alert": window_alert}
    # NOT `enable_sliding_window = None` as the "any" fixture above does: that
    # strips the engine's rung capability, which makes the pipeline DISARM the
    # window -- and consensus without a rung refuses to construct, by design.
    # The deployed engine has the capability, so the mock must too.
    return MonitoringPipeline(engine, fe, alerter=get_alerter(),
                              alert_channels=channels,
                              window_alert=(10, 3), alert_policy="consensus")


def test_under_the_DEPLOYED_consensus_policy_a_page_still_reaches_a_human(
        monkeypatch, bearer):
    """The chain, end to end, under the policy that is actually live.

    Same five hops as test_a_detection_reaches_a_human_on_both_surfaces, but
    with consensus armed and the window rung AGREEING. If this fails, the
    deployed configuration cannot page anyone and the promotion silenced the
    pager.
    """
    with AlertReceiver() as rx:
        monkeypatch.setenv("ZT_ALERT_WEBHOOK_URL", rx.url)
        alerter = get_alerter()
        monkeypatch.setattr(alerter, "_webhook_url", rx.url)

        pipe = _consensus_pipeline(["webhook"], window_alert=True)
        # A DISTINCT device id, and not cosmetic: the 60 s dedup is deployed
        # and the test above already paged dev_p3_alert_chain with the same
        # signature, so reusing it would be suppressed and this test would
        # fail for a reason that has nothing to do with the policy. The dedup
        # is a deployed guardrail and is NOT touched to make a test pass.
        alert = pipe.process_trace(
            type("T", (), {"device_id": "dev_p48_consensus"})())

        assert alert is not None, (
            "under the DEPLOYED consensus policy a consensus-confirmed attack "
            "raised no alert -- the pager is silenced")
        assert [r["alert_id"] for r in rx.received] == [alert.alert_id]
        assert alert.receipts == {"webhook": 200}

    with TestClient(app) as c:
        r = c.get("/api/v1/monitoring/alerts", headers=bearer)
    assert alert.alert_id in [a["alert_id"] for a in r.json()["alerts"]]
    alerter.acknowledge_alert(alert.alert_id)


def test_under_consensus_a_LONE_attack_crosses_no_socket(monkeypatch):
    """The other half, and the one with operational teeth.

    Identical trace and destination; only the consensus rung disagrees. NOTHING
    crosses the wire -- so a real single-window attack is invisible to the
    on-call human, by design. Pinned here, on the delivery path, because that
    is where an operator would look for it.
    """
    with AlertReceiver() as rx:
        monkeypatch.setenv("ZT_ALERT_WEBHOOK_URL", rx.url)
        alerter = get_alerter()
        monkeypatch.setattr(alerter, "_webhook_url", rx.url)

        pipe = _consensus_pipeline(["webhook"], window_alert=False)
        alert = pipe.process_trace(
            type("T", (), {"device_id": "dev_p3_alert_chain"})())

        assert alert is None
        assert rx.received == [], (
            "a lone attack window reached the wire under consensus; the "
            "policy is not withholding what it claims to withhold")

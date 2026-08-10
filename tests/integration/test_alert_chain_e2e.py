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
                              alert_channels=channels)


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

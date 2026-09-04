"""P3 — ZT_ALERT_WEBHOOK_URL: the delivery leg, ON and OFF.

The gate P3 is judged against is "an alert that provably reaches a human, end to
end". These tests pin the parts of that a suite can pin:

* **OFF is byte-identical** — unset resolves to no destination, no HTTP request
  is attempted, and the dispatched payload is unchanged;
* **ON delivers** — a real POST crosses a real socket to a real receiver and the
  2xx is recorded as a RECEIPT, distinct from an attempt;
* the **hop counters** move the way the chain moves, through
  ``MonitoringPipeline.process_trace`` rather than through the alerter alone.

That last point is the one that matters. A unit test that a dispatcher *can*
send is necessary and NOT sufficient: this project's signature defect is a
guardrail armed with no producer (§4.8's ``enqueue()``, P2b's capture
boundaries), and it passes every test written against the guardrail alone.
"""
import json
from unittest.mock import MagicMock

import numpy as np
import pytest

from core.ai_defense.alert_webhook import (ENV_VAR, AlertDeliveryError,
                                           AlertWebhookError,
                                           default_webhook_url,
                                           parse_webhook_url, post_alert,
                                           webhook_status)
from core.ai_defense.alerter import (AlertChannelAsyncError, SecurityAlerter)
from core.ai_defense.monitoring_pipeline import MonitoringPipeline
from tools.alert_receiver import AlertReceiver


@pytest.fixture(autouse=True)
def _unset(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.delenv("ZT_ALERT_CHANNELS", raising=False)


@pytest.fixture
def receiver():
    rx = AlertReceiver().start()
    try:
        yield rx
    finally:
        rx.stop()


def _prediction(class_name="FAULT", confidence=0.99, is_attack=True):
    return {"class_name": class_name, "class_id": 7, "confidence": confidence,
            "risk_level": "CRITICAL", "is_attack": is_attack,
            "timestamp": 1.0, "inference_time_ms": 1.8, "margin": 0.9,
            "decision": "block", "window_alert": False}


def _pipeline(alerter, channels, prediction=None):
    engine, fe = MagicMock(), MagicMock()
    fe.extract.return_value = np.zeros(88, dtype=np.float32)
    engine.predict.return_value = prediction or _prediction()
    engine.enable_sliding_window = None
    return MonitoringPipeline(engine, fe, alerter=alerter,
                              alert_channels=channels,
                              alert_policy="any")  # P4.8 (a): pinned, not inherited


# --------------------------------------------------------------------------- #
# resolution
# --------------------------------------------------------------------------- #
def test_unset_is_none_so_nothing_is_armed():
    assert default_webhook_url() is None


@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_value_is_none_not_a_destination(monkeypatch, value):
    monkeypatch.setenv(ENV_VAR, value)
    assert default_webhook_url() is None


def test_a_url_resolves(monkeypatch):
    monkeypatch.setenv(ENV_VAR, " https://hooks.example/alert ")
    assert default_webhook_url() == "https://hooks.example/alert"


@pytest.mark.parametrize("value", ["hooks.example/alert", "ftp://x/y",
                                   "file:///tmp/x", "https://"])
def test_an_unusable_destination_raises_at_resolution_not_at_dispatch(
        monkeypatch, value):
    """D5's rule, applied to the destination.

    A typo discovered when the first real attack needs reporting is a typo that
    already lost every earlier alert.
    """
    monkeypatch.setenv(ENV_VAR, value)
    with pytest.raises(AlertWebhookError):
        default_webhook_url()


def test_status_reports_a_bad_destination_without_raising(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "not-a-url")
    st = webhook_status()
    assert st["alert_webhook_armed"] is False
    assert "AlertWebhookError" in st["alert_webhook_error"]


def test_status_is_quiet_when_unset():
    assert webhook_status() == {"alert_webhook": None,
                                "alert_webhook_armed": False,
                                "alert_webhook_error": None}


# --------------------------------------------------------------------------- #
# OFF — byte-identical
# --------------------------------------------------------------------------- #
def test_off_the_alerter_has_no_destination():
    assert SecurityAlerter()._webhook_url is None


def test_off_no_http_request_is_attempted(monkeypatch):
    """The strongest OFF pin available: the transport is never touched."""
    import urllib.request

    def _boom(*a, **k):                                  # pragma: no cover
        raise AssertionError("an HTTP request was attempted with the flag OFF")

    monkeypatch.setattr(urllib.request, "urlopen", _boom)
    alerter = SecurityAlerter()
    alert = alerter.create_alert("dev1", _prediction())
    assert alerter.send_alert(alert, ["webhook"]) is True


def test_off_dispatch_is_the_dev_fallback_and_claims_no_delivery():
    alerter = SecurityAlerter()
    alert = alerter.create_alert("dev1", _prediction())
    alerter.send_alert(alert, ["websocket"])
    # attempted, but NOT delivered -- the conflation that made "0 delivered to
    # a human" look like three successful sends.
    assert alert.channels_sent == ["websocket"]
    assert alert.delivered == []
    assert alert.receipts == {}


def test_off_the_payload_is_byte_identical():
    """``delivered`` must not appear in the payload on the default path."""
    alerter = SecurityAlerter()
    alert = alerter.create_alert("dev1", _prediction())
    alerter.send_alert(alert, ["websocket"])
    assert set(alert.to_dict()) == {
        "alert_id", "device_id", "level", "attack_type", "confidence",
        "timestamp", "message", "acknowledged", "escalated"}


def test_off_an_explicit_empty_string_opts_out_even_when_the_env_is_set(
        monkeypatch):
    monkeypatch.setenv(ENV_VAR, "https://hooks.example/alert")
    assert SecurityAlerter(webhook_url="")._webhook_url is None


def test_off_the_hop_counters_stay_at_the_undelivered_reading():
    pipe = _pipeline(SecurityAlerter(), ["websocket"])
    pipe.process_trace(type("T", (), {"device_id": "dev1"})())
    st = pipe.get_device_stats("dev1")
    assert (st["attacks"], st["alerts_created"], st["alerts"]) == (1, 1, 1)
    # dispatched (send_alert returned True) but NOT delivered: this is exactly
    # the live run's shape, now visible as a number instead of inferred.
    assert st["alerts_dispatched"] == 1
    assert st["alerts_delivered"] == 0


# --------------------------------------------------------------------------- #
# ON — a real POST, receipted
# --------------------------------------------------------------------------- #
def test_on_the_env_arms_the_alerter(monkeypatch, receiver):
    monkeypatch.setenv(ENV_VAR, receiver.url)
    assert SecurityAlerter()._webhook_url == receiver.url


def test_on_an_alert_crosses_a_real_socket_and_is_receipted(monkeypatch, receiver):
    monkeypatch.setenv(ENV_VAR, receiver.url)
    alerter = SecurityAlerter(channels=["webhook"])
    alert = alerter.create_alert("dev1", _prediction())
    assert alerter.send_alert(alert, ["webhook"]) is True
    assert alert.delivered == ["webhook"]
    assert alert.receipts == {"webhook": 200}
    assert [r["alert_id"] for r in receiver.received] == [alert.alert_id]


def test_on_the_receiver_gets_the_alert_content_not_just_a_ping(
        monkeypatch, receiver):
    monkeypatch.setenv(ENV_VAR, receiver.url)
    alerter = SecurityAlerter(channels=["webhook"])
    alert = alerter.create_alert("dev1", _prediction())
    alerter.send_alert(alert, ["webhook"])
    got = receiver.received[0]
    assert got["attack_type"] == "FAULT"
    assert got["level"] == "CRITICAL"
    assert got["device_id"] == "dev1"


def test_on_receipts_are_persisted_for_an_operator(monkeypatch, tmp_path):
    out = tmp_path / "receipts.jsonl"
    with AlertReceiver(out_path=out) as rx:
        monkeypatch.setenv(ENV_VAR, rx.url)
        alerter = SecurityAlerter(channels=["webhook"])
        alerter.send_alert(alerter.create_alert("dev1", _prediction()),
                           ["webhook"])
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["attack_type"] == "FAULT"


def test_on_the_whole_chain_moves_through_the_LIVE_decision_path(
        monkeypatch, receiver):
    """The producer test. A channel armed but never fed is the §4.8 defect."""
    monkeypatch.setenv(ENV_VAR, receiver.url)
    pipe = _pipeline(SecurityAlerter(channels=["webhook"]), ["webhook"])
    pipe.process_trace(type("T", (), {"device_id": "dev1"})())
    st = pipe.get_device_stats("dev1")
    assert [st["attacks"], st["alerts_created"], st["alerts"],
            st["alerts_dispatched"], st["alerts_delivered"]] == [1, 1, 1, 1, 1]
    assert len(receiver.received) == 1


def test_on_a_benign_window_delivers_nothing(monkeypatch, receiver):
    """The negative control for the tests above: no detection, no page."""
    monkeypatch.setenv(ENV_VAR, receiver.url)
    pipe = _pipeline(SecurityAlerter(channels=["webhook"]), ["webhook"],
                     prediction=_prediction("NO_ATTACK", 0.99, False))
    pipe.process_trace(type("T", (), {"device_id": "dev1"})())
    assert pipe.get_device_stats("dev1")["alerts_delivered"] == 0
    assert receiver.received == []


def test_on_the_60s_dedup_is_NOT_bypassed_by_the_webhook(monkeypatch, receiver):
    """Dedup runs before dispatch and stays where it is.

    P3 does not relax the 60 s window to make a demo fire; the suppressed count
    is a result, not an obstacle.
    """
    monkeypatch.setenv(ENV_VAR, receiver.url)
    pipe = _pipeline(SecurityAlerter(channels=["webhook"]), ["webhook"])
    for _ in range(5):
        pipe.process_trace(type("T", (), {"device_id": "dev1"})())
    st = pipe.get_device_stats("dev1")
    assert st["alerts_created"] == 5
    assert st["alerts"] == 1 and st["alerts_delivered"] == 1
    assert len(receiver.received) == 1


# --------------------------------------------------------------------------- #
# failure is COUNTED, never silent
# --------------------------------------------------------------------------- #
def test_a_refused_destination_is_a_counted_failure_not_a_silence(monkeypatch):
    # port 1 on loopback: nothing listens, so the connection is refused fast.
    monkeypatch.setenv(ENV_VAR, "http://127.0.0.1:1/alert")
    pipe = _pipeline(SecurityAlerter(channels=["webhook"]), ["webhook"])
    pipe.process_trace(type("T", (), {"device_id": "dev1"})())
    st = pipe.get_device_stats("dev1")
    assert st["alerts"] == 1                      # the alert existed
    assert st["alerts_delivered"] == 0            # and reached nobody
    assert st["alerts_delivery_failed"] == 1      # and SAYS SO


def test_a_non_2xx_answer_is_not_a_receipt(monkeypatch):
    with AlertReceiver(status=500) as rx:
        monkeypatch.setenv(ENV_VAR, rx.url)
        alerter = SecurityAlerter(channels=["webhook"])
        alert = alerter.create_alert("dev1", _prediction())
        assert alerter.send_alert(alert, ["webhook"]) is False
        assert alert.delivered == []


def test_post_alert_raises_a_named_error_when_unreachable():
    with pytest.raises(AlertDeliveryError):
        post_alert("http://127.0.0.1:1/alert", {"x": 1}, timeout=1.0)


def test_a_serving_loop_never_dies_because_a_page_failed(monkeypatch):
    """The alert_callback contract: a delivery failure costs the alert only."""
    monkeypatch.setenv(ENV_VAR, "http://127.0.0.1:1/alert")
    pipe = _pipeline(SecurityAlerter(channels=["webhook"]), ["webhook"])
    for _ in range(3):
        pipe.process_trace(type("T", (), {"device_id": "dev1"})())
    assert pipe.get_device_stats("dev1")["processed"] == 3


# --------------------------------------------------------------------------- #
# break B — the websocket leg stays a NAMED GAP
# --------------------------------------------------------------------------- #
def test_an_async_broadcast_is_a_counted_failure_not_an_unawaited_coroutine():
    """``RealtimeFeed.broadcast`` is ``async def`` and ``_dispatch`` is sync.

    Before P3 this produced a coroutine nobody awaited and sent NOTHING, with no
    error anywhere. Wiring the feed in without noticing would have been a second
    silent no-op on top of the one that cost the live run its pages.
    """
    from gateway.websocket.realtime import RealtimeFeed

    alerter = SecurityAlerter(websocket_manager=RealtimeFeed())
    alert = alerter.create_alert("dev1", _prediction())
    assert alerter.send_alert(alert, ["websocket"]) is False
    assert alert.delivered == []


def test_the_async_break_names_itself():
    from gateway.websocket.realtime import RealtimeFeed

    alerter = SecurityAlerter(websocket_manager=RealtimeFeed())
    with pytest.raises(AlertChannelAsyncError):
        alerter._dispatch("websocket", alerter.create_alert("d", _prediction()))


# --------------------------------------------------------------------------- #
# armed with no producer — the trap that governs this session
# --------------------------------------------------------------------------- #
def test_an_armed_url_that_no_channel_routes_to_WARNS(monkeypatch, caplog):
    """Two variables or silence. A URL alone delivers nothing."""
    monkeypatch.setenv(ENV_VAR, "https://hooks.example/alert")
    from loguru import logger

    seen = []
    sink = logger.add(lambda m: seen.append(m), level="WARNING")
    try:
        SecurityAlerter(channels=["websocket"])
    finally:
        logger.remove(sink)
    assert any("NOTHING WILL BE DELIVERED" in s for s in seen)


def test_the_default_pipeline_channel_list_does_NOT_route_the_webhook():
    """Pinning the trap itself, so it cannot regress into a silent default."""
    engine, fe = MagicMock(), MagicMock()
    fe.extract.return_value = np.zeros(88, dtype=np.float32)
    assert "webhook" not in MonitoringPipeline(
        engine, fe, alert_policy="any")._channels


# --------------------------------------------------------------------------- #
# F16 — the DEPLOYED half-armed pager: routed, but with no destination.
#
# `unroutable_warning` covered a URL armed with no channel routing to it. This
# host is the other half of that pair (ZT_ALERT_CHANNELS=webhook live, no URL),
# and it was SILENT: send_alert returns True, `delivered` stays empty, and the
# only evidence the pager is dead is an absence. Both halves must be loud.
# --------------------------------------------------------------------------- #

@pytest.fixture
def loguru_caplog():
    """Capture loguru WARNINGs as plain strings.

    pytest's own ``caplog`` sees nothing here: loguru does not propagate to the
    stdlib logging tree, so asserting on ``caplog.records`` would pass
    vacuously — the exact false-negative shape this project keeps finding.
    """
    import contextlib

    from loguru import logger as _logger

    @contextlib.contextmanager
    def _capture():
        messages: list[str] = []
        sink_id = _logger.add(lambda m: messages.append(m.record["message"]),
                              level="WARNING", format="{message}")
        try:
            yield messages
        finally:
            _logger.remove(sink_id)

    return _capture


def test_f16_routed_to_webhook_with_no_url_warns(monkeypatch, loguru_caplog):
    """The deployed configuration must announce that pages reach nobody."""
    monkeypatch.delenv(ENV_VAR, raising=False)
    with loguru_caplog() as messages:
        SecurityAlerter(channels=["webhook"])
    hits = [m for m in messages if "NOTHING WILL BE DELIVERED" in m]
    assert hits, f"no unarmed warning was emitted; got {messages}"
    assert ENV_VAR in hits[0]


def test_f16_negative_control_websocket_only_is_silent(monkeypatch, loguru_caplog):
    """A config that never routes to the webhook must NOT warn about it.

    The positive control above is worthless without this: a warning that fires
    unconditionally is noise, and noise is how the real one gets ignored.
    """
    monkeypatch.delenv(ENV_VAR, raising=False)
    with loguru_caplog() as messages:
        SecurityAlerter(channels=["websocket"])
    assert not [m for m in messages if "NOTHING WILL BE DELIVERED" in m], messages


def test_f16_negative_control_channels_unknown_is_silent(monkeypatch, loguru_caplog):
    """`channels=None` means the alerter CANNOT tell, so it says nothing.

    Same contract as the pre-existing unroutable branch: never guess at routing
    the caller did not disclose.
    """
    monkeypatch.delenv(ENV_VAR, raising=False)
    with loguru_caplog() as messages:
        SecurityAlerter()
    assert not [m for m in messages if "NOTHING WILL BE DELIVERED" in m], messages


def test_f16_armed_url_and_channel_does_not_warn_unarmed(monkeypatch, loguru_caplog):
    """Fully armed is the GOOD config; it must not draw the unarmed warning."""
    monkeypatch.setenv(ENV_VAR, "https://hooks.example/alert")
    with loguru_caplog() as messages:
        SecurityAlerter(channels=["webhook"])
    assert not [m for m in messages if "is UNSET" in m], messages


def test_f16_the_dead_pager_delivers_nothing(monkeypatch):
    """The behaviour the warning describes, pinned independently of the log.

    send_alert returns True (it dispatched) while `delivered` is empty (nothing
    was receipted) — the distinction P3 introduced. If these ever collapse back
    into one another, break C has returned.
    """
    monkeypatch.delenv(ENV_VAR, raising=False)
    alerter = SecurityAlerter(channels=["webhook"])
    alert = alerter.create_alert("dev-1", {"class_name": "DPA", "confidence": 0.9})
    dispatched = alerter.send_alert(alert, ["webhook"])
    assert dispatched is True, "the dispatch attempt itself did not fail"
    assert alert.channels_sent == ["webhook"]
    assert alert.delivered == [], "a log line is NOT a delivery"
    assert alert.receipts == {}

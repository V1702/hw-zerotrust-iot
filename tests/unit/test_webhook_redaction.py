"""P5 (2026-09-10) — the pager URL's secret half never reaches an operator surface.

A push-relay webhook carries its credential IN THE PATH (an ntfy topic is both
the publish and the subscribe authorisation). P5 found the full URL on
``/ready`` (unauthenticated), in ``gateway --check``, in the ARMED warning, in
delivery errors and in the INFO line of every delivered page. Each surface is
pinned here with a POSITIVE control too: the host must stay visible, and the
real URL must still be what dispatch posts to -- a redaction that also broke
delivery would pass every "secret absent" assertion below.
"""
import pytest

from core.ai_defense.alert_webhook import (ENV_VAR, REDACTED, AlertDeliveryError,
                                           post_alert, probe_destination,
                                           redact_webhook_url, unroutable_warning,
                                           webhook_status)
from core.ai_defense.alerter import SecurityAlerter
from tools.alert_receiver import AlertReceiver

SECRET = "not-a-real-topic-redaction-test"
URL = f"https://ntfy.example/{SECRET}"


@pytest.fixture
def loguru_messages():
    from loguru import logger

    messages: list[str] = []
    sink = logger.add(lambda m: messages.append(m.record["message"]),
                      level="DEBUG", format="{message}")
    try:
        yield messages
    finally:
        logger.remove(sink)


@pytest.mark.parametrize("url, shown", [
    (URL, f"https://ntfy.example/{REDACTED}"),
    ("https://ntfy.example", "https://ntfy.example"),
    ("http://127.0.0.1:9099/hook", f"http://127.0.0.1:9099/{REDACTED}"),
    ("https://u:pw@hooks.example/", f"https://hooks.example/{REDACTED}"),
    ("https://hooks.example/?token=abc", f"https://hooks.example/{REDACTED}"),
    ("not-a-url", REDACTED),
    ("", ""),
    (None, None),
])
def test_redaction_keeps_scheme_and_host_only(url, shown):
    assert redact_webhook_url(url) == shown


def test_readiness_status_carries_the_host_not_the_topic(monkeypatch):
    """/ready and --check both serialise this dict."""
    monkeypatch.setenv(ENV_VAR, URL)
    st = webhook_status()
    assert SECRET not in repr(st)
    assert st["alert_webhook"] == f"https://ntfy.example/{REDACTED}"
    assert st["alert_webhook_armed"] is True, "disclosure must not change"


def test_readiness_status_redacts_a_malformed_value_too(monkeypatch):
    monkeypatch.setenv(ENV_VAR, f"ftp://ntfy.example/{SECRET}")
    st = webhook_status()
    assert SECRET not in repr(st)
    assert st["alert_webhook_armed"] is False
    assert "AlertWebhookError" in st["alert_webhook_error"]


def test_the_armed_warning_and_the_unroutable_warning_are_redacted(
        monkeypatch, loguru_messages):
    monkeypatch.setenv(ENV_VAR, URL)
    SecurityAlerter(channels=["webhook"])
    SecurityAlerter(channels=["websocket"])
    assert loguru_messages, "positive control: the warnings were emitted"
    assert not [m for m in loguru_messages if SECRET in m], loguru_messages
    assert SECRET not in unroutable_warning(URL, ["websocket"])
    assert "ntfy.example" in unroutable_warning(URL, ["websocket"])


def test_a_delivered_page_logs_the_host_and_still_posts_to_the_real_url(
        monkeypatch, loguru_messages):
    with AlertReceiver() as rx:
        real = f"{rx.url.rstrip('/')}/{SECRET}"
        monkeypatch.setenv(ENV_VAR, real)
        alerter = SecurityAlerter(channels=["webhook"])
        alert = alerter.create_alert("dev1", {"class_name": "FAULT",
                                              "confidence": 0.99})
        assert alerter.send_alert(alert, ["webhook"]) is True
        assert alert.receipts == {"webhook": 200}, "dispatch uses the REAL url"
        assert len(rx.received) == 1
    delivered = [m for m in loguru_messages if "DELIVERED" in m]
    assert delivered, "positive control: the delivery line was logged"
    assert not [m for m in loguru_messages if SECRET in m], loguru_messages


def test_a_delivery_error_does_not_carry_the_topic():
    with pytest.raises(AlertDeliveryError) as exc:
        post_alert(f"http://127.0.0.1:1/{SECRET}", {"x": 1}, timeout=1.0)
    assert SECRET not in str(exc.value)
    assert "127.0.0.1:1" in str(exc.value)


def test_the_probe_result_does_not_carry_the_topic():
    """preflight --probe-webhook prints result['url'] to the terminal."""
    result = probe_destination(f"http://127.0.0.1:1/{SECRET}", timeout=1.0)
    assert SECRET not in repr(result)
    assert result["url"] == f"http://127.0.0.1:1/{REDACTED}"

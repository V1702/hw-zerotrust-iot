"""E1 — ``probe_destination``: the PRE-PROMOTION reachability gate.

``parse_webhook_url`` is **syntactic** — scheme plus netloc — and it accepts
``https://hooks.example/nope`` without complaint. Every pre-promotion check this
project had was that check, so an operator could ``setx`` a destination that has
never answered anything and readiness would go **quieter**, because
``alert_webhook_armed`` is computed from the URL alone. That is F12/F15's rule
("a disclosure must get louder as the configuration gets worse") violated by a
*value* rather than by code, and no amount of parsing can catch it.

So reachability is measured. These tests pin the three things the measurement
has to get right, and the third is the one that matters:

* a live destination is reported reachable **with the status that receipted it**;
* a dead one is reported unreachable and **never raises** — a pre-flight check
  an operator must wrap in try/except before being allowed to learn the answer
  is not a pre-flight check;
* the probe payload is **marked**, because the destination this exists to
  validate is one that pages a human, and a probe indistinguishable from a
  detection is a page.
"""
import pytest

from core.ai_defense.alert_webhook import (PROBE_MARKER, WEBHOOK_TIMEOUT_S,
                                           probe_destination, probe_payload)
from tools.alert_receiver import AlertReceiver


@pytest.fixture
def receiver():
    rx = AlertReceiver().start()
    try:
        yield rx
    finally:
        rx.stop()


def test_probe_reports_a_receipt_from_a_live_destination(receiver):
    result = probe_destination(receiver.url)
    assert result["reachable"] is True
    assert result["status"] == 200, "only a 2xx is a receipt"
    assert result["latency_ms"] is not None
    assert result["error"] is None
    assert len(receiver.received) == 1


def test_the_probe_payload_is_marked_and_carries_no_alert_fields(receiver):
    """A destination that pages a human must be able to tell a probe from one.

    The marker is asserted *at the receiver*, not on the return of
    :func:`probe_payload`: what protects the on-call is what arrives on the
    wire, and a payload that were marked locally and stripped in transit would
    pass a test written against the function.
    """
    probe_destination(receiver.url)
    got = receiver.received[0]
    assert got[PROBE_MARKER] is True
    assert got["kind"] == "reachability_probe"
    for alert_field in ("alert_id", "severity", "device_id", "attack_type"):
        assert alert_field not in got, (
            f"the probe carries {alert_field!r}; a relay keying on it would "
            f"render this as a page")
    assert "NOT a security alert" in got["note"]


def test_a_dead_destination_is_reported_not_raised():
    """Port 1 is privileged and unbindable, so this cannot find a real service."""
    result = probe_destination("http://127.0.0.1:1/alert", timeout=1.0)
    assert result["reachable"] is False
    assert result["status"] is None
    assert "AlertDeliveryError" in result["error"]
    assert result["timeout_s"] == 1.0


def test_a_syntactically_invalid_url_is_reported_not_raised():
    result = probe_destination("ftp://example.invalid/hook")
    assert result["reachable"] is False
    assert "AlertWebhookError" in result["error"]
    assert result["latency_ms"] is None, "nothing was sent, so nothing was timed"


def test_an_empty_destination_says_there_is_nothing_to_probe():
    result = probe_destination("")
    assert result["reachable"] is False
    assert "no destination" in result["error"]


def test_a_non_2xx_destination_is_not_a_receipt():
    """204 is a receipt; 202 is a receipt; 302 is not. Only 2xx counts."""
    rx = AlertReceiver(status=302).start()
    try:
        result = probe_destination(rx.url, timeout=2.0)
    finally:
        rx.stop()
    assert result["reachable"] is False, "a redirect is not an acknowledgement"


def test_a_slow_destination_passes_but_carries_a_warning():
    """Dispatch is SYNCHRONOUS, so latency is a per-detection serving-loop cost.

    A destination that receipts in 2.9 s passes the reachability gate and is
    still a finding, so the warning is part of the result rather than something
    the operator is expected to infer from the number beside it.
    """
    import time

    rx = AlertReceiver().start()
    original = probe_payload

    try:
        # Delay at the client, not the server: patching the receiver's handler
        # would test the harness. Sleeping inside the payload builder puts the
        # delay inside the window probe_destination times.
        import core.ai_defense.alert_webhook as mod

        def slow_payload():
            time.sleep(1.2)
            return original()

        mod.probe_payload = slow_payload
        result = probe_destination(rx.url)
    finally:
        mod.probe_payload = original
        rx.stop()

    assert result["reachable"] is True
    assert result["latency_ms"] > 1000
    assert "SYNCHRONOUS" in result["warning"]
    assert str(WEBHOOK_TIMEOUT_S) in result["warning"]

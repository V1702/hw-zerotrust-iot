"""F12 — arming HALF the webhook pair must not silence the degraded entry.

P4.6 told P5 to read the DEGRADED list rather than the ``ready`` boolean. That
instruction is only sound if the list gets LOUDER as the configuration gets
worse. It did not: ``alert_webhook_armed`` is computed from
``ZT_ALERT_WEBHOOK_URL`` alone, so setting the URL by itself removed the
"alert delivery" entry while delivery still reached nobody — the channel set
defaults to ``["websocket"]`` and webhook dispatch requires
``ZT_ALERT_CHANNELS=webhook``.

The entry's own ``detail`` already said "either alone delivers nothing", so the
code contradicted its own documentation. These tests pin both arms.
"""
from __future__ import annotations

import pytest

from gateway.startup import degraded_capabilities, webhook_channel_selected

WEBHOOK_VARS = ("ZT_ALERT_WEBHOOK_URL", "ZT_ALERT_CHANNELS")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in WEBHOOK_VARS:
        monkeypatch.delenv(var, raising=False)


def _core(url_armed: bool) -> list[dict]:
    return [{"name": "ai_model", "alert_webhook_armed": url_armed}]


def _delivery(core: list[dict]) -> list[dict]:
    return [d for d in degraded_capabilities(core)
            if d["capability"] == "alert delivery"]


def test_neither_armed_is_degraded():
    entries = _delivery(_core(False))
    assert len(entries) == 1
    assert "no webhook destination" in entries[0]["why"]


def test_url_alone_is_still_degraded(monkeypatch):
    """THE DEFECT. Before F12 this returned an empty list."""
    monkeypatch.setenv("ZT_ALERT_WEBHOOK_URL", "http://127.0.0.1:9099/hook")
    entries = _delivery(_core(True))
    assert len(entries) == 1, (
        "a webhook URL with no channel routing to it delivers nothing, so the "
        "capability is degraded; reporting it as healthy is F7 one layer down")
    assert "half-configured" in entries[0]["why"]


def test_channel_alone_is_still_degraded(monkeypatch):
    monkeypatch.setenv("ZT_ALERT_CHANNELS", "webhook")
    entries = _delivery(_core(False))
    assert len(entries) == 1
    assert "no webhook destination" in entries[0]["why"]


def test_both_armed_clears_the_entry(monkeypatch):
    monkeypatch.setenv("ZT_ALERT_WEBHOOK_URL", "http://127.0.0.1:9099/hook")
    monkeypatch.setenv("ZT_ALERT_CHANNELS", "webhook")
    assert _delivery(_core(True)) == []


def test_the_disclosure_never_gets_quieter_as_config_gets_worse(monkeypatch):
    """The monotonicity property F12 is really about.

    Every half-configuration must disclose at least as much as the fully
    unconfigured one. Exactly one arrangement — both armed — may disclose less.
    """
    monkeypatch.setenv("ZT_ALERT_WEBHOOK_URL", "http://127.0.0.1:9099/hook")
    assert len(_delivery(_core(True))) >= len(_delivery(_core(False))) == 1


@pytest.mark.parametrize("value,expected", [
    ("webhook", True),
    ("websocket,webhook", True),
    ("  WEBHOOK  ", True),
    ("websocket", False),
    ("", False),
    ("webhooks", False),          # a typo does not deliver, so it is not armed
])
def test_webhook_channel_selected_parsing(monkeypatch, value, expected):
    monkeypatch.setenv("ZT_ALERT_CHANNELS", value)
    assert webhook_channel_selected() is expected


def test_selector_never_raises_on_garbage(monkeypatch):
    """A readiness disclosure that raises tells the operator nothing."""
    monkeypatch.setenv("ZT_ALERT_CHANNELS", ",,,  ,")
    assert webhook_channel_selected() is False

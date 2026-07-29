"""Workstream D5 — ZT_ALERT_CHANNELS routing.

``send_alert`` already validated per-alert, but it only *logged* an unknown
channel. A typo'd sink would therefore be discovered at the moment a real
attack needed reporting, with every earlier alert to that sink already lost.
D5 moves the failure to startup.
"""
import pytest

from core.ai_defense.alerter import (
    ALERT_CHANNELS_ENV, VALID_CHANNELS, UnknownAlertChannelError,
    default_alert_channels, parse_alert_channels)


@pytest.fixture(autouse=True)
def _unset(monkeypatch):
    monkeypatch.delenv(ALERT_CHANNELS_ENV, raising=False)


def test_unset_is_none_so_the_pipeline_keeps_its_own_default():
    assert default_alert_channels() is None


def test_the_unconfigured_pipeline_default_is_still_websocket():
    from unittest.mock import MagicMock
    import numpy as np
    from core.ai_defense.monitoring_pipeline import MonitoringPipeline

    engine, fe = MagicMock(), MagicMock()
    fe.extract.return_value = np.zeros(88, dtype=np.float32)
    assert MonitoringPipeline(engine, fe)._channels == ["websocket"]


def test_a_single_channel_is_parsed(monkeypatch):
    monkeypatch.setenv(ALERT_CHANNELS_ENV, "mqtt")
    assert default_alert_channels() == ["mqtt"]


def test_multiple_channels_are_parsed_in_order(monkeypatch):
    monkeypatch.setenv(ALERT_CHANNELS_ENV, "websocket,mqtt,webhook")
    assert default_alert_channels() == ["websocket", "mqtt", "webhook"]


def test_whitespace_is_tolerated(monkeypatch):
    monkeypatch.setenv(ALERT_CHANNELS_ENV, " websocket , mqtt ")
    assert default_alert_channels() == ["websocket", "mqtt"]


@pytest.mark.parametrize("value", ["", "   ", ",", " , "])
def test_an_empty_value_is_none_not_an_empty_list(monkeypatch, value):
    """[] would silently disable alerting altogether."""
    monkeypatch.setenv(ALERT_CHANNELS_ENV, value)
    assert default_alert_channels() is None


def test_an_unknown_channel_raises_a_named_error(monkeypatch):
    monkeypatch.setenv(ALERT_CHANNELS_ENV, "websocket,smoke_signal")
    with pytest.raises(UnknownAlertChannelError) as excinfo:
        default_alert_channels()
    assert "smoke_signal" in str(excinfo.value)


def test_the_error_lists_the_valid_channels(monkeypatch):
    monkeypatch.setenv(ALERT_CHANNELS_ENV, "nope")
    with pytest.raises(UnknownAlertChannelError) as excinfo:
        default_alert_channels()
    for channel in VALID_CHANNELS:
        assert channel in str(excinfo.value)


def test_every_valid_channel_is_accepted():
    assert parse_alert_channels(",".join(VALID_CHANNELS)) == list(VALID_CHANNELS)


# --------------------------------------------------------------------------- #
# Startup wiring — the failure must be loud, not "pipeline: false"
# --------------------------------------------------------------------------- #
def test_start_monitoring_aborts_on_an_unknown_channel(monkeypatch):
    """The catch-all in start_monitoring() must NOT swallow this. A gateway
    monitoring with no working alert sink is worse than one that refuses."""
    import gateway.startup as startup

    monkeypatch.setenv(ALERT_CHANNELS_ENV, "not_a_channel")
    with pytest.raises(UnknownAlertChannelError):
        startup.start_monitoring(devices=[])


def test_start_monitoring_passes_the_configured_channels_through(monkeypatch):
    import gateway.startup as startup
    from gateway.api.dependencies import (
        get_feature_extractor, get_inference_engine)

    get_inference_engine.cache_clear()
    get_feature_extractor.cache_clear()
    monkeypatch.setenv(ALERT_CHANNELS_ENV, "websocket,mqtt")
    try:
        result = startup.start_monitoring(devices=[])
        assert result["pipeline"] is True, result
        assert startup.get_monitoring_pipeline()._channels == ["websocket", "mqtt"]
    finally:
        startup._MONITORING_PIPELINE = None
        get_inference_engine.cache_clear()
        get_feature_extractor.cache_clear()

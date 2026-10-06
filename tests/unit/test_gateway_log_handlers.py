"""R1 fix round item 6: importing the gateway must not remove handlers it did
not install. It used to call ``logger.remove()`` at import, which silently
deleted a host process's error-capture sink."""
import importlib
import sys

from loguru import logger


def test_external_handler_survives_gateway_import():
    seen = []
    sink = logger.add(lambda m: seen.append(m.record["message"]), level="ERROR")
    try:
        sys.modules.pop("gateway.api.main", None)
        importlib.import_module("gateway.api.main")
        logger.error("r1-external-sink-probe")
        assert "r1-external-sink-probe" in seen
    finally:
        logger.remove(sink)


def test_reimport_does_not_duplicate_the_gateway_sink():
    import gateway.api._logsetup as ls
    importlib.import_module("gateway.api.main")
    first = ls.configure_gateway_logging()
    sys.modules.pop("gateway.api.main", None)
    importlib.import_module("gateway.api.main")
    assert ls.configure_gateway_logging() == first

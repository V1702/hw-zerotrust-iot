"""Gateway log sink setup, kept out of ``gateway.api.main`` so a re-import of
main (tests reload it) cannot add the JSON sink twice.

The gateway configures ITS OWN sink and never removes anyone else's. It used to
call ``logger.remove()`` at import, which silently deleted every handler a host
process had installed (an error-capture sink, a file sink): in production that
hides errors. Only loguru's own default stderr sink (id 0) is dropped, and only
if it is still there, so stderr carries one JSON object per line.
"""
from __future__ import annotations

import sys

from loguru import logger

_SINK_ID: int | None = None


def configure_gateway_logging() -> int:
    """Install the structured-JSON stderr sink once; return its handler id."""
    global _SINK_ID
    if _SINK_ID is not None:
        return _SINK_ID
    try:
        logger.remove(0)          # loguru's default plain-text sink ONLY
    except ValueError:
        pass                      # already removed by the host process
    _SINK_ID = logger.add(
        sys.stderr,
        serialize=True,           # one JSON object per log line
        level="INFO",
        backtrace=False,
        diagnose=False,
    )
    return _SINK_ID

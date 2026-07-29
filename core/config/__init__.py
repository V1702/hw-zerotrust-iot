"""Configuration + secrets injection (Workstream D2).

Before D2 nothing in this repo called ``load_dotenv``: ``.env`` was
docker-compose-only and self-labelled "NOT for production use", so
``JWT_SECRET_KEY``, ``HSM_PIN``, ``HSM_SO_PIN``, ``DB_PASSWORD``,
``INFLUX_TOKEN`` and ``REDIS_PASSWORD`` had no injection mechanism at all.

See ``core.config.settings`` for the precedence rules and the
production-credential refusal.
"""
from core.config.settings import (          # noqa: F401
    DevCredentialInProductionError,
    Settings,
    get_settings,
    load_settings,
)

__all__ = ["Settings", "get_settings", "load_settings",
           "DevCredentialInProductionError"]

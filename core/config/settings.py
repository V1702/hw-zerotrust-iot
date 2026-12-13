"""Typed settings + secrets injection for the gateway (Workstream D2).

WHAT THIS CLOSES
----------------
`FUTURE_WORK.md` §1.2: nothing in the repo called ``load_dotenv``. ``.env`` is
docker-compose-only and self-labels *"NOT for production use"*, so every secret
the stack needs — ``JWT_SECRET_KEY``, ``HSM_PIN``, ``HSM_SO_PIN``,
``DB_PASSWORD``, ``INFLUX_TOKEN``, ``REDIS_PASSWORD`` — had **no injection
mechanism at all**. That is why both deployment cutovers on this project were
done with ``setx``.

PRECEDENCE — real process env > ``.env`` > default
--------------------------------------------------
This ordering is not cosmetic: it is what makes the ``setx`` cutovers survive.
An explicitly exported variable must never be overridden by a checked-out
``.env``, or a deployment flag an operator set on the host would be silently
reverted by a file they did not know was being read. ``pydantic-settings``
already ranks ``env`` above ``dotenv``; the tests in
``tests/unit/test_settings.py`` pin all three positions so a future upgrade
cannot quietly reorder them.

WHAT THIS DELIBERATELY DOES NOT TOUCH
-------------------------------------
``ZT_MODEL_VERSION``, ``ZT_RAW_FRONTEND`` and ``ZT_WINDOW_ALERT`` are **not**
routed through here. They stay plain ``os.environ`` reads in
``core/model_registry.py`` and ``core/sidechannel/feature_extractor.py``.
Settings may *report* them (:func:`Settings.deployment_flags`); it never
resolves, defaults or overrides them — importing this module must leave
``core.model_registry.describe()`` byte-identical (Workstream invariant 14).

THE ACTUAL DELIVERABLE
----------------------
A settings loader that still boots on the shipped dev credentials has closed
nothing. With ``ENVIRONMENT=production``, any value still matching a shipped
literal raises :class:`DevCredentialInProductionError` and aborts startup.
"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Repo-root ``.env``. Resolved absolutely so the loader does not depend on the
#: process working directory (the launcher may be started from anywhere).
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DOTENV_PATH = os.path.join(_REPO_ROOT, ".env")

#: Deployment flags that are owned by ``core.model_registry`` /
#: ``core.sidechannel.feature_extractor`` and must never be resolved here.
DEPLOYMENT_FLAGS = ("ZT_MODEL_VERSION", "ZT_RAW_FRONTEND", "ZT_WINDOW_ALERT")

#: EVERY environment variable that changes what the deployed system does --
#: the flags that are LIVE on this host plus those deliberately HELD, in
#: the order of the deployment ledger in ``FUTURE_WORK.md``. 19 -> 22 at
#: the v6 red-team remediation (2026-09-04).
#:
#: **18 -> 19 at P4.6**, and the delta is attributed rather than absorbed:
#: F7's fix introduced ``ZT_READY_STRICT``. A new flag left out of the
#: inventory would re-open F1 -- a run artefact that cannot say what else was
#: set -- by exactly one entry, one session after F1 was closed. So the
#: inventory grows with the system, and the P4.6 result reports the rehearsal's
#: pre-registered "18 states" arriving as 19, caused by this session's own fix.
#:
#: This is DELIBERATELY separate from ``DEPLOYMENT_FLAGS`` above, which means
#: something narrower (flags owned by the registry / extractor that settings
#: must never resolve) and is pinned by its own test. Widening that tuple would
#: change what "settings must not resolve this" means; this one is an
#: INVENTORY, and nothing resolves through it.
#:
#: It exists because P4.5 found the live-traffic harness recording only 4 of
#: these in its evidence file: a run artefact that cannot say what else was set
#: leaves the reader trusting a note written somewhere else. Record the STATE
#: of all eighteen, set or unset -- an absent flag is a fact about the run, not
#: an absence of one.
ALL_DEPLOYMENT_FLAGS = (
    # live on this host (P4_RESULT.md §1)
    "ZT_MODEL_VERSION", "ZT_WINDOW_ALERT", "ZT_TRIAGE_UI", "ZT_WARMUP_EXCLUDE",
    # held, with a recorded reason each (P4_RESULT.md §2)
    "ZT_RAW_FRONTEND", "ZT_TRIAGE_BAND", "ZT_TRIAGE_PERSIST",
    "ZT_HSM_BACKEND", "ZT_HSM_PKCS11_LIB", "ZT_PKI_STRICT", "ZT_PKI_CRL",
    "GATEWAY_CA", "GATEWAY_CERT", "GATEWAY_KEY",
    "ZT_ALERT_POLICY", "ZT_ALERT_CHANNELS", "ZT_ALERT_WEBHOOK_URL",
    "ZT_BOARD_SERIAL",
    # added by P4.6 / F7: opt-in strict readiness. HELD unset -- arming it
    # would make this host report ready: false for degradations that are
    # DELIBERATE here (the webhook hold, the emulated HSM).
    "ZT_READY_STRICT",
    # added by the v6 red-team remediation (2026-09-04). Two are LIVE:
    # ZT_WINDOW_ALERT_LONG closes the sub-rung cadence evasion and
    # ZT_WARMUP_ALERT makes the warm-up blind spot audible. ZT_DESPECKLE is
    # HELD -- armed globally it puts a repair on the streaming extractor that
    # `batch_power_features` does not have, i.e. train/serve skew; it stays
    # available per-call. Same rule as F7 above: a real new flag left out of
    # the inventory re-opens F1 by one entry.
    "ZT_WINDOW_ALERT_LONG", "ZT_WARMUP_ALERT", "ZT_DESPECKLE",
    # added by the R1 close-out: the calibration registry is keyed by
    # (ZT_BOARD_SERIAL, ZT_BITSTREAM_SHA256); a serial alone is refused. HELD
    # unset, like ZT_BOARD_SERIAL.
    "ZT_BITSTREAM_SHA256",
    # added by C-20 (R7): certificate-bound tokens. HELD unset (default off); L-17 decides
    # when it goes live. 23 -> 24: a real new flag left out re-opens F1 by one entry.
    "ZT_CERT_BOUND_TOKENS",
)

#: The literals shipped in the repo's dev ``.env``. Any of these still present
#: under ``ENVIRONMENT=production`` is a hard startup failure. Values are
#: matched exactly; ``JWT_SECRET_KEY`` also matches by prefix because the dev
#: string is self-describing ("ztiot_dev_jwt_secret_key...").
DEV_CREDENTIAL_LITERALS: dict[str, tuple[str, ...]] = {
    "DB_PASSWORD": ("ztiot_dev_pg_pw_2026",),
    "INFLUX_PASSWORD": ("ztiot_dev_influx_pw_2026",),
    "INFLUX_TOKEN": ("ztiot_dev_influx_admin_token_0123456789abcdef0123456789abcdef",),
    "REDIS_PASSWORD": ("ztiot_dev_redis_pw_2026",),
    "HSM_PIN": ("123456",),
    "HSM_SO_PIN": ("12345678",),
    "JWT_SECRET_KEY": ("ztiot_dev_jwt_secret_key_min_32_chars_long_2026",),
}

#: Prefix rule applied on top of the exact literals above: anything shipped in
#: this repo's dev config starts with ``ztiot_dev_``.
DEV_CREDENTIAL_PREFIX = "ztiot_dev_"

PRODUCTION_ENVIRONMENTS = frozenset({"production", "prod"})


class DevCredentialInProductionError(RuntimeError):
    """A shipped development credential is configured under ENVIRONMENT=production.

    Named deliberately: this is the error that makes D2 a control rather than a
    convenience. It aborts startup — it is never downgraded to a warning.
    """

    def __init__(self, offenders: list[str]) -> None:
        self.offenders = sorted(offenders)
        super().__init__(
            "refusing to start in production with shipped development "
            f"credentials: {', '.join(self.offenders)}. These are the literals "
            "committed in .env.example / the dev .env and are public. Inject "
            "real secrets through the process environment."
        )


class Settings(BaseSettings):
    """Exactly the keys ``.env`` already defines — no more.

    Every field is optional with a benign default so importing this class can
    never fail on a developer checkout; the *production* posture is enforced by
    :meth:`assert_production_safe`, not by making fields required.
    """

    model_config = SettingsConfigDict(
        env_file=DOTENV_PATH,
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # --- secrets ---------------------------------------------------------- #
    DB_PASSWORD: Optional[str] = None
    INFLUX_PASSWORD: Optional[str] = None
    INFLUX_TOKEN: Optional[str] = None
    REDIS_PASSWORD: Optional[str] = None
    HSM_PIN: Optional[str] = None
    HSM_SO_PIN: Optional[str] = None
    JWT_SECRET_KEY: Optional[str] = None

    # --- non-secret configuration ----------------------------------------- #
    JWT_ALGORITHM: str = "RS256"
    GATEWAY_HOST: str = "0.0.0.0"
    GATEWAY_PORT: int = 8443
    ENVIRONMENT: str = "development"
    MODEL_CONFIDENCE_THRESHOLD: float = Field(default=0.95, ge=0.0, le=1.0)
    INFERENCE_DEVICE: str = "cpu"

    # ------------------------------------------------------------------ #
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.strip().lower() in PRODUCTION_ENVIRONMENTS

    def dev_credential_offenders(self) -> list[str]:
        """Field names still holding a shipped development credential."""
        offenders: list[str] = []
        for name, literals in DEV_CREDENTIAL_LITERALS.items():
            value = getattr(self, name, None)
            if value is None:
                continue
            value = str(value)
            if value in literals or value.startswith(DEV_CREDENTIAL_PREFIX):
                offenders.append(name)
        return offenders

    def assert_production_safe(self) -> None:
        """Abort when production is configured with shipped dev credentials.

        A secrets mechanism that still boots on dev creds has closed nothing —
        this check *is* the D2 deliverable.
        """
        if not self.is_production:
            return
        offenders = self.dev_credential_offenders()
        if offenders:
            raise DevCredentialInProductionError(offenders)

    def deployment_flags(self) -> dict[str, Optional[str]]:
        """REPORT the three deployment flags — never resolve or override them.

        They are owned by ``core.model_registry`` and
        ``core.sidechannel.feature_extractor``; routing them through Settings
        would move ``describe()`` (invariant 14). Read straight from the
        process environment, with no default and no ``.env`` fallback.
        """
        return {flag: os.environ.get(flag) for flag in DEPLOYMENT_FLAGS}

    def redacted(self) -> dict:
        """Config safe to log: secret values replaced by 'set'/'unset'."""
        out: dict[str, object] = {}
        for name in self.__class__.model_fields:
            value = getattr(self, name)
            if name in DEV_CREDENTIAL_LITERALS:
                out[name] = "set" if value else "unset"
            else:
                out[name] = value
        return out


def load_settings(**overrides) -> Settings:
    """Build a Settings instance and enforce the production rule. Not cached."""
    settings = Settings(**overrides)
    settings.assert_production_safe()
    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton. Call ``get_settings.cache_clear()`` in
    tests that manipulate the environment."""
    return load_settings()

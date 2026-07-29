"""Workstream D2 — secrets injection, precedence, and the production refusal.

Before D2 nothing in this repo called ``load_dotenv``; ``JWT_SECRET_KEY``,
``HSM_PIN``, ``HSM_SO_PIN``, ``DB_PASSWORD``, ``INFLUX_TOKEN`` and
``REDIS_PASSWORD`` had no injection mechanism at all.

Two things are pinned here, and both are load-bearing:

1. **Precedence: process env > .env > default.** An exported variable must
   never be overridden by a checked-out ``.env`` — that ordering is what makes
   the project's ``setx`` cutovers survive.
2. **Production refuses shipped dev credentials.** A mechanism that still boots
   on dev creds has closed nothing.
"""
import json
import os
import subprocess
import sys

import pytest

from core.config import (
    DevCredentialInProductionError, Settings, get_settings, load_settings)
from core.config.settings import (
    DEPLOYMENT_FLAGS, DEV_CREDENTIAL_LITERALS, DOTENV_PATH)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def dotenv(tmp_path):
    """A throwaway .env — the real one is never written by tests."""
    def _make(text: str):
        path = tmp_path / "dotenv"
        path.write_text(text, encoding="utf-8")
        return str(path)
    return _make


# --------------------------------------------------------------------------- #
# Precedence — all three positions
# --------------------------------------------------------------------------- #
def test_position_1_process_env_wins_over_dotenv(monkeypatch, dotenv):
    env_file = dotenv("DB_PASSWORD=from_dotenv\n")
    monkeypatch.setenv("DB_PASSWORD", "from_process_env")
    s = Settings(_env_file=env_file)
    assert s.DB_PASSWORD == "from_process_env"


def test_position_2_dotenv_wins_over_default(monkeypatch, dotenv):
    env_file = dotenv("JWT_ALGORITHM=ES256\n")
    monkeypatch.delenv("JWT_ALGORITHM", raising=False)
    s = Settings(_env_file=env_file)
    assert s.JWT_ALGORITHM == "ES256"          # default is RS256


def test_position_3_default_applies_when_neither_is_set(monkeypatch, dotenv):
    env_file = dotenv("")
    for key in ("JWT_ALGORITHM", "GATEWAY_HOST", "GATEWAY_PORT",
                "ENVIRONMENT", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    s = Settings(_env_file=env_file)
    assert s.JWT_ALGORITHM == "RS256"
    assert s.GATEWAY_HOST == "0.0.0.0"
    assert s.GATEWAY_PORT == 8443
    assert s.ENVIRONMENT == "development"
    assert s.DB_PASSWORD is None


def test_precedence_is_strict_for_every_secret(monkeypatch, dotenv):
    """The whole point of D2: an exported secret is never clobbered by .env."""
    keys = ["DB_PASSWORD", "INFLUX_PASSWORD", "INFLUX_TOKEN", "REDIS_PASSWORD",
            "HSM_PIN", "HSM_SO_PIN", "JWT_SECRET_KEY"]
    env_file = dotenv("".join(f"{k}=dotenv_{k}\n" for k in keys))
    for k in keys:
        monkeypatch.setenv(k, f"real_{k}")
    s = Settings(_env_file=env_file)
    for k in keys:
        assert getattr(s, k) == f"real_{k}", k


def test_the_setx_cutover_survives_a_checked_out_dotenv(monkeypatch, dotenv):
    """The concrete scenario the ordering exists for: an operator promoted a
    value with `setx`, and a repo checkout must not revert it."""
    env_file = dotenv("GATEWAY_PORT=8443\n")
    monkeypatch.setenv("GATEWAY_PORT", "9999")
    assert Settings(_env_file=env_file).GATEWAY_PORT == 9999


# --------------------------------------------------------------------------- #
# The production refusal — the actual deliverable
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field,literal", [
    ("DB_PASSWORD", "ztiot_dev_pg_pw_2026"),
    ("INFLUX_PASSWORD", "ztiot_dev_influx_pw_2026"),
    ("INFLUX_TOKEN",
     "ztiot_dev_influx_admin_token_0123456789abcdef0123456789abcdef"),
    ("REDIS_PASSWORD", "ztiot_dev_redis_pw_2026"),
    ("HSM_PIN", "123456"),
    ("HSM_SO_PIN", "12345678"),
    ("JWT_SECRET_KEY", "ztiot_dev_jwt_secret_key_min_32_chars_long_2026"),
])
def test_production_plus_any_shipped_dev_literal_raises_a_named_error(
        monkeypatch, dotenv, field, literal):
    env_file = dotenv("")
    for key in DEV_CREDENTIAL_LITERALS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv(field, literal)

    with pytest.raises(DevCredentialInProductionError) as excinfo:
        load_settings(_env_file=env_file)
    assert field in excinfo.value.offenders
    assert field in str(excinfo.value)


def test_the_error_is_named_and_is_not_a_bare_exception():
    assert DevCredentialInProductionError.__name__ == "DevCredentialInProductionError"
    assert issubclass(DevCredentialInProductionError, RuntimeError)


def test_production_reports_every_offender_at_once(monkeypatch, dotenv):
    env_file = dotenv("")
    for key in DEV_CREDENTIAL_LITERALS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("HSM_PIN", "123456")
    monkeypatch.setenv("JWT_SECRET_KEY", "ztiot_dev_jwt_secret_key_min_32_chars_long_2026")

    with pytest.raises(DevCredentialInProductionError) as excinfo:
        load_settings(_env_file=env_file)
    assert excinfo.value.offenders == ["HSM_PIN", "JWT_SECRET_KEY"]


def test_production_with_real_secrets_starts_cleanly(monkeypatch, dotenv):
    env_file = dotenv("")
    monkeypatch.setenv("ENVIRONMENT", "production")
    for key in DEV_CREDENTIAL_LITERALS:
        monkeypatch.setenv(key, "a-real-injected-secret-value")
    s = load_settings(_env_file=env_file)
    assert s.is_production is True
    assert s.dev_credential_offenders() == []


def test_development_with_dev_credentials_is_allowed(monkeypatch, dotenv):
    """Dev creds in development are fine — that is what they are for."""
    env_file = dotenv("")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("HSM_PIN", "123456")
    s = load_settings(_env_file=env_file)
    assert s.is_production is False
    assert s.dev_credential_offenders() == ["HSM_PIN"]     # detected, not fatal


def test_any_ztiot_dev_prefixed_secret_is_refused_in_production(monkeypatch, dotenv):
    """Prefix rule, not just the exact shipped strings."""
    env_file = dotenv("")
    for key in DEV_CREDENTIAL_LITERALS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DB_PASSWORD", "ztiot_dev_some_new_password_2027")
    with pytest.raises(DevCredentialInProductionError):
        load_settings(_env_file=env_file)


@pytest.mark.parametrize("value", ["production", "PRODUCTION", "Prod", " prod "])
def test_production_detection_is_case_and_space_insensitive(monkeypatch, dotenv, value):
    env_file = dotenv("")
    monkeypatch.setenv("ENVIRONMENT", value)
    monkeypatch.setenv("HSM_PIN", "123456")
    with pytest.raises(DevCredentialInProductionError):
        load_settings(_env_file=env_file)


# --------------------------------------------------------------------------- #
# Invariant 14 — describe() must not move
# --------------------------------------------------------------------------- #
def test_importing_settings_does_not_move_describe():
    """Settings must never resolve or override the three deployment flags."""
    import core.model_registry as mr
    before = json.dumps(mr.describe(), sort_keys=True)
    load_settings()
    after = json.dumps(mr.describe(), sort_keys=True)
    assert before == after


def test_describe_is_byte_identical_across_a_settings_load_in_a_clean_process():
    """Stronger form: a fresh interpreter, describe() before vs after the
    import, compared byte for byte."""
    code = (
        "import json;"
        "from core.model_registry import describe;"
        "a=json.dumps(describe(),sort_keys=True);"
        "import core.config;"
        "core.config.load_settings();"
        "b=json.dumps(describe(),sort_keys=True);"
        "print(a);print(b)"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT,
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stderr[-3000:]
    before, after = proc.stdout.strip().splitlines()[-2:]
    assert before == after


def test_settings_never_resolves_the_deployment_flags(monkeypatch, dotenv):
    """A .env naming ZT_* must have no effect — those are os.environ-only."""
    env_file = dotenv("ZT_MODEL_VERSION=v1\nZT_RAW_FRONTEND=C:/nope.json\n")
    s = load_settings(_env_file=env_file)
    for flag in DEPLOYMENT_FLAGS:
        assert not hasattr(s, flag), f"{flag} must not be a Settings field"
    # and the reporter reads the process environment, not the file
    assert s.deployment_flags() == {f: os.environ.get(f) for f in DEPLOYMENT_FLAGS}


def test_deployment_flags_are_reported_not_defaulted(monkeypatch):
    monkeypatch.delenv("ZT_RAW_FRONTEND", raising=False)
    s = load_settings()
    assert s.deployment_flags()["ZT_RAW_FRONTEND"] is None


# --------------------------------------------------------------------------- #
# The real .env and .env.example
# --------------------------------------------------------------------------- #
def test_the_real_dotenv_is_gitignored():
    proc = subprocess.run(["git", "check-ignore", ".env"], cwd=REPO_ROOT,
                          capture_output=True, text=True)
    assert proc.returncode == 0, "the real .env must stay gitignored"


def test_env_example_is_committed_and_holds_no_real_secret():
    example = os.path.join(REPO_ROOT, ".env.example")
    assert os.path.exists(example)
    text = open(example, encoding="utf-8").read()
    for literals in DEV_CREDENTIAL_LITERALS.values():
        for literal in literals:
            assert literal not in text, f"{literal!r} must not appear in .env.example"


def test_env_example_documents_every_settings_key():
    text = open(os.path.join(REPO_ROOT, ".env.example"), encoding="utf-8").read()
    for name in Settings.model_fields:
        assert name in text, f"{name} is undocumented in .env.example"


def test_dotenv_path_points_at_the_repo_root():
    assert os.path.basename(DOTENV_PATH) == ".env"
    assert os.path.dirname(DOTENV_PATH) == REPO_ROOT


# --------------------------------------------------------------------------- #
# Misc
# --------------------------------------------------------------------------- #
def test_redacted_never_leaks_a_secret_value(monkeypatch, dotenv):
    env_file = dotenv("")
    monkeypatch.setenv("JWT_SECRET_KEY", "super-secret-value")
    red = load_settings(_env_file=env_file).redacted()
    assert red["JWT_SECRET_KEY"] == "set"
    assert "super-secret-value" not in json.dumps(red)
    assert red["GATEWAY_PORT"] == 8443          # non-secrets stay visible


def test_get_settings_is_memoised():
    assert get_settings() is get_settings()


def test_unknown_keys_in_the_environment_are_ignored(monkeypatch, dotenv):
    env_file = dotenv("SOME_UNRELATED_KEY=1\n")
    load_settings(_env_file=env_file)           # must not raise

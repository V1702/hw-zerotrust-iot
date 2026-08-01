"""FUTURE_WORK §4 T5 — the oversight dashboard shell.

Two things matter here and neither is cosmetic:
  1. **Default off.** The shell is served publicly (a browser cannot set an
     Authorization header on a navigation), so widening the public surface is
     behind ZT_TRIAGE_UI and unset must leave PUBLIC_PREFIXES untouched.
  2. **The shell carries no data.** Everything it displays arrives from an
     authenticated fetch. An unauthenticated visitor must get an empty frame.
"""
from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

UI_PATH = "/ui/triage"


def _fresh_app(monkeypatch, enabled: bool):
    """Re-import main with the flag in the desired state (routes and
    PUBLIC_PREFIXES are both resolved at import time)."""
    if enabled:
        monkeypatch.setenv("ZT_TRIAGE_UI", "1")
    else:
        monkeypatch.delenv("ZT_TRIAGE_UI", raising=False)
    import gateway.api.main as main
    return importlib.reload(main)


@pytest.fixture()
def restore_main():
    """Leave the module registry as we found it — other tests import it."""
    yield
    import gateway.api.main as main
    import os
    os.environ.pop("ZT_TRIAGE_UI", None)
    importlib.reload(main)


# --------------------------------------------------------------------------- #
# Default off
# --------------------------------------------------------------------------- #
def test_unset_leaves_the_public_surface_untouched(monkeypatch, restore_main):
    main = _fresh_app(monkeypatch, enabled=False)
    assert main.TRIAGE_UI_ENABLED is False
    assert not any(p.startswith("/ui") for p in main.PUBLIC_PREFIXES)
    assert main.PUBLIC_PREFIXES == (
        "/health", "/ready", "/docs", "/redoc", "/openapi.json", "/api/v1/auth")


def test_unset_means_the_shell_is_not_served(monkeypatch, restore_main):
    """The route is not registered at all; the auth middleware answers 401
    ahead of routing (it runs before the router, so an unregistered protected
    path 401s rather than 404s — which is the safer of the two and is the
    pre-existing behaviour for any unknown path)."""
    main = _fresh_app(monkeypatch, enabled=False)
    assert not any(r.path == UI_PATH for r in main.app.routes)
    with TestClient(main.app) as c:
        assert c.get(UI_PATH).status_code == 401


def test_the_flag_arms_it(monkeypatch, restore_main):
    main = _fresh_app(monkeypatch, enabled=True)
    assert main.TRIAGE_UI_ENABLED is True
    assert "/ui" in main.PUBLIC_PREFIXES


# --------------------------------------------------------------------------- #
# The shell itself
# --------------------------------------------------------------------------- #
@pytest.fixture()
def ui_client(monkeypatch, restore_main):
    main = _fresh_app(monkeypatch, enabled=True)
    with TestClient(main.app) as c:
        yield c


def test_the_shell_renders(ui_client):
    r = ui_client.get(UI_PATH)
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "<title>" in r.text


def test_the_shell_carries_no_data(ui_client):
    """No device ids, no queue rows, no model numbers baked in — an
    unauthenticated visitor sees an empty frame."""
    body = ui_client.get(UI_PATH).text
    assert "0.9969" not in body and "0.9981" not in body
    assert "Bearer " not in body.replace('"Bearer " + token()', "")


def test_the_shell_has_no_external_dependency(ui_client):
    """Offline- and CSP-safe: no CDN, no external stylesheet, no font."""
    body = ui_client.get(UI_PATH).text
    for marker in ("http://", "https://", "cdn.", "//unpkg", "//cdnjs"):
        assert marker not in body, marker


def test_the_shell_states_the_amcpa_exclusion_path(ui_client):
    """The exclusion text is fetched from /triage, but the frame must already
    tell the operator the section exists rather than hiding it behind a load."""
    body = ui_client.get(UI_PATH).text
    assert "does not cover" in body
    assert "not a safety net for AM-CPA" in body


def test_the_shell_says_quarantine_is_not_block(ui_client):
    body = ui_client.get(UI_PATH).text
    assert "Quarantine is not block" in body
    assert "still being served" in body


def test_the_token_is_never_put_in_a_fetch_url(ui_client):
    """Tokens in URLs end up in access logs. The page sends it in a header and
    keeps it in sessionStorage; the websocket query param is the pre-existing
    monitoring route contract, not new."""
    body = ui_client.get(UI_PATH).text
    assert 'Authorization: "Bearer " + token()' in body
    assert "sessionStorage" in body


# --------------------------------------------------------------------------- #
# It renders against a seeded DB
# --------------------------------------------------------------------------- #
def test_the_endpoints_it_calls_answer_against_a_seeded_db(
        ui_client, monkeypatch, tmp_path):
    from core.ai_defense.inference_engine import Prediction
    from gateway.api.dependencies import get_identity_manager
    from gateway.db import migrate as migrate_mod
    from gateway.db import quarantine_queue as q

    path = tmp_path / "ui_queue.sqlite"
    assert migrate_mod.apply_sqlite(str(path)) is True
    monkeypatch.setenv("ZT_QUEUE_DB", str(path))
    q.enqueue(Prediction(class_name="DPA", confidence=0.45, margin=0.01,
                         all_probs={"NO_ATTACK": 0.44, "DPA": 0.45}),
              device_id="dev_ui", features=[0.1] * 88, window_id="w-1")

    identity = get_identity_manager()
    cert_pem, _ = identity.issue_device_cert("dev_ui_t5")
    r = ui_client.post("/api/v1/auth/device", json={
        "device_id": "dev_ui_t5", "cert_pem": cert_pem.decode(),
        "puf_response": "01" * 32})
    hdr = {"Authorization": f"Bearer {r.json()['access_token']}",
           "X-Device-ID": "dev_ui_t5"}

    for path_ in ("/api/v1/dashboard/system_health",
                  "/api/v1/dashboard/triage",
                  "/api/v1/dashboard/triage/queue"):
        assert ui_client.get(path_, headers=hdr).status_code == 200, path_

    queue = ui_client.get("/api/v1/dashboard/triage/queue", headers=hdr).json()
    assert queue["count"] == 1
    assert queue["items"][0]["device_id"] == "dev_ui"

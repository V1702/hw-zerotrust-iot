"""C-20: every gateway call that accepts a bearer must say which certificate it arrived on.

``AuthEngine.validate_token`` & co. default to ``peer_cert_der=UNCHECKED`` (for internal
callers). A new route that forgets the argument would silently skip the binding, so this
test reads the gateway source and fails on any such call that is not on the allow-list.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BEARER_METHODS = {"validate_token", "relogin_claims", "refresh_token", "revoke_token"}

#: file -> why it is allowed to call without ``peer_cert_der``. Adding a line here is a
#: security decision: say why, and list it as NOT done in the PR.
ALLOWED = {
    "gateway/api/mqtt_auth.py":
        "the broker's go-auth backend does not forward the client certificate; the broker's "
        "own mTLS listener checks it (C-20 lists MQTT binding as NOT done)",
}


def unguarded_calls(source: str) -> list[int]:
    """Line numbers of calls to a bearer method that do not pass ``peer_cert_der=``."""
    bad = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in BEARER_METHODS
                and not any(k.arg == "peer_cert_der" for k in node.keywords)):
            bad.append(node.lineno)
    return bad


def test_every_gateway_bearer_check_passes_the_peer_certificate():
    offenders = {}
    for path in sorted((REPO / "gateway").rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        lines = unguarded_calls(path.read_text(encoding="utf-8"))
        if lines and rel not in ALLOWED:
            offenders[rel] = lines
    assert not offenders, f"bearer accepted without peer_cert_der=: {offenders}"


def test_the_allow_list_has_no_stale_entries():
    for rel in ALLOWED:
        src = (REPO / rel).read_text(encoding="utf-8")
        assert unguarded_calls(src), f"{rel} no longer needs its allow-list entry; remove it"


# --- the checker itself can fail, and accepts a good call (paired) ---------------------
@pytest.mark.parametrize("call", [
    "get_auth_engine().validate_token(token)",
    "engine.relogin_claims(token)",
    "engine.refresh_token(req.token)",
    "engine.revoke_token(token)",
    "get_auth_engine().validate_token(token, peer_cert_der=None) if x else engine.revoke_token(t)",
])
def test_the_checker_flags_a_call_without_the_argument(call):
    assert unguarded_calls(f"x = {call}\n")


@pytest.mark.parametrize("call", [
    "get_auth_engine().validate_token(token, peer_cert_der=peer)",
    "engine.relogin_claims(token, peer_cert_der=None)",
    "engine.refresh_token(req.token, peer_cert_der=peer_cert_der(request))",
    "engine.something_else(token)",
])
def test_the_checker_accepts_a_guarded_or_unrelated_call(call):
    assert unguarded_calls(f"x = {call}\n") == []

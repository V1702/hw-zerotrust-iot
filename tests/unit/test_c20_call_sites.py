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
    """Line numbers where gateway code could accept a bearer without the binding:

    * a call to a bearer method without ``peer_cert_der=``;
    * a bearer method taken as a value (alias, ``partial``) instead of called directly;
    * ``getattr(obj, "<bearer method>")``;
    * the ``UNCHECKED`` sentinel, which means "did not look at the connection";
    * ``jwt.decode`` (a second way to read a token).
    """
    bad = []
    tree = ast.parse(source)
    direct = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in BEARER_METHODS and not any(
                    k.arg == "peer_cert_der" for k in node.keywords):
                bad.append(node.lineno)
            if node.func.attr == "decode" and getattr(node.func.value, "id", "") == "jwt":
                bad.append(node.lineno)
        elif isinstance(node, ast.Attribute) and node.attr in BEARER_METHODS \
                and id(node) not in direct:
            bad.append(node.lineno)
        if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "getattr"
                and any(isinstance(a, ast.Constant) and a.value in BEARER_METHODS
                        for a in node.args)):
            bad.append(node.lineno)
        if (isinstance(node, ast.Name) and node.id == "UNCHECKED") or \
                (isinstance(node, ast.Attribute) and node.attr == "UNCHECKED"):
            bad.append(node.lineno)
    return sorted(set(bad))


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
    "v = engine.validate_token; v(token)",                        # alias
    "functools.partial(engine.validate_token)(token)",           # partial
    "getattr(engine, 'validate_token')(token, peer_cert_der=p)",  # getattr
    "engine.validate_token(token, peer_cert_der=UNCHECKED)",     # explicit skip
    "engine.validate_token(token, peer_cert_der=cb.UNCHECKED)",
    "jwt.decode(token, key)",                                    # a second reader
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
